// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable2Step, Ownable} from "@openzeppelin/contracts/access/Ownable2Step.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {P256} from "@openzeppelin/contracts/utils/cryptography/P256.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";

/**
 * @title QuantumFlexUSDCSettler (v2.1 Hardened)
 * @author QuantumFlex Core / Track 4 Autonomous DAO Settlement
 * @notice Production-grade EVM settlement contract on Base L2 and Circle Arc that releases USDC
 *         bounties only for EIP-712 settlements attested by registered P-256 hardware keys.
 *
 * Ground Truth Invariants Enforced:
 * 1. Hardware Attestation: sha256(abi.encodePacked(settlementDigest(s))) is signed by registered
 *    P-256 hardware attester keys (low-s only); signatures bind chainId and contract address.
 * 2. Canonical Digest Integrity: sha256(canonicalPayload) == s.blockHash.
 * 3. Physical Quantum Threshold: correlationBps >= minCorrelationBps (>= 7000 bps floor) OR witnessUcbBps < 0.
 *    POLICY EXCEPTION (QF-SETTLER-HARDENING-01, operator-approved 2026-11-19): the negative-witness
 *    path settles WITHOUT any correlation requirement - correlationBps is not checked at all when
 *    witnessUcbBps < 0 (including correlationBps == 0). Security rests entirely on the attester(s)
 *    reporting witnessUcbBps honestly (see SEC-06). Pinned by test_HRA_* in
 *    test/solidity/QuantumFlexUSDCSettler_HardeningRegression.t.sol; change only by explicit decision.
 * 4. Replay Protection: keccak256(abi.encode(s.blockHash, keccak256(bytes(s.jobId)))) is registered;
 *    duplicate executions fail-closed (SEC-05).
 * 5. Payout Cap: amountUSDC <= maxPayoutUSDC; a cap of zero (fresh deploy) refuses all payouts.
 * 6. Non-Custodial Escrow: Escrow token cannot be drained via emergencyWithdraw (SEC-01); depositors
 *    retain self-service refund rights over unspent deposits via refundEscrow().
 * 7. Threshold Security: Supports M-of-N threshold attestation schemes (SEC-02). The threshold is
 *    never lowered implicitly: removeAttester refuses removals that would leave 0 < keys < threshold,
 *    and revokeAttester (emergency) leaves the threshold unchanged, failing closed.
 * 8. Economic Non-Truncation: 1-unit minimum fee floor prevents fee evasion on micro-settlements (SEC-03).
 * 9. Recompute-from-Counts (QF-SETTLER-RECOMPUTE-01): executeMicroSettlementRecomputed[Threshold] decodes
 *    the five GHZ circuits' raw counts from the payload, recomputes fidelity and the witness 95% UCB
 *    on-chain (computeGhzMetrics), and requires the signed correlationBps / witnessUcbBps to match
 *    EXACTLY; otherwise MetricsMismatch. A valid signature cannot make unsupported metrics settle.
 * 10. Strict Mode: the attester-supplied-metrics entrypoints are disabled on deploy
 *    (legacySettlementAllowed = false); the owner may enable them for migration, and lockStrictMode()
 *    disables them permanently.
 *
 * SEC-06 Architecture Notice (Oracle Trust Boundary):
 * The settler contract enforces cryptographic binding between `s.blockHash` and `canonicalPayload`.
 * However, semantic extraction of quantum metrics (`correlationBps`, `witnessUcbBps`) from raw JSON
 * is delegated to the hardware-anchored attester key(s) acting as an authoritative Oracle.
 * M-of-N threshold attestation prevents any single compromised attester from falsifying metrics.
 * With the recompute path (invariant 9) the metrics are derived on-chain from the counts, so the
 * remaining trust is in the AUTHENTICITY of the counts: the contract cannot prove a QPU produced them.
 */
