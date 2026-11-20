// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

/**
 * @title QuantumFlexUSDCSettler hardening regression suite
 * @notice Baseline: commit 99b97bb4 (66/66 Settler tests passing). Regression guards for QF-SETTLER-HARDENING-01.
 *
 *  Section A (HR-A, policy characterization) - PASS against current contract.
 *      Pins the documented settlement rule (contract line 22):
 *      settle iff correlationBps >= minCorrelationBps OR witnessUcbBps < 0.
 *      Any change to this rule must update these tests deliberately.
 *
 *  Section B (HR-B, refundEscrow conservation) - FAILED on 99b97bb4; passes after QF-SETTLER-HARDENING-01.
 *      nominalDeduction rounds down, so a refund can dilute remaining depositors.
 *
 *  Section C (HR-C, removeAttester threshold) - FAILED on 99b97bb4; passes after QF-SETTLER-HARDENING-01.
 *      removeAttester silently lowers attestationThreshold (2-of-2 -> 1-of-1).
 *
 *  Section D (HR-D, revokeAttester enumeration) - FAILED on 99b97bb4; passes after QF-SETTLER-HARDENING-01.
 *      revokeAttester left stale entries in registeredAttesterKeys (miscount, duplicates on re-add).
 */
contract QuantumFlexUSDCSettler_HardeningRegressionTest is Test {
    QuantumFlexUSDCSettler public settler;
    MockUSDC public usdc;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER1_PK = 0xA11CE;
    uint256 internal constant ATTESTER2_PK = 0xB0B;

    address public owner = address(0xAA1);
    address public computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    address public treasuryAddr = address(0xCC3);
    address public alice = address(0xDD4);
    address public bob = address(0xEE5);

    bytes32 internal qx1;
    bytes32 internal qy1;
    bytes32 internal qx2;
    bytes32 internal qy2;

    bytes internal testPayload = bytes('{"backend":"ibm_fez","correlation":0.9258,"job_id":"job_alpha","shots":256}');
    bytes32 internal testBlockHash;

    uint256 internal constant DEPOSIT = 1000 * 10 ** 6;
    uint256 internal constant SETTLE_AMOUNT = 100 * 10 ** 6;

    function setUp() public {
        vm.warp(1_800_000_000);
        testBlockHash = sha256(testPayload);

        vm.startPrank(owner);
        usdc = new MockUSDC();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);

        (uint256 x1, uint256 y1) = vm.publicKeyP256(ATTESTER1_PK);
        (qx1, qy1) = (bytes32(x1), bytes32(y1));
        (uint256 x2, uint256 y2) = vm.publicKeyP256(ATTESTER2_PK);
        (qx2, qy2) = (bytes32(x2), bytes32(y2));

        settler.setAttester(qx1, qy1);
        settler.setMaxPayout(SETTLE_AMOUNT);
        settler.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        settler.setProtocolFee(200, treasuryAddr);
        vm.stopPrank();

        _deposit(alice, DEPOSIT);
        _deposit(bob, DEPOSIT);
    }

    // ------------------------------------------------------------- Helpers

    function _deposit(address who, uint256 amount) internal {
        usdc.mint(who, amount);
        vm.startPrank(who);
        usdc.approve(address(settler), amount);
        settler.depositEscrow(amount);
        vm.stopPrank();
    }

    function _settlement(uint256 corr, int256 witness)
        internal
        view
        returns (QuantumFlexUSDCSettler.Settlement memory)
    {
        return QuantumFlexUSDCSettler.Settlement({
            blockHash: testBlockHash,
            jobId: "job_alpha",
            recipient: computeProvider,
            amountUSDC: SETTLE_AMOUNT,
            correlationBps: corr,
            witnessUcbBps: witness,
            deadline: block.timestamp + 1 hours
        });
    }

    function _sign(QuantumFlexUSDCSettler.Settlement memory s, uint256 pk)
        internal
        view
        returns (bytes32 r, bytes32 sigS)
    {
        bytes32 digest = sha256(abi.encodePacked(settler.settlementDigest(s)));
        (r, sigS) = vm.signP256(pk, digest);
        if (uint256(sigS) > P256_N / 2) sigS = bytes32(P256_N - uint256(sigS));
    }

    function _settleSingle(uint256 corr, int256 witness) internal {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(corr, witness);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    /// @dev Spends 100 USDC of escrow so availableEscrow (1900) < totalRecordedDeposits (2000).
    function _spendEscrow() internal {
        _settleSingle(9258, 0);
        assertEq(settler.escrowBalance(), 2 * DEPOSIT - SETTLE_AMOUNT);
        assertEq(settler.totalRecordedDeposits(), 2 * DEPOSIT);
    }

    /// @dev Mirrors the contract's maxRefund formula from public state.
    function _maxRefund(address who) internal view returns (uint256) {
        return (settler.depositsOf(who) * settler.escrowBalance()) / settler.totalRecordedDeposits();
    }

    // =============================================================
    // HR-A: Settlement policy characterization (expected PASS)
    // =============================================================

    function test_HRA_CorrelationAtThreshold_NonNegativeWitness_Settles() public {
        _settleSingle(8500, 0);
        assertTrue(settler.isProofExecuted(testBlockHash, "job_alpha"));
    }

    function test_HRA_CorrelationBelowThreshold_ZeroWitness_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(8499, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.FidelityBelowThreshold.selector, uint256(8499), int256(0))
        );
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    function test_HRA_CorrelationBelowThreshold_NegativeWitness_Settles() public {
        _settleSingle(8499, -1);
        assertTrue(settler.isProofExecuted(testBlockHash, "job_alpha"));
    }

    /// @notice POLICY_OPEN: the witness path has no correlation floor at all.
    ///         correlationBps = 0 settles if witnessUcbBps < 0. Pinned so a policy change is explicit.
    function test_HRA_ZeroCorrelation_NegativeWitness_Settles_PolicyOpen() public {
        _settleSingle(0, -1);
        assertTrue(settler.isProofExecuted(testBlockHash, "job_alpha"));
    }

    // =============================================================
    // HR-B: refundEscrow conservation (failed on 99b97bb4, fixed in QF-SETTLER-HARDENING-01)
    // =============================================================

    /// @notice A refund must never lower the escrow-per-nominal-deposit ratio for the
    ///         remaining depositors: A_after / T_after >= A_before / T_before.
    function test_HRB_Refund_DoesNotDiluteRemainingDepositors() public {
        _spendEscrow();
        uint256 a0 = settler.escrowBalance();
        uint256 t0 = settler.totalRecordedDeposits();

        vm.prank(alice);
        settler.refundEscrow(1); // nominalDeduction = floor(1 * 2000 / 1900) = 1, fair = 1.0526

        uint256 a1 = settler.escrowBalance();
        uint256 t1 = settler.totalRecordedDeposits();
        assertGe(a1 * t0, a0 * t1, "refund diluted remaining depositors (nominalDeduction rounded down)");
    }

    /// @notice After another depositor's dust refunds, Bob must still be able to withdraw
    ///         his pre-existing fair share of 950 USDC.
    function test_HRB_DustRefunds_DoNotReduceOtherDepositorsShare() public {
        _spendEscrow();
        uint256 bobFairShare = _maxRefund(bob);
        assertEq(bobFairShare, 950 * 10 ** 6);

        vm.startPrank(alice);
        for (uint256 i = 0; i < 50; i++) {
            settler.refundEscrow(1);
        }
        vm.stopPrank();

        assertGe(_maxRefund(bob), bobFairShare, "Bob's pro-rata entitlement shrank");

        vm.prank(bob);
        settler.refundEscrow(bobFairShare);
        assertEq(usdc.balanceOf(bob), bobFairShare);
    }

    /// @notice Fuzz: for any spend and any permitted refund, the pool ratio never falls and the
    ///         deduction never exceeds the depositor's nominal balance.
    function testFuzz_HRB_Refund_ConservesPoolRatio(uint256 aliceExtra, uint256 spend, uint256 refund) public {
        aliceExtra = bound(aliceExtra, 0, 5_000 * 10 ** 6);
        if (aliceExtra > 0) _deposit(alice, aliceExtra);
        spend = bound(spend, 100, SETTLE_AMOUNT);
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(9258, 0);
        s.amountUSDC = spend;
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlement(s, testPayload, r, sg);

        uint256 maxR = _maxRefund(alice);
        refund = bound(refund, 1, maxR);
        uint256 a0 = settler.escrowBalance();
        uint256 t0 = settler.totalRecordedDeposits();
        uint256 d0 = settler.depositsOf(alice);

        vm.prank(alice);
        settler.refundEscrow(refund);

        uint256 a1 = settler.escrowBalance();
        uint256 t1 = settler.totalRecordedDeposits();
        assertGe(a1 * t0, a0 * t1, "pool ratio decreased");
        assertLe(d0 - settler.depositsOf(alice), d0, "deduction exceeded deposit");
        assertEq(t0 - t1, d0 - settler.depositsOf(alice), "nominal totals out of sync");
    }

    // =============================================================
    // HR-C: removeAttester threshold (failed on 99b97bb4, fixed in QF-SETTLER-HARDENING-01)
    // =============================================================

    /// @notice With a 2-of-2 policy, removing one attester must not leave the contract
    ///         accepting a single signature. Acceptable fixes: removal reverts, or the
    ///         threshold is preserved (fail-closed). Either way, 1-sig settlement must revert.
    function test_HRC_RemoveAttester_DoesNotDowngradeToSingleSignature() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        try settler.removeAttester(qx2, qy2) {
            assertEq(settler.attestationThreshold(), 2, "threshold silently lowered on removeAttester");
        } catch {}
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(9258, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert();
        settler.executeMicroSettlement(s, testPayload, r, sg);
    }

    /// @notice Same property via the threshold entrypoint with one signature.
    function test_HRC_RemoveAttester_ThresholdPath_SingleSignatureRejected() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        try settler.removeAttester(qx2, qy2) {} catch {}
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(9258, 0);
        (bytes32 r1, bytes32 sg1) = _sign(s, ATTESTER1_PK);
        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](1);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1});

        vm.expectRevert();
        settler.executeMicroSettlementThreshold(s, testPayload, sigs);
    }

    /// @notice The refusal must be explicit, and lowering the threshold first must unblock removal.
    function test_HRC_RemoveAttester_AfterExplicitThresholdLower_Succeeds() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.RemovalBreaksThreshold.selector, uint256(2), uint256(1))
        );
        settler.removeAttester(qx2, qy2);

        settler.setAttestationThreshold(1);
        settler.removeAttester(qx2, qy2);
        vm.stopPrank();
        assertEq(settler.registeredAttestersCount(), 1);
        assertEq(settler.attestationThreshold(), 1);
    }

    // =============================================================
    // HR-D: revokeAttester stale enumeration (failed on 99b97bb4, fixed in QF-SETTLER-HARDENING-01)
    // =============================================================

    function _keyId(bytes32 qx, bytes32 qy) internal pure returns (bytes32) {
        return keccak256(abi.encodePacked(qx, qy));
    }

    /// @notice A revoked key must leave registeredAttesterKeys, and the count must drop.
    function test_HRD_Revoke_RemovesKeyFromEnumeration() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        assertEq(settler.registeredAttestersCount(), 2);
        settler.revokeAttester(); // revokes primary (key 1)
        vm.stopPrank();

        assertFalse(settler.isRegisteredAttester(_keyId(qx1, qy1)));
        assertEq(settler.registeredAttestersCount(), 1, "revoked key still enumerated");
        assertEq(settler.registeredAttesterKeys(0), _keyId(qx2, qy2));
    }

    /// @notice Re-registering a revoked key must not create a duplicate entry.
    function test_HRD_Revoke_ThenReRegister_NoDuplicate() public {
        vm.startPrank(owner);
        settler.revokeAttester();
        settler.addAttester(qx1, qy1);
        vm.stopPrank();
        assertEq(settler.registeredAttestersCount(), 1, "duplicate keyId after re-registration");

        vm.startPrank(owner);
        settler.revokeAttester(); // primary already cleared: must be a no-op, not a revert
        settler.setAttester(qx1, qy1);
        vm.stopPrank();
        assertEq(settler.registeredAttestersCount(), 1);
        assertTrue(settler.isRegisteredAttester(_keyId(qx1, qy1)));
    }

    /// @notice Removing a middle key keeps enumeration and the registry consistent (index bookkeeping).
    function test_HRD_RemoveMiddleKey_EnumerationConsistent() public {
        (uint256 x3, uint256 y3) = vm.publicKeyP256(0xC0FFEE);
        (bytes32 qx3, bytes32 qy3) = (bytes32(x3), bytes32(y3));
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.addAttester(qx3, qy3);
        settler.removeAttester(qx2, qy2); // middle
        settler.removeAttester(qx3, qy3); // was moved into slot 1 by swap-and-pop
        settler.addAttester(qx2, qy2);
        vm.stopPrank();

        assertEq(settler.registeredAttestersCount(), 2);
        assertEq(settler.registeredAttesterKeys(0), _keyId(qx1, qy1));
        assertEq(settler.registeredAttesterKeys(1), _keyId(qx2, qy2));
        assertFalse(settler.isRegisteredAttester(_keyId(qx3, qy3)));
    }

    /// @notice setAttestationThreshold must be bounded by active keys only.
    function test_HRD_ThresholdLimit_UsesActiveKeysOnly() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.revokeAttester();
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.InvalidAttestationThreshold.selector, uint256(2), uint256(1))
        );
        settler.setAttestationThreshold(2);
        vm.stopPrank();
    }

    /// @notice Emergency revoke must always succeed and must never lower the threshold:
    ///         2-of-2 minus one revoked key stays 2 (fail-closed) until the owner lowers it.
    function test_HRD_Revoke_NeverLowersThreshold_FailsClosed() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        settler.revokeAttester();
        vm.stopPrank();
        assertEq(settler.attestationThreshold(), 2);

        QuantumFlexUSDCSettler.Settlement memory s = _settlement(9258, 0);
        (bytes32 r2, bytes32 sg2) = _sign(s, ATTESTER2_PK);
        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs =
            new QuantumFlexUSDCSettler.AttestationSignature[](1);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r2, sigS: sg2, qx: qx2, qy: qy2});
        vm.expectRevert();
        settler.executeMicroSettlementThreshold(s, testPayload, sigs);
    }
}
