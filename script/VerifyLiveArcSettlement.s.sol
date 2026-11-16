// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {QuantumFlexUSDCSettler} from "../contracts/QuantumFlexUSDCSettler.sol";

/// @notice Emulates Circle Arc L1 Native Coin Bridge Precompile (0x1800...0000) in local REVM fork
contract ArcNativePrecompileShim {
    address private constant VM_ADDRESS = address(uint160(uint256(keccak256("hevm cheat code"))));

    function transfer(address from, address to, uint256 amountWei) external returns (bool) {
        uint256 fromBal = from.balance;
        require(fromBal >= amountWei, "ArcNativePrecompileShim: insufficient balance");
        (bool ok1,) = VM_ADDRESS.call(abi.encodeWithSignature("deal(address,uint256)", from, fromBal - amountWei));
        (bool ok2,) = VM_ADDRESS.call(abi.encodeWithSignature("deal(address,uint256)", to, to.balance + amountWei));
        require(ok1 && ok2, "ArcNativePrecompileShim: deal failed");
        return true;
    }
}

contract VerifyLiveArcSettlement is Script {
    address constant LIVE_SETTLER = 0x651DdaF94a96A794Db2cEc70Bce482f175E7d6ba;
    address constant ARC_USDC     = 0x3600000000000000000000000000000000000000;
    address constant LIVE_OWNER   = 0x79684FA8c191748f63969988BF68e0368a1287D5;
    address constant RECIPIENT    = 0x1205fF17B537Cb4e46A233Ce433263eAF372829c;

    bytes32 constant QX = 0x3d82ae13fc5caa335f2c25699fd2cba77dfeeb9210a0e28ade318f39c3094810;
    bytes32 constant QY = 0x3d98263dd268a69ebe6af1e1b7340902cb4768c8c7aeb028849488defb0d1c82;

    bytes32 constant BLOCK_HASH = 0xefe391592c3e2f4b61f0218edb6d1a5f0609dd1e00f8ab30593de2813dabf812;
    bytes32 constant SIG_R      = 0xcc974bc55af65f48659e0b05fd478f0aaaeca13d6eb81ada60cb997aff9bd06e;
    bytes32 constant SIG_S      = 0x73b12415e15194e6393a646058503b0d6b4d535af1b8c4664cb96501c490ba44;

    function run() external {
        QuantumFlexUSDCSettler settler = QuantumFlexUSDCSettler(LIVE_SETTLER);
        IERC20 usdc = IERC20(ARC_USDC);

        // Install Arc L1 precompile shims at 0x1800...0000 and 0x1800...0001 for local REVM fork
        ArcNativePrecompileShim shim = new ArcNativePrecompileShim();
        vm.etch(0x1800000000000000000000000000000000000000, address(shim).code);
        vm.allowCheatcodes(0x1800000000000000000000000000000000000000);
        vm.mockCall(
            0x1800000000000000000000000000000000000001,
            bytes(""),
            abi.encode(false)
        );

        console.log("==================================================================");
        console.log(" QF-ARC-02: LIVE ARC TESTNET FORK SETTLEMENT VERIFICATION");
        console.log("==================================================================");
        console.log("Chain ID               :", block.chainid);
        console.log("Block Number           :", block.number);
        console.log("Live Settler Contract  :", address(settler));
        console.log("Owner USDC Balance (Pre):", usdc.balanceOf(LIVE_OWNER));
        console.log("Recipient Balance (Pre):", usdc.balanceOf(RECIPIENT));

        vm.startPrank(LIVE_OWNER);

        // 1. Register P-256 Attester Public Key
        settler.setAttester(QX, QY);
        console.log("Attester Registered Qx :", vm.toString(settler.attesterQx()));

        // 2. Approve & Deposit 1.00 USDC (1_000_000 units) into Escrow
        usdc.approve(address(settler), 1_000_000);
        settler.depositEscrow(1_000_000);
        console.log("Escrow Balance (Post-Deposit):", settler.escrowBalance());

        // 3. Execute Micro-Settlement for Certified IBM Kingston Heron r2 Run #43
        QuantumFlexUSDCSettler.Settlement memory s = QuantumFlexUSDCSettler.Settlement({
            blockHash: BLOCK_HASH,
            jobId: "dblq0mhkbkrc73co7dqg",
            recipient: RECIPIENT,
            amountUSDC: 1_000_000,
            correlationBps: 9438,
            witnessUcbBps: -4357,
            deadline: 1893456000
        });

        bytes memory canonicalPayload = bytes(
            '{"backend":"ibm_kingston","correlation_bps":9438,"job_id":"dblq0mhkbkrc73co7dqg","shots":6144,"witness_ucb_bps":-4357,"zero_entropy":0}'
        );

        bytes32 idempotencyKey = settler.executeMicroSettlement(s, canonicalPayload, SIG_R, SIG_S);

        console.log("Settlement Executed! Idempotency Key:", vm.toString(idempotencyKey));
        console.log("Executed Proof Flag    :", settler.executedProofs(BLOCK_HASH));
        console.log("Escrow Balance (Final) :", settler.escrowBalance());
        console.log("Recipient Balance(Post):", usdc.balanceOf(RECIPIENT));
        console.log("Owner Balance (Final)  :", usdc.balanceOf(LIVE_OWNER));

        // 4. Verify Replay Protection (must revert ProofAlreadyExecuted)
        vm.expectRevert(
            abi.encodeWithSelector(QuantumFlexUSDCSettler.ProofAlreadyExecuted.selector, BLOCK_HASH)
        );
        settler.executeMicroSettlement(s, canonicalPayload, SIG_R, SIG_S);
        console.log("Replay Protection      : VERIFIED (ProofAlreadyExecuted reverted cleanly)");

        vm.stopPrank();
        console.log("==================================================================");
    }
}