contract QuantumFlexUSDCSettler is Ownable2Step, Pausable, ReentrancyGuard, EIP712 {
    using SafeERC20 for IERC20;

    // --- Data Structures ---

    struct Settlement {
        bytes32 blockHash;        // sha256(canonicalPayload)
        string jobId;             // IBM Quantum job identifier; encoded as keccak256(bytes(jobId))
        address recipient;        // Certified address receiving the USDC payout
        uint256 amountUSDC;       // 6 decimals: 1 USDC = 1_000_000
        uint256 correlationBps;   // Empirical Bell/GHZ correlation in basis points (e.g. 9258 for 92.58%)
        int256 witnessUcbBps;     // 95% upper confidence bound in basis points; < 0 certifies entanglement
        uint256 deadline;         // Unix seconds after which the attestation is void
    }

    struct AttestationSignature {
        bytes32 r;
        bytes32 sigS;
        bytes32 qx;
        bytes32 qy;
    }

    /// @notice Raw measurement counts of the five 3-qubit GHZ witness circuits (recompute path).
    /// @dev Index = outcome bitstring as an integer (e.g. "101" -> 5). zzz: Z-basis circuit;
    ///      xxx/xyy/yxy/yyx: the four parity circuits. Each circuit must have at least one shot.
    struct GhzCounts {
        uint32[8] zzz;
        uint32[8] xxx;
        uint32[8] xyy;
        uint32[8] yxy;
        uint32[8] yyx;
    }

    // --- Constants ---

    /// @notice Minimum gross settlement amount: 100 base units (0.000100 USDC, SEC-03)
    uint256 public constant MIN_SETTLEMENT_AMOUNT_USDC = 100;

    /// @notice Minimum Bell / GHZ correlation threshold floor: 70.00% (7000 basis points, SEC-07)
    uint256 public constant MIN_CORRELATION_FLOOR_BPS = 7000;

    /// @notice Maximum protocol fee ceiling: 10.00% (1000 basis points)
    uint256 public constant MAX_PROTOCOL_FEE_BPS = 1000;

    /// @notice EIP-712 type hash of the attested Settlement struct
    bytes32 public constant SETTLEMENT_TYPEHASH = keccak256(
        "Settlement(bytes32 blockHash,string jobId,address recipient,uint256 amountUSDC,"
        "uint256 correlationBps,int256 witnessUcbBps,uint256 deadline)"
    );

    // --- Immutables & Storage ---

    /// @notice USDC ERC-20 token address
    IERC20 public immutable usdcToken;

    /// @notice Protocol take-rate fee in basis points (e.g. 200 = 2.0%)
    uint256 public protocolFeeBps;

    /// @notice Treasury address receiving verification take-rate fees (SEC-04)
    address public treasury;

    /// @notice Tracks executed proof keys (SEC-05) to prevent double-spending
    mapping(bytes32 => bool) public executedProofs;

    /// @notice Depositor escrow accounting (SEC-01) for non-custodial self-refunds
    mapping(address => uint256) public depositsOf;

    /// @notice Cumulative active nominal deposits across all sponsors for pro-rata fairness
    uint256 public totalRecordedDeposits;

    /// @notice Minimum Bell / GHZ correlation threshold (SEC-07), default 8500 (85.00%)
    uint256 public minCorrelationBps;

    /// @notice P-256 attester public key coordinates (primary / legacy key)
    bytes32 public attesterQx;
    bytes32 public attesterQy;

    /// @notice Registry of authorized P-256 attesters (SEC-02): keyId => isRegistered
    mapping(bytes32 => bool) public isRegisteredAttester;

    /// @notice Enumerable list of registered attester key IDs (SEC-02)
    bytes32[] public registeredAttesterKeys;

    /// @notice Required signature threshold (M-of-N, SEC-02), defaults to 1
    uint256 public attestationThreshold;

    /// @notice Maximum USDC (6 decimals) payable per settlement; zero refuses all settlements
    uint256 public maxPayoutUSDC;

    /// @dev 1-based position of each registered keyId in registeredAttesterKeys (0 = absent), for O(1) removal
    mapping(bytes32 => uint256) private attesterKeyIndex;

    /// @notice When false (default on deploy), the attester-supplied-metrics entrypoints
    ///         (executeMicroSettlement / executeMicroSettlementThreshold) are disabled and only the
    ///         recompute-from-counts path can settle. Owner-controlled.
    bool public legacySettlementAllowed;

    /// @notice Once true, legacy settlement is permanently disabled (lockStrictMode is one-way).
    bool public strictModeLocked;

    // --- Custom Errors ---

    error AttesterNotSet();
    error SignatureExpired(uint256 deadline);
    error ZeroAddressRecipient();
    error ZeroAmount();
    error SettlementBelowMinimumAmount(uint256 amountUSDC, uint256 minAmountUSDC);
    error AmountExceedsCap(uint256 amount, uint256 cap);
    error ProofAlreadyExecuted(bytes32 proofKey);
    error DigestMismatch(bytes32 computed, bytes32 expected);
    error FidelityBelowThreshold(uint256 correlationBps, int256 witnessUcbBps);
    error InvalidAttestation();
    error InvalidAttesterKey();
    error InsufficientEscrowBalance(uint256 requested, uint256 available);
    error InvalidProtocolFee(uint256 feeBps);
    error CannotEmergencyWithdrawEscrowToken();
    error InsufficientDepositorBalance(uint256 requested, uint256 available);
    error RefundExceedsProRataShare(uint256 requested, uint256 maxAllowed);
    error ZeroTreasuryAddress();
    error InvalidCorrelationThreshold(uint256 thresholdBps);
    error InsufficientSignatures(uint256 provided, uint256 required);
    error DuplicateAttesterSignature(bytes32 keyId);
    error UnregisteredAttesterKey(bytes32 keyId);
    error InvalidAttestationThreshold(uint256 requested, uint256 maxAvailable);
    error ThresholdExceedsSingleSignature(uint256 threshold);
    error RemovalBreaksThreshold(uint256 threshold, uint256 remainingKeys);
    error LegacySettlementDisabled();
    error StrictModeLocked();
    error InvalidGhzCounts();
    error PayloadJobIdMismatch();
    error MetricsMismatch(uint256 signedCorrelationBps, int256 signedWitnessUcbBps, uint256 recomputedCorrelationBps, int256 recomputedWitnessUcbBps);

    // --- Events ---

    event SettlementExecuted(
        bytes32 indexed blockHash,
        bytes32 indexed idempotencyKey,
        address indexed recipient,
        uint256 amountUSDC,
        string jobId,
        uint256 correlationBps
    );

    event ProtocolFeeUpdated(uint256 feeBps, address treasury);
    event EscrowDeposited(address indexed funder, uint256 amountUSDC);
    event EscrowRefunded(address indexed depositor, uint256 amountUSDC);
    event AttesterUpdated(bytes32 qx, bytes32 qy);
    event AttesterAdded(bytes32 indexed keyId, bytes32 qx, bytes32 qy);
    event AttesterRemoved(bytes32 indexed keyId, bytes32 qx, bytes32 qy);
    event AttestationThresholdUpdated(uint256 threshold);
    event MinCorrelationThresholdUpdated(uint256 minCorrelationBps);
    event MaxPayoutUpdated(uint256 maxUSDC);
    event LegacySettlementAllowedUpdated(bool allowed);
    event StrictModePermanentlyLocked();
    event EmergencyWithdrawn(address indexed token, address indexed recipient, uint256 amount);

    // --- Constructor ---

    /**
     * @param _usdcToken Address of the USDC ERC-20 contract
     * @param _initialOwner Address of the initial contract owner (DAO multisig / deployer)
     */
    constructor(address _usdcToken, address _initialOwner)
        Ownable(_initialOwner)
        EIP712("QuantumFlexUSDCSettler", "2")
    {
        if (_usdcToken == address(0) || _initialOwner == address(0)) {
            revert ZeroAddressRecipient();
        }

        usdcToken = IERC20(_usdcToken);
        treasury = _initialOwner;
        minCorrelationBps = 8500; // 85.00% default
        attestationThreshold = 1; // 1-of-N default
    }

    // --- Attestation Helpers ---

    /**
     * @notice Computes deterministic proof key binding blockHash and jobId (SEC-05).
     */
    function computeProofKey(bytes32 blockHash, string calldata jobId) public pure returns (bytes32) {
        return keccak256(abi.encode(blockHash, keccak256(bytes(jobId))));
    }

    /**
     * @notice Helper to check if a specific settlement job has already been executed.
     */
    function isProofExecuted(bytes32 blockHash, string calldata jobId) external view returns (bool) {
        return executedProofs[computeProofKey(blockHash, jobId)];
    }

    /**
     * @notice Returns total number of registered attesters.
     */
    function registeredAttestersCount() external view returns (uint256) {
        return registeredAttesterKeys.length;
    }

    /**
     * @notice EIP-712 digest of a settlement for the current chain and this contract.
     * @dev The attesters sign sha256(abi.encodePacked(digest)) (SHA256withECDSA over the digest).
     */
    function settlementDigest(Settlement calldata s) public view returns (bytes32) {
        return _hashTypedDataV4(
            keccak256(
                abi.encode(
                    SETTLEMENT_TYPEHASH,
                    s.blockHash,
                    keccak256(bytes(s.jobId)),
                    s.recipient,
                    s.amountUSDC,
                    s.correlationBps,
                    s.witnessUcbBps,
                    s.deadline
                )
            )
        );
    }

    // --- Settlement Execution ---

    /**
     * @notice Settles a micro-payment of USDC to s.recipient for a single P-256 signature.
     * @dev Enforces that attestationThreshold <= 1. When attestationThreshold > 1, callers must
     *      use executeMicroSettlementThreshold (SEC-02).
     */
    function executeMicroSettlement(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        bytes32 r,
        bytes32 sigS
    ) external nonReentrant whenNotPaused returns (bytes32 idempotencyKey) {
        if (!legacySettlementAllowed) revert LegacySettlementDisabled();
        return _executeSettlementInternal(s, canonicalPayload, _primarySingleSignature(r, sigS));
    }

    /**
     * @notice Settles a micro-payment of USDC with M-of-N threshold signatures (SEC-02).
     * @param s The attested settlement struct.
     * @param canonicalPayload Canonical compact JSON payload bytes; sha256 must equal s.blockHash.
     * @param signatures Array of valid signatures from distinct registered P-256 keys.
     */
    function executeMicroSettlementThreshold(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        AttestationSignature[] calldata signatures
    ) external nonReentrant whenNotPaused returns (bytes32 idempotencyKey) {
        if (!legacySettlementAllowed) revert LegacySettlementDisabled();
        return _executeSettlementInternal(s, canonicalPayload, signatures);
    }

    // --- Recompute-from-counts settlement path ---

    /**
     * @notice Single-signature settlement where the contract recomputes the GHZ metrics from counts.
     * @param canonicalPayload abi.encode(string jobId, bytes32 rawAcquisitionSha256, GhzCounts counts);
     *        sha256(canonicalPayload) must equal s.blockHash and jobId must equal s.jobId.
     * @dev s.correlationBps and s.witnessUcbBps must EXACTLY equal computeGhzMetrics(counts), so an
     *      attester cannot sign metrics the counts do not support. Trust narrows to the authenticity of
     *      the counts themselves (SEC-06): the contract cannot prove a QPU produced them.
     */
    function executeMicroSettlementRecomputed(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        bytes32 r,
        bytes32 sigS
    ) external nonReentrant whenNotPaused returns (bytes32 idempotencyKey) {
        _checkRecomputedMetrics(s, canonicalPayload);
        return _executeSettlementInternal(s, canonicalPayload, _primarySingleSignature(r, sigS));
    }

    /**
     * @notice M-of-N threshold variant of executeMicroSettlementRecomputed.
     */
    function executeMicroSettlementRecomputedThreshold(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        AttestationSignature[] calldata signatures
    ) external nonReentrant whenNotPaused returns (bytes32 idempotencyKey) {
        _checkRecomputedMetrics(s, canonicalPayload);
        return _executeSettlementInternal(s, canonicalPayload, signatures);
    }

    /**
     * @notice Recomputes GHZ fidelity and the witness 95% upper confidence bound from raw counts.
     * @dev Mirrors tools/verify_hardware_run_db8nsvob.py with 1e18 fixed point:
     *      F = (1 + <U> + <XXX> - <XYY> - <YXY> - <YYX>) / 8, U(s) = +3 on 000/111 else -1 (exact joint
     *      Z covariance), parity P = (even - odd) / n; Var(F) = (Var(U)/N_z + sum (1 - P^2)/n) / 64 with
     *      population variance; UCB = 1/2 - F + 1.95996 * sigma (z as in the Python verifier; sigma and z*sigma rounded up).
     *      Returns correlation bps = floor(F * 1e4) clamped at 0, and UCB bps = ceil(UCB * 1e4).
     */
    function computeGhzMetrics(GhzCounts memory c) public pure returns (uint256 correlationBps, int256 witnessUcbBps) {
        int256 S = 1e18;
        (int256 u, uint256 varSum, uint256 shots) = _zzzTerms(c.zzz, S);
        int256 numerator = S + u;
        int256 p;
        uint256 v;
        (p, v) = _parity(c.xxx, S, shots);
        numerator += p;
        varSum += v;
        (p, v) = _parity(c.xyy, S, shots);
        numerator -= p;
        varSum += v;
        (p, v) = _parity(c.yxy, S, shots);
        numerator -= p;
        varSum += v;
        (p, v) = _parity(c.yyx, S, shots);
        numerator -= p;
        varSum += v;

        int256 fidelity = numerator / 8;
        uint256 sigma = Math.sqrt(varSum / 64, Math.Rounding.Ceil); // 1e18 scale, rounded up
        int256 ucb = S / 2 - fidelity + int256(Math.ceilDiv(sigma * 195996, 100000)); // z = 1.95996

        correlationBps = fidelity > 0 ? (uint256(fidelity) * 1e4) / uint256(S) : 0;
        witnessUcbBps = ucb >= 0
            ? int256(Math.ceilDiv(uint256(ucb) * 1e4, uint256(S)))
            : -int256((uint256(-ucb) * 1e4) / uint256(S));
    }

    /// @dev <U> (1e18), Var(U)/N (1e36) and shot total for the Z-basis circuit.
    function _zzzTerms(uint32[8] memory zzz, int256 S) private pure returns (int256 u, uint256 varMean, uint256 shots) {
        for (uint256 i = 0; i < 8; i++) shots += zzz[i];
        if (shots == 0) revert InvalidGhzCounts();
        int256 n = int256(shots);
        int256 target = int256(uint256(zzz[0]) + uint256(zzz[7]));
        u = ((4 * target - n) * S) / n;          // truncates toward zero
        int256 eu2 = ((8 * target + n) * S) / n; // <U^2>
        varMean = uint256(eu2 * S - u * u) / shots;
    }

    /// @dev Parity expectation (1e18) and Var(mean) = (1 - P^2)/n (1e36). Shot total must equal ZZZ's.
    function _parity(uint32[8] memory counts, int256 S, uint256 shots) private pure returns (int256 p, uint256 varMean) {
        uint256 total;
        uint256 even;
        for (uint256 i = 0; i < 8; i++) {
            total += counts[i];
            // popcount of a 3-bit index is even for 0, 3, 5, 6
            if (i == 0 || i == 3 || i == 5 || i == 6) even += counts[i];
        }
        if (total != shots) revert InvalidGhzCounts(); // also rejects a missing (zero-shot) circuit
        int256 n = int256(total);
        p = ((2 * int256(even) - n) * S) / n;
        varMean = uint256(S * S - p * p) / total;
    }

    /// @dev Binds payload to s (digest, jobId) and requires signed metrics == recomputed metrics.
    function _checkRecomputedMetrics(Settlement calldata s, bytes calldata canonicalPayload) private pure {
        bytes32 computedHash = sha256(canonicalPayload);
        if (computedHash != s.blockHash) revert DigestMismatch(computedHash, s.blockHash);
        (string memory jobId, , GhzCounts memory counts) = abi.decode(canonicalPayload, (string, bytes32, GhzCounts));
        if (keccak256(bytes(jobId)) != keccak256(bytes(s.jobId))) revert PayloadJobIdMismatch();
        (uint256 corr, int256 ucb) = computeGhzMetrics(counts);
        if (corr != s.correlationBps || ucb != s.witnessUcbBps) {
            revert MetricsMismatch(s.correlationBps, s.witnessUcbBps, corr, ucb);
        }
    }

    /// @dev Builds the one-element signature array for the primary attester key.
    function _primarySingleSignature(bytes32 r, bytes32 sigS) private view returns (AttestationSignature[] memory sigs) {
        if (attestationThreshold > 1) revert ThresholdExceedsSingleSignature(attestationThreshold);
        if (attesterQx == bytes32(0) && attesterQy == bytes32(0)) revert AttesterNotSet();
        sigs = new AttestationSignature[](1);
        sigs[0] = AttestationSignature({r: r, sigS: sigS, qx: attesterQx, qy: attesterQy});
    }

    /**
     * @dev Internal shared settlement execution logic with full invariant verification.
     */
    function _executeSettlementInternal(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        AttestationSignature[] memory signatures
    ) internal returns (bytes32 idempotencyKey) {
        if (signatures.length < attestationThreshold) {
            revert InsufficientSignatures(signatures.length, attestationThreshold);
        }
        if (block.timestamp > s.deadline) revert SignatureExpired(s.deadline);
        if (s.recipient == address(0)) revert ZeroAddressRecipient();
        if (s.amountUSDC == 0) revert ZeroAmount();
        if (s.amountUSDC < MIN_SETTLEMENT_AMOUNT_USDC) {
            revert SettlementBelowMinimumAmount(s.amountUSDC, MIN_SETTLEMENT_AMOUNT_USDC);
        }
        if (s.amountUSDC > maxPayoutUSDC) revert AmountExceedsCap(s.amountUSDC, maxPayoutUSDC);

        // SEC-05: Proof key binds both blockHash and jobId
        bytes32 proofKey = keccak256(abi.encode(s.blockHash, keccak256(bytes(s.jobId))));
        if (executedProofs[proofKey]) {
            revert ProofAlreadyExecuted(s.blockHash);
        }

        bytes32 computedHash = sha256(canonicalPayload);
        if (computedHash != s.blockHash) revert DigestMismatch(computedHash, s.blockHash);

        // SEC-07: Adaptable threshold comparison against configurable minCorrelationBps.
        // POLICY EXCEPTION (invariant 3): a negative witness bypasses the correlation check entirely.
        if (s.correlationBps < minCorrelationBps && s.witnessUcbBps >= 0) {
            revert FidelityBelowThreshold(s.correlationBps, s.witnessUcbBps);
        }

        bytes32 digest = sha256(abi.encodePacked(settlementDigest(s)));

        // SEC-02: Validate M-of-N signatures and enforce distinct keys
        uint256 validSignaturesCount = 0;
        for (uint256 i = 0; i < signatures.length; i++) {
            AttestationSignature memory sig = signatures[i];
            bytes32 keyId = keccak256(abi.encodePacked(sig.qx, sig.qy));

            // Must be registered attester or active primary attester
            bool isAuthorized = isRegisteredAttester[keyId] ||
                (sig.qx == attesterQx && sig.qy == attesterQy && attesterQx != bytes32(0));
            if (!isAuthorized) {
                revert UnregisteredAttesterKey(keyId);
            }

            // Ensure no duplicate keys among submitted signatures
            for (uint256 j = 0; j < i; j++) {
                if (signatures[j].qx == sig.qx && signatures[j].qy == sig.qy) {
                    revert DuplicateAttesterSignature(keyId);
                }
            }

            // Verify P-256 signature (enforces low-s)
            if (!P256.verify(digest, sig.r, sig.sigS, sig.qx, sig.qy)) {
                revert InvalidAttestation();
            }

            validSignaturesCount++;
            if (validSignaturesCount >= attestationThreshold) {
                break;
            }
        }

        if (validSignaturesCount < attestationThreshold) {
            revert InsufficientSignatures(validSignaturesCount, attestationThreshold);
        }

        idempotencyKey = sha256(abi.encodePacked(s.blockHash));

        // Mark executed prior to transfer (CEI pattern)
        executedProofs[proofKey] = true;
        executedProofs[s.blockHash] = true;

        _payout(s.recipient, s.amountUSDC);

        emit SettlementExecuted(s.blockHash, idempotencyKey, s.recipient, s.amountUSDC, s.jobId, s.correlationBps);
    }

    /**
     * @dev Checks escrow balance, splits the protocol fee, and transfers USDC.
     */
    function _payout(address recipient, uint256 amountUSDC) private {
        // Escrow Balance Check
        uint256 availableEscrow = usdcToken.balanceOf(address(this));
        if (availableEscrow < amountUSDC) {
            revert InsufficientEscrowBalance(amountUSDC, availableEscrow);
        }

        // Calculate verification take-rate fee
        uint256 fee = (amountUSDC * protocolFeeBps) / 10000;

        // SEC-03: Minimum fee clamp (1 unit) prevents zero-fee evasion on micro-settlements
        if (fee == 0 && amountUSDC > 0 && protocolFeeBps > 0) {
            fee = 1;
        }

        // SEC-04: Route fee to non-zero treasury and net payout to recipient
        if (fee > 0) {
            usdcToken.safeTransfer(treasury, fee);
        }
        usdcToken.safeTransfer(recipient, amountUSDC - fee);
    }

    // --- Escrow & DAO Treasury Management ---

    /**
     * @notice Configures protocol verification take-rate fee (e.g. 200 bps = 2.0%).
     * @dev SEC-04: Enforces non-zero treasury when fee > 0.
     */
    function setProtocolFee(uint256 newFeeBps, address newTreasury) external onlyOwner {
        if (newFeeBps > MAX_PROTOCOL_FEE_BPS) revert InvalidProtocolFee(newFeeBps);
        if (newFeeBps > 0 && newTreasury == address(0)) revert ZeroTreasuryAddress();

        protocolFeeBps = newFeeBps;
        if (newTreasury != address(0)) {
            treasury = newTreasury;
        }
        emit ProtocolFeeUpdated(newFeeBps, treasury);
    }

    /**
     * @notice Allows any funder or DAO sponsor to deposit USDC into settlement escrow.
     * @dev SEC-01: Tracks depositsOf[msg.sender] and totalRecordedDeposits for pro-rata fairness.
     */
    function depositEscrow(uint256 amountUSDC) external nonReentrant whenNotPaused {
        if (amountUSDC == 0) revert ZeroAmount();
        depositsOf[msg.sender] += amountUSDC;
        totalRecordedDeposits += amountUSDC;
        usdcToken.safeTransferFrom(msg.sender, address(this), amountUSDC);
        emit EscrowDeposited(msg.sender, amountUSDC);
    }

    /**
     * @notice Pro-rata self-service refund allowing depositors to withdraw their fair unspent share.
     * @dev Prevents bank runs: refund is capped by the sponsor's pro-rata share of remaining physical balance.
     */
    function refundEscrow(uint256 amountUSDC) external nonReentrant whenNotPaused {
        if (amountUSDC == 0) revert ZeroAmount();
        if (depositsOf[msg.sender] < amountUSDC) {
            revert InsufficientDepositorBalance(amountUSDC, depositsOf[msg.sender]);
        }
        uint256 availableEscrow = usdcToken.balanceOf(address(this));
        if (availableEscrow == 0 || totalRecordedDeposits == 0) {
            revert InsufficientEscrowBalance(amountUSDC, 0);
        }

        // Pro-rata fair entitlement: sponsor can withdraw at most their proportional share of the active pool
        uint256 maxRefund = (depositsOf[msg.sender] * availableEscrow) / totalRecordedDeposits;
        if (amountUSDC > maxRefund) {
            revert RefundExceedsProRataShare(amountUSDC, maxRefund);
        }

        // Round the nominal deduction UP so truncation never favours the refunding depositor at the
        // expense of the remaining pool. Since amountUSDC <= floor(deposit * A / T), the ceiling is
        // still <= deposit; the clamp below is defensive only.
        uint256 nominalDeduction = Math.ceilDiv(amountUSDC * totalRecordedDeposits, availableEscrow);
        if (nominalDeduction > depositsOf[msg.sender]) {
            nominalDeduction = depositsOf[msg.sender];
        }
        depositsOf[msg.sender] -= nominalDeduction;
        totalRecordedDeposits -= nominalDeduction;

        usdcToken.safeTransfer(msg.sender, amountUSDC);
        emit EscrowRefunded(msg.sender, amountUSDC);
    }

    /**
     * @notice Returns total available USDC held in settlement escrow.
     */
    function escrowBalance() external view returns (uint256) {
        return usdcToken.balanceOf(address(this));
    }

    /**
     * @notice Registers the primary P-256 attester key and adds it to the attester pool.
     */
    function setAttester(bytes32 qx, bytes32 qy) external onlyOwner {
        if (!P256.isValidPublicKey(qx, qy)) revert InvalidAttesterKey();
        attesterQx = qx;
        attesterQy = qy;

        bytes32 keyId = keccak256(abi.encodePacked(qx, qy));
        if (!isRegisteredAttester[keyId]) {
            _registerKey(keyId);
            emit AttesterAdded(keyId, qx, qy);
        }
        emit AttesterUpdated(qx, qy);
    }

    /**
     * @notice Revokes the active primary P-256 attester key.
     */
    function revokeAttester() external onlyOwner {
        bytes32 keyId = keccak256(abi.encodePacked(attesterQx, attesterQy));
        if (isRegisteredAttester[keyId]) {
            // Emergency path: never reverts and never lowers attestationThreshold (fails closed).
            _unregisterKey(keyId);
        }
        attesterQx = bytes32(0);
        attesterQy = bytes32(0);
        emit AttesterUpdated(bytes32(0), bytes32(0));
    }

    /**
     * @notice Registers a new P-256 attester key into the M-of-N pool (SEC-02).
     */
    function addAttester(bytes32 qx, bytes32 qy) external onlyOwner {
        if (!P256.isValidPublicKey(qx, qy)) revert InvalidAttesterKey();
        bytes32 keyId = keccak256(abi.encodePacked(qx, qy));
        if (isRegisteredAttester[keyId]) revert InvalidAttesterKey();

        _registerKey(keyId);
        emit AttesterAdded(keyId, qx, qy);
    }

    /**
     * @notice Removes a P-256 attester key from the M-of-N pool (SEC-02).
     */
    function removeAttester(bytes32 qx, bytes32 qy) external onlyOwner {
        bytes32 keyId = keccak256(abi.encodePacked(qx, qy));
        if (!isRegisteredAttester[keyId]) revert UnregisteredAttesterKey(keyId);

        // Never downgrade M-of-N implicitly: the owner must lower the threshold first.
        // Removing the last key (0 remaining) is allowed - nothing can sign, so it fails closed.
        uint256 remaining = registeredAttesterKeys.length - 1;
        if (remaining > 0 && remaining < attestationThreshold) {
            revert RemovalBreaksThreshold(attestationThreshold, remaining);
        }

        _unregisterKey(keyId);

        if (attesterQx == qx && attesterQy == qy) {
            attesterQx = bytes32(0);
            attesterQy = bytes32(0);
        }

        emit AttesterRemoved(keyId, qx, qy);
    }

    /// @dev Adds keyId to the registry and enumeration. Caller must ensure it is not registered.
    function _registerKey(bytes32 keyId) private {
        isRegisteredAttester[keyId] = true;
        registeredAttesterKeys.push(keyId);
        attesterKeyIndex[keyId] = registeredAttesterKeys.length;
    }

    /// @dev O(1) swap-and-pop removal from the registry and enumeration.
    function _unregisterKey(bytes32 keyId) private {
        isRegisteredAttester[keyId] = false;
        uint256 idx = attesterKeyIndex[keyId];
        if (idx == 0) return;
        uint256 last = registeredAttesterKeys.length;
        if (idx != last) {
            bytes32 moved = registeredAttesterKeys[last - 1];
            registeredAttesterKeys[idx - 1] = moved;
            attesterKeyIndex[moved] = idx;
        }
        registeredAttesterKeys.pop();
        delete attesterKeyIndex[keyId];
    }

    /**
     * @notice Sets required M-of-N threshold (SEC-02).
     */
    function setAttestationThreshold(uint256 newThreshold) external onlyOwner {
        if (newThreshold == 0 || newThreshold > registeredAttesterKeys.length) {
            revert InvalidAttestationThreshold(newThreshold, registeredAttesterKeys.length);
        }
        attestationThreshold = newThreshold;
        emit AttestationThresholdUpdated(newThreshold);
    }

    /**
     * @notice Sets minimum physical correlation threshold (SEC-07).
     */
    function setMinCorrelationBps(uint256 newMinBps) external onlyOwner {
        if (newMinBps < MIN_CORRELATION_FLOOR_BPS || newMinBps > 10000) {
            revert InvalidCorrelationThreshold(newMinBps);
        }
        minCorrelationBps = newMinBps;
        emit MinCorrelationThresholdUpdated(newMinBps);
    }

    /**
     * @notice Sets the per-settlement payout cap in USDC (6 decimals); zero refuses all settlements.
     */
    function setMaxPayout(uint256 maxUSDC) external onlyOwner {
        maxPayoutUSDC = maxUSDC;
        emit MaxPayoutUpdated(maxUSDC);
    }

    /**
     * @notice Enables or disables the attester-supplied-metrics entrypoints. Disabled on deploy.
     */
    function setLegacySettlementAllowed(bool allowed) external onlyOwner {
        if (allowed && strictModeLocked) revert StrictModeLocked();
        legacySettlementAllowed = allowed;
        emit LegacySettlementAllowedUpdated(allowed);
    }

    /**
     * @notice Permanently disables the legacy (attester-supplied metrics) entrypoints. Irreversible.
     */
    function lockStrictMode() external onlyOwner {
        legacySettlementAllowed = false;
        strictModeLocked = true;
        emit LegacySettlementAllowedUpdated(false);
        emit StrictModePermanentlyLocked();
    }

    /**
     * @notice Pauses contract settlements in an emergency.
     */
    function pause() external onlyOwner {
        _pause();
    }

    /**
     * @notice Unpauses contract settlements.
     */
    function unpause() external onlyOwner {
        _unpause();
    }

    /**
     * @notice Emergency withdrawal of accidentally trapped third-party tokens when paused.
     * @dev SEC-01: Explicitly forbids withdrawing usdcToken, eliminating escrow drain risks.
     */
    function emergencyWithdraw(
        address token,
        address to,
        uint256 amount
    ) external nonReentrant onlyOwner whenPaused {
        if (token == address(usdcToken)) revert CannotEmergencyWithdrawEscrowToken();
        if (to == address(0)) revert ZeroAddressRecipient();
        IERC20(token).safeTransfer(to, amount);
        emit EmergencyWithdrawn(token, to, amount);
    }
}
