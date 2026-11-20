// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

/**
 * @title On-chain GHZ metric recomputation (recompute-from-counts settlement path)
 * @notice Counts are generated from recorded ibm_kingston raw data (checksums verified off-chain):
 *   POSITIVE dblq0mhkbkrc73co7dqg raw sha256 dd3bf0d8da62d15ef2654747516e06a099b46d10febab0078be2192e88221efe
 *   NEGATIVE db8nsvob3g5c73egl760 raw sha256 be8024f4ae88f692f6de413389a0b5d53d67782d890500929e2c5cc8ba12b1d8
 * Expected metrics come from the off-chain analysis (tools/verify_hardware_run_db8nsvob.py formula):
 *   F = (1 + <U> + <XXX> - <XYY> - <YXY> - <YYX>) / 8, population variance, UCB = 1/2 - F + 1.95996 sigma;
 *   correlation bps = floor(F), UCB bps = ceil(UCB). POSITIVE -> 9438 / -4357, NEGATIVE -> 5078 / +322.
 */
contract QuantumFlexUSDCSettler_RecomputeTest is Test {
    QuantumFlexUSDCSettler internal settler;
    MockUSDC internal usdc;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER1_PK = 0xA11CE;
    uint256 internal constant ATTESTER2_PK = 0xB0B;
    address internal owner = address(0xAA1);
    address internal computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    uint256 internal constant AMOUNT = 20 * 10 ** 6;

    string internal constant POS_JOB = "dblq0mhkbkrc73co7dqg";
    bytes32 internal constant POS_RAW_SHA = 0xdd3bf0d8da62d15ef2654747516e06a099b46d10febab0078be2192e88221efe;
    string internal constant NEG_JOB = "db8nsvob3g5c73egl760";
    bytes32 internal constant NEG_RAW_SHA = 0xbe8024f4ae88f692f6de413389a0b5d53d67782d890500929e2c5cc8ba12b1d8;

    bytes32 internal qx1;
    bytes32 internal qy1;
    bytes32 internal qx2;
    bytes32 internal qy2;

    function setUp() public {
        vm.warp(1_800_000_000);
        vm.startPrank(owner);
        usdc = new MockUSDC();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);
        (uint256 x1, uint256 y1) = vm.publicKeyP256(ATTESTER1_PK);
        (qx1, qy1) = (bytes32(x1), bytes32(y1));
        (uint256 x2, uint256 y2) = vm.publicKeyP256(ATTESTER2_PK);
        (qx2, qy2) = (bytes32(x2), bytes32(y2));
        settler.setAttester(qx1, qy1);
        settler.setMaxPayout(100 * 10 ** 6);
        vm.stopPrank();
        address funder = address(0xF00D);
        usdc.mint(funder, 1000 * 10 ** 6);
        vm.startPrank(funder);
        usdc.approve(address(settler), 1000 * 10 ** 6);
        settler.depositEscrow(1000 * 10 ** 6);
        vm.stopPrank();
    }

    function _countsPOS() internal pure returns (QuantumFlexUSDCSettler.GhzCounts memory c) {
        // dblq0mhkbkrc73co7dqg : qf-research/ibm-qaoa-ghz-kingston-20261104T211541Z/raw_acquisition.json (pub_1..pub_5, index = int(bitstring, 2))
        c.zzz = [uint32(517), 6, 2, 4, 5, 12, 6, 472];
        c.xxx = [uint32(273), 10, 8, 223, 9, 247, 246, 8];
        c.xyy = [uint32(17), 238, 244, 8, 253, 16, 7, 241];
        c.yxy = [uint32(13), 248, 235, 8, 236, 10, 8, 266];
        c.yyx = [uint32(17), 250, 233, 6, 250, 7, 8, 253];
    }
    function _countsNEG() internal pure returns (QuantumFlexUSDCSettler.GhzCounts memory c) {
        // db8nsvob3g5c73egl760 : qf-research/ibm-qaoa-ghz-kingston-20261016T013409Z/raw_acquisition.json (pub_1..pub_5, index = int(bitstring, 2))
        c.zzz = [uint32(80), 37, 8, 11, 0, 1, 14, 105];
        c.xxx = [uint32(31), 24, 7, 55, 5, 54, 42, 38];
        c.xyy = [uint32(6), 44, 41, 35, 32, 25, 14, 59];
        c.yxy = [uint32(16), 41, 42, 40, 17, 26, 21, 53];
        c.yyx = [uint32(13), 43, 32, 44, 31, 28, 20, 45];
    }

    function _payload(string memory jobId, bytes32 rawSha, QuantumFlexUSDCSettler.GhzCounts memory c)
        internal pure returns (bytes memory)
    {
        return abi.encode(jobId, rawSha, c);
    }

    function _settlement(bytes memory payload, string memory jobId, uint256 corr, int256 ucb)
        internal view returns (QuantumFlexUSDCSettler.Settlement memory)
    {
        return QuantumFlexUSDCSettler.Settlement({
            blockHash: sha256(payload), jobId: jobId, recipient: computeProvider, amountUSDC: AMOUNT,
            correlationBps: corr, witnessUcbBps: ucb, deadline: block.timestamp + 1 hours
        });
    }

    function _sign(QuantumFlexUSDCSettler.Settlement memory s, uint256 pk) internal view returns (bytes32 r, bytes32 sg) {
        bytes32 digest = sha256(abi.encodePacked(settler.settlementDigest(s)));
        (r, sg) = vm.signP256(pk, digest);
        if (uint256(sg) > P256_N / 2) sg = bytes32(P256_N - uint256(sg));
    }

    // ---------------------------------------------------------------- metric recomputation

    function test_Recompute_PositiveRun_MatchesOffChainAnalysis() public view {
        (uint256 corr, int256 ucb) = settler.computeGhzMetrics(_countsPOS());
        assertEq(corr, 9438);
        assertEq(ucb, -4357);
    }

    function test_Recompute_NegativeRun_MatchesOffChainAnalysis() public view {
        (uint256 corr, int256 ucb) = settler.computeGhzMetrics(_countsNEG());
        assertEq(corr, 5078);
        assertEq(ucb, 322);
    }

    function test_Recompute_ZeroShotCircuit_Reverts() public {
        QuantumFlexUSDCSettler.GhzCounts memory c = _countsPOS();
        delete c.yyx;
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidGhzCounts.selector);
        settler.computeGhzMetrics(c);
    }

    // ---------------------------------------------------------------- recompute settlement path

    function test_RecomputePath_PositiveRun_Settles() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
        assertTrue(settler.isProofExecuted(s.blockHash, POS_JOB));
        assertEq(usdc.balanceOf(computeProvider), AMOUNT);
    }

    function test_RecomputePath_NegativeRun_HonestMetrics_Reverts() public {
        bytes memory p = _payload(NEG_JOB, NEG_RAW_SHA, _countsNEG());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, NEG_JOB, 5078, 322);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.FidelityBelowThreshold.selector, uint256(5078), int256(322)));
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
    }

    /// The key property: a dishonest attester signing passing metrics over failing counts is rejected.
    function test_RecomputePath_DishonestAttester_InflatedMetrics_Reverts() public {
        bytes memory p = _payload(NEG_JOB, NEG_RAW_SHA, _countsNEG());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, NEG_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.MetricsMismatch.selector, uint256(9438), int256(-4357), uint256(5078), int256(322)));
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
        assertEq(usdc.balanceOf(computeProvider), 0);
    }

    function test_RecomputePath_OffByOneBps_Reverts() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9439, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.MetricsMismatch.selector, uint256(9439), int256(-4357), uint256(9438), int256(-4357)));
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
    }

    function test_RecomputePath_PayloadJobIdMismatch_Reverts() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, "some_other_job", 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.PayloadJobIdMismatch.selector);
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
    }

    function test_RecomputePath_TamperedCounts_Reverts() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        QuantumFlexUSDCSettler.GhzCounts memory c = _countsPOS();
        c.zzz[0] += 1; c.zzz[1] -= 1; // same shot total, different evidence
        bytes memory tampered = _payload(POS_JOB, POS_RAW_SHA, c);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.DigestMismatch.selector, sha256(tampered), s.blockHash));
        settler.executeMicroSettlementRecomputed(s, tampered, r, sg);
    }

    function test_RecomputeThresholdPath_TwoOfTwo_Settles() public {
        vm.startPrank(owner);
        settler.addAttester(qx2, qy2);
        settler.setAttestationThreshold(2);
        vm.stopPrank();
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r1, bytes32 sg1) = _sign(s, ATTESTER1_PK);
        (bytes32 r2, bytes32 sg2) = _sign(s, ATTESTER2_PK);
        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs = new QuantumFlexUSDCSettler.AttestationSignature[](2);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r1, sigS: sg1, qx: qx1, qy: qy1});
        sigs[1] = QuantumFlexUSDCSettler.AttestationSignature({r: r2, sigS: sg2, qx: qx2, qy: qy2});
        settler.executeMicroSettlementRecomputedThreshold(s, p, sigs);
        assertEq(usdc.balanceOf(computeProvider), AMOUNT);
    }

    // ---------------------------------------------------------------- legacy path switch

    function test_Legacy_DisabledByDefault() public {
        assertFalse(settler.legacySettlementAllowed());
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.LegacySettlementDisabled.selector);
        settler.executeMicroSettlement(s, p, r, sg);
        QuantumFlexUSDCSettler.AttestationSignature[] memory sigs = new QuantumFlexUSDCSettler.AttestationSignature[](1);
        sigs[0] = QuantumFlexUSDCSettler.AttestationSignature({r: r, sigS: sg, qx: qx1, qy: qy1});
        vm.expectRevert(QuantumFlexUSDCSettler.LegacySettlementDisabled.selector);
        settler.executeMicroSettlementThreshold(s, p, sigs);
    }

    /// With strict mode on, a dishonest attester cannot route around the recompute via the legacy path.
    function test_Legacy_DisabledBlocksDishonestBypass() public {
        bytes memory p = _payload(NEG_JOB, NEG_RAW_SHA, _countsNEG());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, NEG_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.LegacySettlementDisabled.selector);
        settler.executeMicroSettlement(s, p, r, sg);
    }

    function test_Legacy_OwnerCanToggle_NonOwnerCannot() public {
        vm.prank(computeProvider);
        vm.expectRevert();
        settler.setLegacySettlementAllowed(true);
        vm.prank(owner);
        settler.setLegacySettlementAllowed(true);
        assertTrue(settler.legacySettlementAllowed());
        vm.prank(owner);
        settler.setLegacySettlementAllowed(false);
        assertFalse(settler.legacySettlementAllowed());
    }

    // ---------------------------------------------------------------- input validation & lock

    function test_Recompute_UnequalShotTotals_Reverts() public {
        QuantumFlexUSDCSettler.GhzCounts memory c = _countsPOS();
        c.xyy[0] += 1; // one circuit now has 1025 shots vs 1024
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidGhzCounts.selector);
        settler.computeGhzMetrics(c);
    }

    function test_Recompute_ZeroShotZzz_Reverts() public {
        QuantumFlexUSDCSettler.GhzCounts memory c = _countsPOS();
        delete c.zzz;
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidGhzCounts.selector);
        settler.computeGhzMetrics(c);
    }

    /// uint32 inputs bound every intermediate far below int256 limits; the maximum still computes.
    function test_Recompute_MaxCounts_NoOverflow() public view {
        QuantumFlexUSDCSettler.GhzCounts memory c;
        for (uint256 i = 0; i < 8; i++) {
            c.zzz[i] = type(uint32).max; c.xxx[i] = type(uint32).max; c.xyy[i] = type(uint32).max;
            c.yxy[i] = type(uint32).max; c.yyx[i] = type(uint32).max;
        }
        (uint256 corr, int256 ucb) = settler.computeGhzMetrics(c);
        // Uniform counts: target fraction 2/8 -> <U> = 4*(1/4) - 1 = 0; every parity 0 -> F = 1/8 = 1250 bps
        assertEq(corr, 1250);
        assertGt(ucb, 0);
    }

    /// Equal totals by construction (permutations of one random array); any such input must compute
    /// without overflow and give a correlation within [0, 10000] bps.
    function test_Fuzz_Recompute_NeverOverflowsAndBounded(uint32[8] memory a) public view {
        uint256 t;
        for (uint256 i = 0; i < 8; i++) t += a[i];
        vm.assume(t > 0);
        QuantumFlexUSDCSettler.GhzCounts memory c;
        for (uint256 i = 0; i < 8; i++) {
            c.zzz[i] = a[i];
            c.xxx[i] = a[7 - i];
            c.xyy[i] = a[(i + 1) % 8];
            c.yxy[i] = a[(i + 3) % 8];
            c.yyx[i] = a[(i + 5) % 8];
        }
        (uint256 corr, ) = settler.computeGhzMetrics(c);
        assertLe(corr, 10000);
    }

    function test_LockStrictMode_IsPermanent() public {
        vm.startPrank(owner);
        settler.setLegacySettlementAllowed(true);
        settler.lockStrictMode();
        assertTrue(settler.strictModeLocked());
        assertFalse(settler.legacySettlementAllowed());
        vm.expectRevert(QuantumFlexUSDCSettler.StrictModeLocked.selector);
        settler.setLegacySettlementAllowed(true);
        settler.setLegacySettlementAllowed(false); // disabling stays allowed
        vm.stopPrank();
        vm.prank(computeProvider);
        vm.expectRevert();
        settler.lockStrictMode();
    }

    function test_LockStrictMode_RecomputePathStillSettles() public {
        vm.prank(owner);
        settler.lockStrictMode();
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        settler.executeMicroSettlementRecomputed(s, p, r, sg);
        assertEq(usdc.balanceOf(computeProvider), AMOUNT);
    }

    // ---------------------------------------------------------------- review checks (lock vs ownership, binding)

    /// The lock is contract state, not an owner privilege: a new owner cannot re-enable legacy settlement.
    function test_LockStrictMode_SurvivesOwnershipTransfer() public {
        address newOwner = address(0xBEEF);
        vm.startPrank(owner);
        settler.lockStrictMode();
        settler.transferOwnership(newOwner);
        vm.stopPrank();
        vm.prank(newOwner);
        settler.acceptOwnership();
        assertEq(settler.owner(), newOwner);
        vm.prank(newOwner);
        vm.expectRevert(QuantumFlexUSDCSettler.StrictModeLocked.selector);
        settler.setLegacySettlementAllowed(true);
        assertTrue(settler.strictModeLocked());
    }

    /// Changing ANY single circuit's counts (shot total preserved) breaks the payload binding.
    function test_Binding_EachCircuitTamper_DigestMismatch() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        for (uint256 k = 0; k < 5; k++) {
            QuantumFlexUSDCSettler.GhzCounts memory c = _countsPOS();
            uint32[8] memory arr = k == 0 ? c.zzz : k == 1 ? c.xxx : k == 2 ? c.xyy : k == 3 ? c.yxy : c.yyx;
            uint256 hi = arr[0] > 0 ? 0 : 7;
            arr[hi] -= 1;
            arr[hi == 0 ? 1 : 6] += 1;
            if (k == 0) c.zzz = arr; else if (k == 1) c.xxx = arr; else if (k == 2) c.xyy = arr; else if (k == 3) c.yxy = arr; else c.yyx = arr;
            bytes memory t = _payload(POS_JOB, POS_RAW_SHA, c);
            vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.DigestMismatch.selector, sha256(t), s.blockHash));
            settler.executeMicroSettlementRecomputed(s, t, r, sg);
        }
    }

    /// The raw-acquisition SHA-256 is inside the signed digest: swapping it breaks the binding.
    function test_Binding_RawAcquisitionHashTamper_DigestMismatch() public {
        bytes memory p = _payload(POS_JOB, POS_RAW_SHA, _countsPOS());
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(p, POS_JOB, 9438, -4357);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER1_PK);
        bytes memory t = _payload(POS_JOB, NEG_RAW_SHA, _countsPOS());
        vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.DigestMismatch.selector, sha256(t), s.blockHash));
        settler.executeMicroSettlementRecomputed(s, t, r, sg);
    }
}
