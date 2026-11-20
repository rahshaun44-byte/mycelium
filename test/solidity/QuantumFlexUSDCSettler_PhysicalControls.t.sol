// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

/**
 * @title Physical QPU positive/negative controls against the settler contract
 * @notice Payloads are generated (not hand-typed) from recorded ibm_kingston raw data:
 *   POSITIVE dblq0mhkbkrc73co7dqg : qf-research/ibm-qaoa-ghz-kingston-20261104T211541Z/
 *       raw_acquisition.json sha256 dd3bf0d8da62d15ef2654747516e06a099b46d10febab0078be2192e88221efe
 *       GHZ fidelity 0.943848 -> 9438 bps (floor); witness 95% UCB -0.435715 -> -4357 bps (ceil); certified=True
 *   NEGATIVE db8nsvob3g5c73egl760 : qf-research/ibm-qaoa-ghz-kingston-20261016T013409Z/
 *       raw_acquisition.json sha256 be8024f4ae88f692f6de413389a0b5d53d67782d890500929e2c5cc8ba12b1d8
 *       GHZ fidelity 0.507812 -> 5078 bps (floor); witness 95% UCB 0.03217 -> 322 bps (ceil); certified=False
 * Counts are the pub_1_ghz_zzz measurement counts. Rounding is conservative (correlation down, UCB up).
 * Trust boundary (SEC-06): the contract checks sha256(payload) == blockHash and the attester signature;
 * it does NOT re-derive correlation/witness from the counts. Those values are attester-supplied.
 */
