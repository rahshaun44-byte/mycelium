// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";
import {QuantumFlexUSDCSettler} from "../../contracts/QuantumFlexUSDCSettler.sol";
import {MockUSDC} from "../../contracts/MockUSDC.sol";

contract QuantumFlexUSDCSettlerTest is Test {
    QuantumFlexUSDCSettler public settler;
    MockUSDC public usdc;

    uint256 internal constant P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551;
    uint256 internal constant ATTESTER_PK = 0xA11CE;
    uint256 internal constant ATTACKER_PK = 0xBAD;

    address public owner = address(0xAA1);
    address public relayer = address(0xBB2);
    address public computeProvider = address(0x742d35Cc6634C0532925a3b844Bc454e4438f44e);
    address public treasuryAddr = address(0xCC3);

    bytes32 internal qx;
    bytes32 internal qy;

    // Empirical Payload 1: ibm_fez Bell state run (job db8r00tckpjs73b1i2b0)
    bytes public fezPayload = bytes('{"backend":"ibm_fez","correlation":0.9258,"counts":{"00":104,"01":10,"10":9,"11":133},"job_id":"db8r00tckpjs73b1i2b0","shots":256}');
    bytes32 public fezBlockHash = 0xda1b22d736f455b156b58796f3707f695157bd9fcfc79159782e3b20ed42aad6;

    // Empirical Payload 2: ibm_marrakesh 3Q GHZ run (job db97j9s24mrc7383jm50, Ledger Entry #38)
    bytes public marrakeshPayload = bytes('{"backend":"ibm_marrakesh","correlation":0.9307,"counts":{"000":486,"001":16,"010":13,"011":3,"100":10,"101":7,"110":22,"111":467},"job_id":"db97j9s24mrc7383jm50","shots":1024}');
    bytes32 public marrakeshBlockHash = 0x366986372c6667547793791e48e15ca8b480cc3557f0de79f075d0e4794b68bf;

    // Empirical Payload 3: ibm_kingston 156Q Heron r2 GHZ & QAOA run (job dbl33e56p51s73cnltvg, Ledger Entry #42)
    bytes public kingstonPayload = bytes('{"backend":"ibm_kingston","correlation":0.9453,"counts":{"000":132,"001":1,"011":3,"100":2,"101":6,"110":2,"111":110},"job_id":"dbl33e56p51s73cnltvg","shots":256}');
    bytes32 public kingstonBlockHash = 0xb0a72c7a77fe7010f59292acda1df7c03facce6edc18359ad97e89eccd33fc84;

    function setUp() public {
        vm.warp(1_800_000_000);
        vm.startPrank(owner);
        usdc = new MockUSDC();
        settler = new QuantumFlexUSDCSettler(address(usdc), owner);

        usdc.mint(owner, 10_000 * 10 ** 6);
        usdc.approve(address(settler), 10_000 * 10 ** 6);
        settler.depositEscrow(10_000 * 10 ** 6);

        (uint256 x, uint256 y) = vm.publicKeyP256(ATTESTER_PK);
        qx = bytes32(x);
        qy = bytes32(y);
        settler.setAttester(qx, qy);
        settler.setMaxPayout(100 * 10 ** 6);
        settler.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        vm.stopPrank();
    }

    // ----------------------------------------------------------------- helpers

    function _settlement(bytes32 blockHash, string memory jobId, uint256 amount, uint256 corr, int256 witness)
        internal
        view
        returns (QuantumFlexUSDCSettler.Settlement memory)
    {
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

    function _fez(uint256 amount) internal view returns (QuantumFlexUSDCSettler.Settlement memory) {
        return _settlement(fezBlockHash, "db8r00tckpjs73b1i2b0", amount, 9258, 0);
    }

    function _signFor(QuantumFlexUSDCSettler target, QuantumFlexUSDCSettler.Settlement memory s, uint256 pk)
        internal
        view
        returns (bytes32 r, bytes32 sLow)
    {
        (bytes32 rr, bytes32 ss) = vm.signP256(pk, sha256(abi.encodePacked(target.settlementDigest(s))));
        if (uint256(ss) > P256_N / 2) {
            ss = bytes32(P256_N - uint256(ss));
        }
        return (rr, ss);
    }

    function _sign(QuantumFlexUSDCSettler.Settlement memory s, uint256 pk) internal view returns (bytes32, bytes32) {
        return _signFor(settler, s, pk);
    }

    function _settle(QuantumFlexUSDCSettler.Settlement memory s, bytes memory payload, uint256 pk)
        internal
        returns (bytes32)
    {
        (bytes32 r, bytes32 sg) = _sign(s, pk);
        vm.prank(relayer);
        return settler.executeMicroSettlement(s, payload, r, sg);
    }

    function _freshSettler() internal returns (QuantumFlexUSDCSettler f) {
        vm.prank(owner);
        f = new QuantumFlexUSDCSettler(address(usdc), owner);
    }

    // ------------------------------------------------------------ happy paths

    function test_FezBell_Settles() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        uint256 before_ = usdc.balanceOf(computeProvider);
        bytes32 key = _settle(s, fezPayload, ATTESTER_PK);
        assertEq(usdc.balanceOf(computeProvider), before_ + 20 * 10 ** 6);
        assertTrue(settler.executedProofs(fezBlockHash));
        assertEq(key, sha256(abi.encodePacked(fezBlockHash)));
    }

    function test_Marrakesh3QGHZ_Settles() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(marrakeshBlockHash, "db97j9s24mrc7383jm50", 20 * 10 ** 6, 9307, 0);
        _settle(s, marrakeshPayload, ATTESTER_PK);
        assertTrue(settler.executedProofs(marrakeshBlockHash));
        assertEq(usdc.balanceOf(computeProvider), 20 * 10 ** 6);
    }

    function test_KingstonHeronR2_GHZAndQAOASettles() public {
        // Kingston GHZ state fidelity 93.55% (9355 bps), 95% witness UCB -4174 bps
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(kingstonBlockHash, "dbl33e56p51s73cnltvg", 20 * 10 ** 6, 9355, -4174);
        _settle(s, kingstonPayload, ATTESTER_PK);
        assertTrue(settler.executedProofs(kingstonBlockHash));
        assertEq(usdc.balanceOf(computeProvider), 20 * 10 ** 6);
    }

    function test_StrictNegativeWitness_Settles() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(fezBlockHash, "db8r00tckpjs73b1i2b0", 20 * 10 ** 6, 7000, -500);
        _settle(s, fezPayload, ATTESTER_PK);
        assertTrue(settler.executedProofs(fezBlockHash));
    }

    function test_FeeSplit() public {
        vm.prank(owner);
        settler.setProtocolFee(200, treasuryAddr);
        _settle(_fez(20 * 10 ** 6), fezPayload, ATTESTER_PK);
        assertEq(usdc.balanceOf(treasuryAddr), 400_000);
        assertEq(usdc.balanceOf(computeProvider), 19_600_000);
    }

    // ------------------------------------------------------ attestation failures

    function test_FabricatedProof9999_Reverts() public {
        bytes memory fake = bytes('{"fake":true}');
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(sha256(fake), "fake", 100 * 10 ** 6, 9999, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTACKER_PK);
        vm.prank(relayer);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, fake, r, sg);
    }

    function test_WrongKey_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTACKER_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_HighS_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        bytes32 high = bytes32(P256_N - uint256(sg));
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, fezPayload, r, high);
    }

    function test_AlteredAmountAfterSigning_Reverts() public {
        (bytes32 r, bytes32 sg) = _sign(_fez(20 * 10 ** 6), ATTESTER_PK);
        QuantumFlexUSDCSettler.Settlement memory altered = _fez(21 * 10 ** 6);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(altered, fezPayload, r, sg);
    }

    function test_OtherChain_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        vm.chainId(84532);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.chainId(8453);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_OtherContract_Reverts() public {
        QuantumFlexUSDCSettler other = _freshSettler();
        vm.startPrank(owner);
        other.setAttester(qx, qy);
        other.setMaxPayout(100 * 10 ** 6);
        other.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        vm.stopPrank();

        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _signFor(settler, s, ATTESTER_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttestation.selector);
        other.executeMicroSettlement(s, fezPayload, r, sg);
    }

    // --------------------------------------------------------- precondition checks

    function test_Expired_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.warp(s.deadline + 1);
        vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.SignatureExpired.selector, s.deadline));
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_OverCap_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(100 * 10 ** 6 + 1);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.AmountExceedsCap.selector, 100_000_001, 100_000_000)
        );
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_ZeroAmount_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.ZeroAmount.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_ZeroRecipient_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        s.recipient = address(0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.ZeroAddressRecipient.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_AttesterUnset_Reverts() public {
        QuantumFlexUSDCSettler f = _freshSettler();
        vm.prank(owner);
        f.setMaxPayout(100 * 10 ** 6);
        vm.prank(owner);
        f.setLegacySettlementAllowed(true); // pre-recompute tests exercise the attester-supplied path
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _signFor(f, s, ATTESTER_PK);
        vm.expectRevert(QuantumFlexUSDCSettler.AttesterNotSet.selector);
        f.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_FreshDeploy_PaysNothing() public {
        QuantumFlexUSDCSettler f = _freshSettler();
        vm.prank(owner);
        f.setAttester(qx, qy);
        // Fresh deploys also start in strict mode (see Recompute tests); enable legacy here so this
        // test still proves the zero payout cap on its own refuses payment.
        vm.prank(owner);
        f.setLegacySettlementAllowed(true);
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _signFor(f, s, ATTESTER_PK);
        vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.AmountExceedsCap.selector, 20 * 10 ** 6, 0));
        f.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_Replay_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
        vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.ProofAlreadyExecuted.selector, fezBlockHash));
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_TamperedPayload_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        bytes memory tampered = bytes('{"backend":"ibm_fez","correlation":0.9999}');
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.DigestMismatch.selector, sha256(tampered), fezBlockHash)
        );
        settler.executeMicroSettlement(s, tampered, r, sg);
    }

    function test_BelowThreshold_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _settlement(fezBlockHash, "db8r00tckpjs73b1i2b0", 20 * 10 ** 6, 8499, 0);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.expectRevert(abi.encodeWithSelector(QuantumFlexUSDCSettler.FidelityBelowThreshold.selector, 8499, int256(0)));
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_InsufficientEscrow_Reverts() public {
        vm.prank(owner);
        settler.setMaxPayout(20_000 * 10 ** 6);
        QuantumFlexUSDCSettler.Settlement memory s = _fez(10_001 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.expectRevert(
            abi.encodeWithSelector(
                QuantumFlexUSDCSettler.InsufficientEscrowBalance.selector, 10_001 * 10 ** 6, 10_000 * 10 ** 6
            )
        );
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    // ------------------------------------------------------------------- admin

    function test_SetAttester_RejectsOffCurve() public {
        vm.prank(owner);
        vm.expectRevert(QuantumFlexUSDCSettler.InvalidAttesterKey.selector);
        settler.setAttester(bytes32(uint256(1)), bytes32(uint256(1)));
    }

    function test_OwnerOnlySetters() public {
        vm.startPrank(relayer);
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, relayer));
        settler.setAttester(qx, qy);
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, relayer));
        settler.setMaxPayout(1);
        vm.stopPrank();
    }

    function test_Paused_Reverts() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.prank(owner);
        settler.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_RevokeAttester_HaltSettlements() public {
        QuantumFlexUSDCSettler.Settlement memory s = _fez(20 * 10 ** 6);
        (bytes32 r, bytes32 sg) = _sign(s, ATTESTER_PK);
        vm.prank(owner);
        settler.revokeAttester();

        assertEq(settler.attesterQx(), bytes32(0));
        assertEq(settler.attesterQy(), bytes32(0));

        vm.prank(relayer);
        vm.expectRevert(QuantumFlexUSDCSettler.AttesterNotSet.selector);
        settler.executeMicroSettlement(s, fezPayload, r, sg);
    }

    function test_RevokeAttester_NonOwner_Reverts() public {
        vm.prank(relayer);
        vm.expectRevert(abi.encodeWithSelector(Ownable.OwnableUnauthorizedAccount.selector, relayer));
        settler.revokeAttester();
    }

    function test_GoldenPhaseGhostSink_BlockCba94afe_SettlesAndRevertsOnMutation() public {
        QuantumFlexUSDCSettler.Settlement memory s =
            _settlement(marrakeshBlockHash, "db97j9s24mrc7383jm50", 20 * 10 ** 6, 8691, 0);
        _settle(s, marrakeshPayload, ATTESTER_PK);
        assertTrue(settler.executedProofs(marrakeshBlockHash));
        assertEq(usdc.balanceOf(computeProvider), 20 * 10 ** 6);
        assertEq(
            sha256(bytes('{"timestamp_utc":"2026-11-06T20:51:04.630953+00:00","previous_block_hash":"d2a907fe099fcc09af1e87a12a91d2cac29aaddd8fa922ffcf22411145383920","equation_invariant":"Y = f(x - h) + k","payload":{"shots":1024,"counts":{"1010":4,"1101":14,"0010":318,"0000":8,"1110":69,"0100":302,"0110":5,"1000":86,"1100":3,"0101":46,"1001":11,"0001":56,"1111":10,"1011":9,"0111":29,"0011":54},"ghost_node":{"anomaly_score":0.8691,"ghost_node_sink_sha256":"ba50ebce0c572d7147bb3147232da16177a7f730ce383e6c0b2ecced4cdebddc"},"mlkem_seed":{"mlkem_seed_sha3_256":"1804a7f65688edd3d044045492368380d34bd6fd4afb3940a7f8c0805adcd30e","entropy_source":"IBM Heron QPU + Thermodynamic Ghost Sink"}}}')),
            bytes32(0xcba94afe4d1cd29f1ce16034bbf71c19b66187958b0aef8dd0afbde127862357),
            "Golden-phase ledger SHA-256 anchor mismatch"
        );
    }
}
