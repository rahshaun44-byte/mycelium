// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {Ownable2Step, Ownable} from "@openzeppelin/contracts/access/Ownable2Step.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {P256} from "@openzeppelin/contracts/utils/cryptography/P256.sol";

/**
 * @title QuantumFlexUSDCSettler
 * @author QuantumFlex Core / Track 4 Autonomous DAO Settlement
 * @notice Production-grade EVM settlement contract on Base L2 that releases USDC bounties
 *         only for EIP-712 settlements signed by a registered P-256 hardware attester key.
 *
 * Ground Truth Invariants Enforced:
 * 1. Hardware Attestation: sha256(abi.encodePacked(settlementDigest(s))) is signed by the
 *    registered P-256 attester key (low-s only); the signature binds chain and contract
 * 2. Canonical Digest Integrity: sha256(canonicalPayload) == s.blockHash
 * 3. Physical Quantum Threshold: correlationBps >= 8500 (85.00%) OR witnessUcbBps < 0
 * 4. Replay Protection: s.blockHash is registered upon execution; duplicate runs fail-closed
 * 5. Payout Cap: amountUSDC <= maxPayoutUSDC; a cap of zero (fresh deploy) refuses all payouts
 * 6. Fail-Closed Defaults: no attester key set means no settlement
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

    // --- Constants ---

    /// @notice Minimum Bell / GHZ correlation threshold: 85.00% (8500 basis points)
    uint256 public constant CORRELATION_THRESHOLD_BPS = 8500;

    /// @notice Maximum protocol fee ceiling: 10.00% (1000 basis points)
    uint256 public constant MAX_PROTOCOL_FEE_BPS = 1000;

    /// @notice EIP-712 type hash of the attested Settlement struct
    bytes32 public constant SETTLEMENT_TYPEHASH = keccak256(
        "Settlement(bytes32 blockHash,string jobId,address recipient,uint256 amountUSDC,"
        "uint256 correlationBps,int256 witnessUcbBps,uint256 deadline)"
    );

    // --- Immutables & Storage ---

    /// @notice USDC ERC-20 token address (Base Sepolia: 0x036CbD53842c5426634e7929541eC2318f3dCF7e)
    IERC20 public immutable usdcToken;

    /// @notice Protocol take-rate fee in basis points (e.g. 200 = 2.0%)
    uint256 public protocolFeeBps;

    /// @notice Treasury address receiving verification take-rate fees
    address public treasury;

    /// @notice Tracks executed proof block hashes to prevent double-spending
    mapping(bytes32 => bool) public executedProofs;

    /// @notice P-256 attester public key X coordinate (zero pair = unset)
    bytes32 public attesterQx;

    /// @notice P-256 attester public key Y coordinate (zero pair = unset)
    bytes32 public attesterQy;

    /// @notice Maximum USDC (6 decimals) payable per settlement; zero refuses all settlements
    uint256 public maxPayoutUSDC;

    // --- Custom Errors ---

    error AttesterNotSet();
    error SignatureExpired(uint256 deadline);
    error ZeroAddressRecipient();
    error ZeroAmount();
    error AmountExceedsCap(uint256 amount, uint256 cap);
    error ProofAlreadyExecuted(bytes32 blockHash);
    error DigestMismatch(bytes32 computed, bytes32 expected);
    error FidelityBelowThreshold(uint256 correlationBps, int256 witnessUcbBps);
    error InvalidAttestation();
    error InvalidAttesterKey();
    error InsufficientEscrowBalance(uint256 requested, uint256 available);
    error InvalidProtocolFee(uint256 feeBps);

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
    event AttesterUpdated(bytes32 qx, bytes32 qy);
    event MaxPayoutUpdated(uint256 maxUSDC);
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
}


    // --- Attestation ---

    /**
     * @notice EIP-712 digest of a settlement for the current chain and this contract.
     * @dev The attester signs sha256(abi.encodePacked(digest)) (Android SHA256withECDSA over the digest).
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
     * @notice Settles a micro-payment of USDC to s.recipient for a P-256 attested settlement.
     * @param s The attested settlement (amount in 6 decimals, e.g. 20 * 10^6 for 20 USDC).
     * @param canonicalPayload Canonical compact JSON payload bytes; sha256 must equal s.blockHash.
     * @param r P-256 signature r component.
     * @param sigS P-256 signature s component (low-s only).
     * @return idempotencyKey Deterministic SHA-256 hash of the blockHash for accounting and receipt.
     */
    function executeMicroSettlement(
        Settlement calldata s,
        bytes calldata canonicalPayload,
        bytes32 r,
        bytes32 sigS
    ) external nonReentrant whenNotPaused returns (bytes32 idempotencyKey) {
        if (attesterQx == bytes32(0) && attesterQy == bytes32(0)) revert AttesterNotSet();
        if (block.timestamp > s.deadline) revert SignatureExpired(s.deadline);
        if (s.recipient == address(0)) revert ZeroAddressRecipient();
        if (s.amountUSDC == 0) revert ZeroAmount();
        if (s.amountUSDC > maxPayoutUSDC) revert AmountExceedsCap(s.amountUSDC, maxPayoutUSDC);
        if (executedProofs[s.blockHash]) revert ProofAlreadyExecuted(s.blockHash);

        bytes32 computedHash = sha256(canonicalPayload);
        if (computedHash != s.blockHash) revert DigestMismatch(computedHash, s.blockHash);

        // Must meet >= 85.00% correlation OR have strict negative entanglement witness UCB
        if (s.correlationBps < CORRELATION_THRESHOLD_BPS && s.witnessUcbBps >= 0) {
            revert FidelityBelowThreshold(s.correlationBps, s.witnessUcbBps);
        }

        // P256.verify rejects high-s signatures (s > N/2), so signatures are non-malleable
        if (!P256.verify(sha256(abi.encodePacked(settlementDigest(s))), r, sigS, attesterQx, attesterQy)) {
            revert InvalidAttestation();
        }

        // Derive deterministic idempotency key
        idempotencyKey = sha256(abi.encodePacked(s.blockHash));

        // Mark executed prior to transfer (CEI pattern)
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

        // Atomically route fee to treasury and net payout to compute provider
        if (fee > 0 && treasury != address(0)) {
            usdcToken.safeTransfer(treasury, fee);
        }
        usdcToken.safeTransfer(recipient, amountUSDC - fee);
    }

    // --- Escrow & DAO Treasury Management ---

    /**
     * @notice Configures protocol verification take-rate fee (e.g. 200 bps = 2.0%).
     * @param newFeeBps Fee in basis points (max 1000 = 10.00%).
     * @param newTreasury Destination treasury address receiving protocol fees.
     */
    function setProtocolFee(uint256 newFeeBps, address newTreasury) external onlyOwner {
        if (newFeeBps > MAX_PROTOCOL_FEE_BPS) revert InvalidProtocolFee(newFeeBps);
        protocolFeeBps = newFeeBps;
        if (newTreasury != address(0)) {
            treasury = newTreasury;
        }
        emit ProtocolFeeUpdated(newFeeBps, treasury);
    }

    /**
     * @notice Allows any funder or DAO sponsor to deposit USDC into the settlement escrow.
     * @param amountUSDC Amount of USDC to deposit (must be pre-approved).
     */
    function depositEscrow(uint256 amountUSDC) external nonReentrant whenNotPaused {
        if (amountUSDC == 0) revert ZeroAmount();
        usdcToken.safeTransferFrom(msg.sender, address(this), amountUSDC);
        emit EscrowDeposited(msg.sender, amountUSDC);
    }

    /**
     * @notice Returns total available USDC held in settlement escrow.
     */
    function escrowBalance() external view returns (uint256) {
        return usdcToken.balanceOf(address(this));
    }

    /**
     * @notice Registers the P-256 attester public key; must be a point on the curve.
     */
    function setAttester(bytes32 qx, bytes32 qy) external onlyOwner {
        if (!P256.isValidPublicKey(qx, qy)) revert InvalidAttesterKey();
        attesterQx = qx;
        attesterQy = qy;
        emit AttesterUpdated(qx, qy);
    }

    /**
     * @notice Revokes the active P-256 attester key, halting all settlements fail-closed.
     */
    function revokeAttester() external onlyOwner {
        attesterQx = bytes32(0);
        attesterQy = bytes32(0);
        emit AttesterUpdated(bytes32(0), bytes32(0));
    }

    /**
     * @notice Sets the per-settlement payout cap in USDC (6 decimals); zero refuses all settlements.
     */
    function setMaxPayout(uint256 maxUSDC) external onlyOwner {
        maxPayoutUSDC = maxUSDC;
        emit MaxPayoutUpdated(maxUSDC);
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
     * @notice Emergency withdrawal of trapped tokens by DAO owner when paused.
     */
    function emergencyWithdraw(
        address token,
        address to,
        uint256 amount
    ) external nonReentrant onlyOwner whenPaused {
        require(to != address(0), "Invalid recipient");
        IERC20(token).safeTransfer(to, amount);
        emit EmergencyWithdrawn(token, to, amount);
    }
}
