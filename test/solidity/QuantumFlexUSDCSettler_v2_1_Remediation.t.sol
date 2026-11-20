// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

contract MockTrappedToken is MockUSDC {}

contract QuantumFlexUSDCSettler_v2_1_RemediationTest is Test {
    QuantumFlexUSDCSettler public settler;
    MockUSDC public usdc;
    MockTrappedToken public trappedToken;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER1_PK = 0xA11CE;
    uint256 internal constant ATTESTER2_PK = 0xB0B;
    uint256 internal constant UNREGISTERED_PK = 0xBAD;

    address public owner = address(0xAA1);
    address public relayer = address(0xBB2);
    address public computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    address public treasuryAddr = address(0xCC3);
    address public depositorAlice = address(0xDD4);

    bytes32 internal qx1;
    bytes32 internal qy1;
    bytes32 internal qx2;
    bytes32 internal qy2;

    bytes public testPayload = bytes('{"backend":"ibm_fez","correlation":0.9258,"job_id":"job_alpha","shots":256}');
    bytes32 public testBlockHash;

    function setUp() public {
        vm.warp(1_800_000_000);
        testBlockHash = sha256(testPayload);

        vm.startPrank(owner);
        usdc = new MockUSDC();
        trappedToken = new MockTrappedToken();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);

        (uint256 x1, uint256 y1) = vm.publicKeyP256(ATTESTER1_PK);
        qx1 = bytes32(x1);
        qy1 = bytes32(y1);

        (uint256 x2, uint256 y2) = vm.publicKeyP256(ATTESTER2_PK);
        qx2 = bytes32(x2);
        qy2 = bytes32(y2);

        settler.setAttester(qx1, qy1);
        settler.setMaxPayout(100 * 10 ** 6);
        settler.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        settler.setProtocolFee(200, treasuryAddr); // 2.0%
        vm.stopPrank();

        // Alice funds escrow
        vm.startPrank(depositorAlice);
        usdc.mint(depositorAlice, 1000 * 10 ** 6);
        usdc.approve(address(settler), 1000 * 10 ** 6);
        settler.depositEscrow(1000 * 10 ** 6);
        vm.stopPrank();
    }

    // ------------------------------------------------------------- Helpers

    function _settlement(
        bytes32 blockHash,
        string memory jobId,
        uint256 amount,
        uint256 corr,
        int256 witness
    ) internal view returns (QuantumFlexUSDCSettler.Settlement memory) {
        return QuantumFlexUSDCSettler.Settlement({
            blockHash: blockHash,
            jobId: jobId,
            recipient: computeProvider,
            amountUSDC: amount,
            correlationBps: corr,
            witnessUcbBps: witness,
            deadline: block.timestamp + 1 hours
        });
    }

    function _sign(
        QuantumFlexUSDCSettler.Settlement memory s,
        uint256 pk
    ) internal view returns (bytes32 r, bytes32 sigS) {
        bytes32 digest = sha256(abi.encodePacked(settler.settlementDigest(s)));
        (bytes32 rr, bytes32 ss) = vm.signP256(pk, digest);
        if (uint256(ss) > P256_N / 2) {
            ss = bytes32(P256_N - uint256(ss));
        }
        return (rr, ss);
    }

    // =============================================================
    // SEC-01 Tests: Escrow Custody & Non-Custodial Refunds
    // =============================================================

    function test_SEC01_EmergencyWithdraw_CannotWithdrawUSDC_Reverts() public {
        vm.startPrank(owner);
        settler.pause();
        vm.expectRevert(QuantumFlexUSDCSettler.CannotEmergencyWithdrawEscrowToken.selector);
        settler.emergencyWithdraw(address(usdc), owner, 100 * 10 ** 6);
        vm.stopPrank();
    }

    function test_SEC01_EmergencyWithdraw_CanWithdrawOtherToken() public {
        trappedToken.mint(address(settler), 500 * 10 ** 6);

        vm.startPrank(owner);
        settler.pause();
        settler.emergencyWithdraw(address(trappedToken), owner, 500 * 10 ** 6);
        vm.stopPrank();

        assertEq(trappedToken.balanceOf(owner), 500 * 10 ** 6);
        assertEq(trappedToken.balanceOf(address(settler)), 0);
    }

    function test_SEC01_RefundEscrow_DepositorCanReclaimUnspent() public {
        uint256 initialAliceUSDC = usdc.balanceOf(depositorAlice);
        assertEq(settler.depositsOf(depositorAlice), 1000 * 10 ** 6);

        vm.prank(depositorAlice);
        settler.refundEscrow(400 * 10 ** 6);

        assertEq(usdc.balanceOf(depositorAlice), initialAliceUSDC + 400 * 10 ** 6);
        assertEq(settler.depositsOf(depositorAlice), 600 * 10 ** 6);
        assertEq(settler.escrowBalance(), 600 * 10 ** 6);
    }

    function test_SEC01_RefundEscrow_CannotRefundMoreThanDeposited_Reverts() public {
        vm.prank(depositorAlice);
        vm.expectRevert(
            abi.encodeWithSelector(
                QuantumFlexUSDCSettler.InsufficientDepositorBalance.selector,
                1001 * 10 ** 6,
                1000 * 10 ** 6
            )
        );
        settler.refundEscrow(1001 * 10 ** 6);
    }

    // =============================================================
    // SEC-02 Tests: M-of-N Threshold Attestation
    // =============================================================

    function test_SEC02_AddAndRemoveAttester() public {
        vm.startPrank(owner);
        assertEq(settler.registeredAttestersCount(), 1);

        settler.addAttester(qx2, qy2);
        assertEq(settler.registeredAttestersCount(), 2);
        assertTrue(settler.isRegisteredAttester(keccak256(abi.encodePacked(qx2, qy2))));

        settler.removeAttester(qx2, qy2);
        assertEq(settler.registeredAttestersCount(), 1);
        assertFalse(settler.isRegisteredAttester(keccak256(abi.encodePacked(qx2, qy2))));
        vm.stopPrank();
    }

    function test_SEC02_SetThreshold_BoundsCheck() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);

        // Threshold = 0 reverts
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InvalidAttestationThreshold.selector, 0, 2)
        );
        settler.setAttestationThreshold(0);

        // Threshold = 3 (> 2) reverts
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InvalidAttestationThreshold.selector, 3, 2)
        );
        settler.setAttestationThreshold(3);

        // Threshold = 2 succeeds
        settler.setAttestationThreshold(2);
        assertEq(settler.attestationThreshold(), 2);
        vm.stopPrank();
    }

    function test_SEC02_Threshold2_SingleSignature_Reverts() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_alpha", 10 * 10 ** 6, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.ThresholdExceedsSingleSignature.selector, 2)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC02_Threshold2_TwoSignatures_Succeeds() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_alpha", 10 * 10 ** 6, 9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s, ATTESTER1_PK);
        (bytes32 r2, bytes32 sg2) = _sign(s, ATTESTER2_PK);

        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](2);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1});
        sigs[1] = QuantumFlexUSDCSettler.AttestationSignature({r: r2, sigS: sg2, qx: qx2, qy: qy2});

        uint256 beforeProvider = usdc.balanceOf(computeProvider);
        bytes32 key = settler.executeMicroSettlementThreshold(s, testPayload, sigs);
        assertEq(key, sha256(abi.encodePacked(testBlockHash)));
        assertEq(usdc.balanceOf(computeProvider), beforeProvider + 9_800_000); // 10 USDC - 2% fee
    }

    function test_SEC02_Threshold2_DuplicateSignatures_Reverts() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_alpha", 10 * 10 ** 6, 9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s, ATTESTER1_PK);

        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](2);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1});
        sigs[1] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1}); // Duplicate

        bytes32 keyId1 = keccak256(abi.encodePacked(qx1, qy1));
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.DuplicateAttesterSignature.selector, keyId1)
        );
        settler.executeMicroSettlementThreshold(s, testPayload, sigs);
    }

    function test_SEC02_Threshold2_UnregisteredAttester_Reverts() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.stopPrank();

        (uint256 xBad, uint256 yBad) = vm.publicKeyP256(UNREGISTERED_PK);
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_alpha", 10 * 10 ** 6, 9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s, ATTESTER1_PK);
        (bytes32 rBad, bytes32 sgBad) = _sign(s, UNREGISTERED_PK);

        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](2);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1});
        sigs[1] = QuantumFlexUSDCSettler.AttestationSignature({
            r: rBad,
            sigS: sgBad,
            qx: bytes32(xBad),
            qy: bytes32(yBad)
        });

        bytes32 keyIdBad = keccak256(abi.encodePacked(bytes32(xBad), bytes32(yBad)));
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.UnregisteredAttesterKey.selector, keyIdBad)
        );
        settler.executeMicroSettlementThreshold(s, testPayload, sigs);
    }

    // =============================================================
    // SEC-03 Tests: Minimum Gross Settlement Economics (0, 1, 2, 49, 50, 99, 100)
    // =============================================================

    function test_SEC03_Boundary_0_RevertsZeroAmount() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b0", 0, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(QuantumFlexUSDCSettler.ZeroAmount.selector);
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_1_RevertsBelowMinimum() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b1", 1, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.SettlementBelowMinimumAmount.selector, 1, 100)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_2_RevertsBelowMinimum() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b2", 2, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.SettlementBelowMinimumAmount.selector, 2, 100)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_49_RevertsBelowMinimum() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b49", 49, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.SettlementBelowMinimumAmount.selector, 49, 100)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_50_RevertsBelowMinimum() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b50", 50, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.SettlementBelowMinimumAmount.selector, 50, 100)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_99_RevertsBelowMinimum() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b99", 99, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.SettlementBelowMinimumAmount.selector, 99, 100)
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_SEC03_Boundary_100_Succeeds2PercentFee() public {
        // At 100 base units ($0.000100 USDC), 2% protocol fee is exactly 2 units.
        // Recipient receives 98 units, treasury receives 2 units. Zero fee capture distortion!
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b100", 100, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        uint256 treasuryBefore = usdc.balanceOf(treasuryAddr);
        uint256 recipientBefore = usdc.balanceOf(computeProvider);

        settler.executeMicroSettlement(s, testPayload, r, sg);

        assertEq(usdc.balanceOf(treasuryAddr), treasuryBefore + 2, "Treasury receives exactly 2% (2 units)");
        assertEq(usdc.balanceOf(computeProvider), recipientBefore + 98, "Recipient receives net 98 units");
    }

    function test_SEC03_Boundary_100_ZeroFeeBps_Succeeds() public {
        vm.prank(owner);
        settler.setProtocolFee(0, treasuryAddr);

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_b100_zero", 100, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        uint256 treasuryBefore = usdc.balanceOf(treasuryAddr);
        uint256 recipientBefore = usdc.balanceOf(computeProvider);

        settler.executeMicroSettlement(s, testPayload, r, sg);

        assertEq(usdc.balanceOf(treasuryAddr), treasuryBefore, "Treasury receives 0 units when feeBps is 0");
        assertEq(usdc.balanceOf(computeProvider), recipientBefore + 100, "Recipient receives 100 units");
    }

    // =============================================================
    // SEC-04 Tests: Treasury Zero Address Rejection
    // =============================================================

    function test_SEC04_SetProtocolFee_ZeroTreasury_Reverts() public {
        vm.prank(owner);
        vm.expectRevert(QuantumFlexUSDCSettler.ZeroTreasuryAddress.selector);
        settler.setProtocolFee(200, address(0));
    }

    // =============================================================
    // SEC-05 Tests: Replay Protection Binding blockHash + jobId
    // =============================================================

    function test_SEC05_SameBlockHash_DifferentJobId_Succeeds() public {
        // Run 1: job_101
        QuantumFlexUSDCSettler.Settlement memory s1 = _settlement(testBlockHash, "job_101", 10 * 10 ** 6, 9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s1, ATTESTER1_PK);
        settler.executeMicroSettlement(s1, testPayload, r1, sg1);

        assertTrue(settler.isProofExecuted(testBlockHash, "job_101"));
        assertFalse(settler.isProofExecuted(testBlockHash, "job_102"));

        // Run 2: same blockHash / payload, different job_id: job_102
        QuantumFlexUSDCSettler.Settlement memory s2 = _settlement(testBlockHash, "job_102", 10 * 10 ** 6, 9258, 0);
        (bytes32 r2, bytes32 sg2) = _sign(s2, ATTESTER1_PK);
        settler.executeMicroSettlement(s2, testPayload, r2, sg2);

        assertTrue(settler.isProofExecuted(testBlockHash, "job_102"));
    }

    function test_SEC05_SameBlockHash_SameJobId_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s1 = _settlement(testBlockHash, "job_same", 10 * 10 ** 6, 9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s1, ATTESTER1_PK);
        settler.executeMicroSettlement(s1, testPayload, r1, sg1);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.ProofAlreadyExecuted.selector, testBlockHash)
        );
        settler.executeMicroSettlement(s1, testPayload, r1, sg1);
    }

    // =============================================================
    // SEC-07 Tests: Configurable Physical Correlation Threshold
    // =============================================================

    function test_SEC07_DefaultThreshold_Is8500() public view {
        assertEq(settler.minCorrelationBps(), 8500);
        assertEq(settler.MIN_CORRELATION_FLOOR_BPS(), 7000);
    }

    function test_SEC07_SetMinCorrelationBps_AboveFloor_Succeeds() public {
        vm.prank(owner);
        settler.setMinCorrelationBps(8000);
        assertEq(settler.minCorrelationBps(), 8000);

        // Settlement with 8200 bps (would fail at 8500 bps) now succeeds at 8000 bps
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_8200", 10 * 10 ** 6, 8200, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlement(s, testPayload, r, sg);

        assertTrue(settler.isProofExecuted(testBlockHash, "job_8200"));
    }

    function test_SEC07_SetMinCorrelationBps_BelowFloor_Reverts() public {
        vm.prank(owner);
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InvalidCorrelationThreshold.selector, 6999)
        );
        settler.setMinCorrelationBps(6999);
    }

    function test_SEC07_SetMinCorrelationBps_Above10000_Reverts() public {
        vm.prank(owner);
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InvalidCorrelationThreshold.selector, 10001)
        );
        settler.setMinCorrelationBps(10001);
    }

    function test_SEC07_SetMinCorrelationBps_NonOwner_Reverts() public {
        vm.prank(computeProvider);
        vm.expectRevert(
            abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, computeProvider)
        );
        settler.setMinCorrelationBps(8000);
    }

    // =============================================================
    // Gate G3: Independent Escrow Accounting & Solvency Tests
    // =============================================================

    function test_G3_CrossSponsor_PhysicalSolvencyGuaranteed() public {
        address depositorBob = address(0xEE5);
        vm.startPrank(depositorBob);
        usdc.mint(depositorBob, 1000 * 10 ** 6);
        usdc.approve(address(settler), 1000 * 10 ** 6);
        settler.depositEscrow(1000 * 10 ** 6);
        vm.stopPrank();

        // Alice: 1000 USDC, Bob: 1000 USDC. Total in contract: 2000 USDC
        assertEq(settler.escrowBalance(), 2000 * 10 ** 6);

        // A large settlement consumes 1500 USDC
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_big_settle", 1500 * 10 ** 6, 9258, 0);
        vm.prank(owner);
        settler.setMaxPayout(2000 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlement(s, testPayload, r, sg);

        // Remaining physical balance is 500 USDC (25% of 2000 USDC total deposits)
        assertEq(settler.escrowBalance(), 500 * 10 ** 6);

        // Under Pro-Rata Fairness: Alice's maximum allowable claim is strictly 50% of 500 = 250 USDC
        // Alice attempts to refund 1000 USDC: strictly blocked by pro-rata ceiling
        vm.prank(depositorAlice);
        vm.expectRevert(
            abi.encodeWithSelector(
                QuantumFlexUSDCSettler.RefundExceedsProRataShare.selector,
                1000 * 10 ** 6,
                250 * 10 ** 6
            )
        );
        settler.refundEscrow(1000 * 10 ** 6);

        // Alice cannot take 500 USDC either (that would take Bob's share!)
        vm.prank(depositorAlice);
        vm.expectRevert(
            abi.encodeWithSelector(
                QuantumFlexUSDCSettler.RefundExceedsProRataShare.selector,
                500 * 10 ** 6,
                250 * 10 ** 6
            )
        );
        settler.refundEscrow(500 * 10 ** 6);

        // Alice refunds her fair pro-rata share of 250 USDC
        vm.prank(depositorAlice);
        settler.refundEscrow(250 * 10 ** 6);
        assertEq(settler.escrowBalance(), 250 * 10 ** 6);

        // Bob now claims his fair pro-rata share of 250 USDC
        vm.prank(depositorBob);
        settler.refundEscrow(250 * 10 ** 6);
        assertEq(settler.escrowBalance(), 0);

        // Contract is completely solvent (0 balance, no underflow, both sponsors treated 100% equally)
        // Bob's deposit is fully depleted, so attempting to refund reverts with InsufficientDepositorBalance
        vm.prank(depositorBob);
        vm.expectRevert(
            abi.encodeWithSelector(
                QuantumFlexUSDCSettler.InsufficientDepositorBalance.selector,
                1 * 10 ** 6,
                0
            )
        );
        settler.refundEscrow(1 * 10 ** 6);
    }

    // =============================================================
    // Gate G5: Adversarial Signature & Threshold Mutation Tests
    // =============================================================

    function test_G5_Adversarial_MalleableHighS_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_high_s", 100 * 10 ** 6, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        bytes32 malleableHighS = bytes32(P256_N - uint256(sg));

        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, testPayload, r, malleableHighS);
    }

    function test_G5_Adversarial_ZeroSignaturesThreshold_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_zero_sig", 100 * 10 ** 6, 9258, 0);
        QuantumFlexUSDCSettler.AttestationSignature[] memory emptySigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](0);

        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InsufficientSignatures.selector, 0, 1)
        );
        settler.executeMicroSettlementThreshold(s, testPayload, emptySigs);
    }

    // =============================================================
    // Gate G6: Cross-Contract & Cross-Chain Replay Protection Tests
    // =============================================================

    function test_G6_Adversarial_CrossContractReplay_Reverts() public {
        vm.prank(owner);
        QuantumFlexUSDCSettler settler2 = new QuantumFlexUSDCSettler(address(usdc), owner);
        vm.startPrank(owner);
        settler2.setAttester(qx1, qy1);
        settler2.setMaxPayout(100 * 10 ** 6);
        settler2.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_cc", 100 * 10 ** 6, 9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler2.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_G6_Adversarial_CrossChainReplay_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(testBlockHash, "job_chain", 100 * 10 ** 6, 9258, 0);

        vm.chainId(5042002);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);

        vm.chainId(84532);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }
}
