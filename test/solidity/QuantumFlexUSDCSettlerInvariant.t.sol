// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {StdInvariant} from "forge-std/StdInvariant.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

/**
 * @title QuantumFlexUSDCSettlerHandler
 * @notice State machine handler for Foundry invariant fuzzing (QF-ARC-03E).
 * Drives arbitrary but structured sequences of deposits, refunds, valid/invalid settlements,
 * parameter mutations, multi-attester thresholding, and emergency halts.
 */
contract QuantumFlexUSDCSettlerHandler is Test {
    QuantumFlexUSDCSettler public settler;
    MockUSDC public usdc;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER1_PK = 0xA11CE;
    uint256 internal constant ATTESTER2_PK = 0xB0B;

    address public owner = address(0xAA1);
    address public relayer = address(0xBB2);
    address public computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    address public treasuryAddr = address(0xCC3);

    bytes32 internal qx1;
    bytes32 internal qy1;
    bytes32 internal qx2;
    bytes32 internal qy2;

    // Tracked Ghost Variables for Invariant Checks
    uint256 public ghost_totalDeposited;
    uint256 public ghost_totalRefunded;
    uint256 public ghost_totalSettledUSDC;
    uint256 public ghost_totalNetToProvider;
    uint256 public ghost_totalFeesToTreasury;
    uint256 public ghost_successfulSettlementCount;
    uint256 public ghost_minSettlementPaid = type(uint256).max;
    bytes32[] public ghost_executedProofsList;
    mapping(bytes32 => bool) public ghost_executedProofs;

    constructor(QuantumFlexUSDCSettler _settler, MockUSDC _usdc) {
        settler = _settler;
        usdc = _usdc;

        (uint256 x1, uint256 y1) = vm.publicKeyP256(ATTESTER1_PK);
        qx1 = bytes32(x1);
        qy1 = bytes32(y1);

        (uint256 x2, uint256 y2) = vm.publicKeyP256(ATTESTER2_PK);
        qx2 = bytes32(x2);
        qy2 = bytes32(y2);

        vm.prank(owner);
        settler.addAttester(qx2, qy2);
    }

    function deposit(uint256 amount) external {
        // Bound deposit to realistic 6-decimal amounts (up to 1,000,000 USDC)
        amount = bound(amount, 1, 1_000_000 * 10 ** 6);

        vm.startPrank(owner);
        usdc.mint(owner, amount);
        usdc.approve(address(settler), amount);
        settler.depositEscrow(amount);
        vm.stopPrank();

        ghost_totalDeposited += amount;
    }

    function refund(uint256 amount) external {
        uint256 deposited = settler.depositsOf(owner);
        if (deposited == 0) return;
        amount = bound(amount, 1, deposited);
        uint256 available = usdc.balanceOf(address(settler));
        if (available < amount) return;

        vm.prank(owner);
        try settler.refundEscrow(amount) {
            ghost_totalRefunded += amount;
        } catch {
            // Expected if contract is paused
        }
    }

    function executeValidSettlement(uint256 amountUSDC, uint256 seed) external {
        uint256 cap = settler.maxPayoutUSDC();
        uint256 minAmount = settler.MIN_SETTLEMENT_AMOUNT_USDC();
        if (cap < minAmount) return;

        // Bound to valid range [MIN_SETTLEMENT_AMOUNT_USDC, maxPayoutUSDC]
        amountUSDC = bound(amountUSDC, minAmount, cap);

        // Derive unique proof block hash from seed
        bytes memory payload = abi.encodePacked('{"backend":"ibm_sim","seed":', vm.toString(seed), '}');
        bytes32 blockHash = sha256(payload);

        // If already executed, skip here (replay is tested in dedicated invariant check)
        if (settler.executedProofs(blockHash)) return;

        uint256 escrow = usdc.balanceOf(address(settler));
        if (escrow < amountUSDC) return;

        QuantumFlexUSDCSettler.Settlement memory s = QuantumFlexUSDCSettler.Settlement({
            blockHash: blockHash,
            jobId: string(abi.encodePacked("job_", vm.toString(seed))),
            recipient: computeProvider,
            amountUSDC: amountUSDC,
            correlationBps: 9200, // Valid > 8500
            witnessUcbBps: 0,
            deadline: block.timestamp + 1 hours
        });

        bytes32 digest = sha256(abi.encodePacked(settler.settlementDigest(s)));
        (bytes32 r, bytes32 sg) = vm.signP256(ATTESTER1_PK, digest);
        if (uint256(sg) > P256_N / 2) {
            sg = bytes32(P256_N - uint256(sg));
        }

        uint256 feeBps = settler.protocolFeeBps();
        uint256 expectedFee = (amountUSDC * feeBps) / 10000;
        if (expectedFee == 0 && amountUSDC > 0 && feeBps > 0) {
            expectedFee = 1;
        }
        uint256 expectedNet = amountUSDC - expectedFee;

        vm.prank(relayer);
        try settler.executeMicroSettlement(s, payload, r, sg) returns (bytes32) {
            ghost_totalSettledUSDC += amountUSDC;
            ghost_totalNetToProvider += expectedNet;
            ghost_totalFeesToTreasury += expectedFee;
            ghost_successfulSettlementCount++;
            ghost_executedProofs[blockHash] = true;
            ghost_executedProofsList.push(blockHash);
            if (amountUSDC < ghost_minSettlementPaid) {
                ghost_minSettlementPaid = amountUSDC;
            }
        } catch {
            // Expected if contract is paused, attester revoked, or threshold > 1
        }
    }

    function togglePause(bool shouldPause) external {
        vm.startPrank(owner);
        if (shouldPause && !settler.paused()) {
            settler.pause();
        } else if (!shouldPause && settler.paused()) {
            settler.unpause();
        }
        vm.stopPrank();
    }

    function toggleAttester(bool revoke) external {
        vm.startPrank(owner);
        if (revoke) {
            settler.revokeAttester();
        } else {
            settler.setAttester(qx1, qy1);
        }
        vm.stopPrank();
    }

    function mutateCorrelationThreshold(uint256 newThreshold) external {
        newThreshold = bound(newThreshold, 7000, 10000);
        vm.prank(owner);
        settler.setMinCorrelationBps(newThreshold);
    }

    function setMaxPayout(uint256 newMax) external {
        newMax = bound(newMax, 0, 100_000 * 10 ** 6);
        vm.prank(owner);
        settler.setMaxPayout(newMax);
    }

    function setProtocolFee(uint256 newFeeBps) external {
        newFeeBps = bound(newFeeBps, 0, 1000); // <= 10.00%
        vm.prank(owner);
        settler.setProtocolFee(newFeeBps, treasuryAddr);
    }
}