contract QuantumFlexUSDCSettler_PhysicalControlsTest is Test {
    QuantumFlexUSDCSettler internal settler;
    MockUSDC internal usdc;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER_PK = 0xA11CE;
    address internal owner = address(0xAA1);
    address internal computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    uint256 internal constant AMOUNT = 20 * 10 ** 6;

    // Positive control: dblq0mhkbkrc73co7dqg (1024 shots, certified)
    bytes internal positivePayload =
        bytes('{"backend":"ibm_kingston","correlation":0.9438,"counts":{"000":517,"001":6,"010":2,"011":4,"100":5,"101":12,"110":6,"111":472},"job_id":"dblq0mhkbkrc73co7dqg","raw_acquisition_sha256":"dd3bf0d8da62d15ef2654747516e06a099b46d10febab0078be2192e88221efe","shots":1024}');
    bytes32 internal constant POSITIVE_BLOCK_HASH = 0x203d9661da64c0e5a9fb76ce5a72cc4af413409dda73cb99ea3f4a7c893f9767;
    uint256 internal constant POSITIVE_CORR_BPS = 9438;
    int256 internal constant POSITIVE_UCB_BPS = -4357;

    // Negative control: db8nsvob3g5c73egl760 (256 shots, NOT certified)
    bytes internal negativePayload =
        bytes('{"backend":"ibm_kingston","correlation":0.5078,"counts":{"000":80,"001":37,"010":8,"011":11,"101":1,"110":14,"111":105},"job_id":"db8nsvob3g5c73egl760","raw_acquisition_sha256":"be8024f4ae88f692f6de413389a0b5d53d67782d890500929e2c5cc8ba12b1d8","shots":256}');
    bytes32 internal constant NEGATIVE_BLOCK_HASH = 0xdcbbd41369a5086a3e75c53270d11c1ac31512f8e9d5e3e259a81409e66e710c;
    uint256 internal constant NEGATIVE_CORR_BPS = 5078;
    int256 internal constant NEGATIVE_UCB_BPS = 322;

    function setUp() public {
        vm.warp(1_800_000_000);
        vm.startPrank(owner);
        usdc = new MockUSDC();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);
        (uint256 x, uint256 y) = vm.publicKeyP256(ATTESTER_PK);
        settler.setAttester(bytes32(x), bytes32(y));
        settler.setMaxPayout(100 * 10 ** 6);
        settler.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        vm.stopPrank();

        address funder = address(0xF00D);
        usdc.mint(funder, 1000 * 10 ** 6);
        vm.startPrank(funder);
        usdc.approve(address(settler), 1000 * 10 ** 6);
        settler.depositEscrow(1000 * 10 ** 6);
        vm.stopPrank();
    }

    function _settlement(bytes32 blockHash, string memory jobId, uint256 corr, int256 ucb)
        internal view returns (QuantumFlexUSDCSettler.Settlement memory)
    {
        return QuantumFlexUSDCSettler.Settlement({
            blockHash: blockHash, jobId: jobId, recipient: computeProvider, amountUSDC: AMOUNT,
            correlationBps: corr, witnessUcbBps: ucb, deadline: block.timestamp + 1 hours
        });
    }

    function _sign(QuantumFlexUSDCSettler.Settlement memory s) internal view returns (bytes32 r, bytes32 sg) {
        bytes32 digest = sha256(abi.encodePacked(settler.settlementDigest(s)));
        (r, sg) = vm.signP256(ATTESTER_PK, digest);
        if (uint256(sg) > P256_N / 2) sg = bytes32(P256_N - uint256(sg));
    }

    function test_Controls_PayloadsMatchPinnedRawDerivedHashes() public view {
        assertEq(sha256(positivePayload), POSITIVE_BLOCK_HASH);
        assertEq(sha256(negativePayload), NEGATIVE_BLOCK_HASH);
    }

    /// Certified run (UCB < 0, correlation >= 8500 default) settles with a valid attester signature.
    function test_PositiveControl_dblq0_CertifiedRun_Settles() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(POSITIVE_BLOCK_HASH, "dblq0mhkbkrc73co7dqg", POSITIVE_CORR_BPS, POSITIVE_UCB_BPS);
        (bytes32 r, bytes32 sg) = _sign(s);
        settler.executeMicroSettlement(s, positivePayload, r, sg);
        assertTrue(settler.isProofExecuted(POSITIVE_BLOCK_HASH, "dblq0mhkbkrc73co7dqg"));
        assertEq(usdc.balanceOf(computeProvider), AMOUNT);
    }

    /// Uncertified run (UCB >= 0, correlation below threshold) reverts even with a VALID attester signature.
    function test_NegativeControl_db8nsvob_UncertifiedRun_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(NEGATIVE_BLOCK_HASH, "db8nsvob3g5c73egl760", NEGATIVE_CORR_BPS, NEGATIVE_UCB_BPS);
        (bytes32 r, bytes32 sg) = _sign(s);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.FidelityBelowThreshold.selector, NEGATIVE_CORR_BPS, NEGATIVE_UCB_BPS));
        settler.executeMicroSettlement(s, negativePayload, r, sg);
        assertFalse(settler.isProofExecuted(NEGATIVE_BLOCK_HASH, "db8nsvob3g5c73egl760"));
        assertEq(usdc.balanceOf(computeProvider), 0);
    }

    /// Still reverts with the threshold lowered to the contract's absolute floor (7000 bps).
    function test_NegativeControl_db8nsvob_RevertsEvenAtCorrelationFloor() public {
        uint256 floorBps = settler.MIN_CORRELATION_FLOOR_BPS();
        vm.prank(owner);
        settler.setMinCorrelationBps(floorBps);
        assertEq(settler.minCorrelationBps(), 7000);
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(NEGATIVE_BLOCK_HASH, "db8nsvob3g5c73egl760", NEGATIVE_CORR_BPS, NEGATIVE_UCB_BPS);
        (bytes32 r, bytes32 sg) = _sign(s);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.FidelityBelowThreshold.selector, NEGATIVE_CORR_BPS, NEGATIVE_UCB_BPS));
        settler.executeMicroSettlement(s, negativePayload, r, sg);
    }

    /// Swapping the negative run's raw-derived payload into the positive run's signed settlement is rejected.
    function test_PositiveControl_dblq0_WrongPayload_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(POSITIVE_BLOCK_HASH, "dblq0mhkbkrc73co7dqg", POSITIVE_CORR_BPS, POSITIVE_UCB_BPS);
        (bytes32 r, bytes32 sg) = _sign(s);
        vm.expectRevert(abi.encodeWithSelector(
            QuantumFlexUSDCSettler.DigestMismatch.selector, NEGATIVE_BLOCK_HASH, POSITIVE_BLOCK_HASH));
        settler.executeMicroSettlement(s, negativePayload, r, sg);
    }
}