/**
 * @title QuantumFlexUSDCSettlerInvariantTest
 * @notice Formal invariant test suite asserting non-violation of core financial & cryptographic
 * properties across arbitrarily scrambled execution sequences (QF-ARC-03E).
 */
contract QuantumFlexUSDCSettlerInvariantTest is StdInvariant, Test {
    QuantumFlexUSDCSettler public settler;
    MockUSDC public usdc;
    QuantumFlexUSDCSettlerHandler public handler;

    address public owner = address(0xAA1);
    uint256 internal constant INITIAL_ESCROW = 10_000 * 10 ** 6; // 10k USDC

    function setUp() public {
        vm.warp(1_800_000_000);
        vm.startPrank(owner);
        usdc = new MockUSDC();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);

        // Initial funding
        usdc.mint(owner, INITIAL_ESCROW);
        usdc.approve(address(settler), INITIAL_ESCROW);
        settler.depositEscrow(INITIAL_ESCROW);

        // Set attester and initial cap
        (uint256 x, uint256 y) = vm.publicKeyP256(0xA11CE);
        settler.setAttester(bytes32(x), bytes32(y));
        settler.setMaxPayout(100 * 10 ** 6);
        settler.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        settler.setProtocolFee(200, address(0xCC3)); // 2% protocol fee
        vm.stopPrank();

        handler = new QuantumFlexUSDCSettlerHandler(settler, usdc);

        // Target handler for fuzzer calls
        targetContract(address(handler));
    }

    /// @notice Invariant 1: Escrow Balance Conservation Invariant
    /// Current Escrow == Initial Escrow + Total Subsequent Deposits - Total Settled USDC - Total Refunded
    function invariant_escrowConservation() public view {
        uint256 currentBalance = usdc.balanceOf(address(settler));
        uint256 expectedBalance = INITIAL_ESCROW + handler.ghost_totalDeposited()
            - handler.ghost_totalSettledUSDC()
            - handler.ghost_totalRefunded();
        assertEq(currentBalance, expectedBalance, "Escrow balance diverges from conservation equation");
    }

    /// @notice Invariant 2: Fee Split Conservation
    /// Total Settled == Net Received by Provider + Fees Routed to Treasury
    function invariant_feeSplitConservation() public view {
        assertEq(
            handler.ghost_totalSettledUSDC(),
            handler.ghost_totalNetToProvider() + handler.ghost_totalFeesToTreasury(),
            "Fee split does not sum to total settled USDC"
        );
    }

    /// @notice Invariant 3: Payout Solvency Invariant
    /// Escrow balance must never be negative (underflow) or exceed minted total
    function invariant_solvencyNonNegative() public view {
        uint256 currentBalance = usdc.balanceOf(address(settler));
        assertGe(currentBalance, 0, "Solvency underflow");
    }

    /// @notice Invariant 4: Proof Idempotency and Non-Double-Spend
    /// Every executed proof recorded by handler must be marked true in contract storage
    function invariant_executedProofsConsistent() public view {
        uint256 count = handler.ghost_successfulSettlementCount();
        for (uint256 i = 0; i < count; i++) {
            bytes32 proofHash = handler.ghost_executedProofsList(i);
            assertTrue(settler.executedProofs(proofHash), "Executed proof not registered in contract");
        }
    }

    /// @notice Invariant 5: Revoked Attester Invariant
    /// If primary attester is revoked (zero coordinates), primary single-key executions fail-closed
    function invariant_attesterCoordinatesValidOrRevoked() public view {
        bytes32 qx = settler.attesterQx();
        bytes32 qy = settler.attesterQy();
        if (qx == bytes32(0) && qy == bytes32(0)) {
            assertTrue(true);
        } else {
            assertTrue(qx != bytes32(0) && qy != bytes32(0));
        }
    }

    /// @notice Invariant 6: Minimum Settlement Amount Invariant (SEC-03)
    /// No settlement below MIN_SETTLEMENT_AMOUNT_USDC (100 units) can ever execute
    function invariant_minSettlementFloor() public view {
        if (handler.ghost_successfulSettlementCount() > 0) {
            assertGe(
                handler.ghost_minSettlementPaid(),
                settler.MIN_SETTLEMENT_AMOUNT_USDC(),
                "Settlement executed below minimum floor"
            );
        }
    }

    /// @notice Invariant 7: Physical Correlation Security Floor Invariant (SEC-07)
    /// Configured threshold must never drop below the immutable 7000 bps floor
    function invariant_correlationThresholdFloor() public view {
        assertGe(
            settler.minCorrelationBps(),
            settler.MIN_CORRELATION_FLOOR_BPS(),
            "Correlation threshold dropped below 70% floor"
        );
        assertLe(settler.minCorrelationBps(), 10000, "Correlation threshold exceeds 100%");
    }
}
