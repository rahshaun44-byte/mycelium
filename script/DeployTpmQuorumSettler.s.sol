// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {QuantumFlexUSDCSettler} from "../contracts/QuantumFlexUSDCSettler.sol";

/// @notice Deploys QuantumFlexUSDCSettler on Arc testnet with a 2-of-3 hardware quorum.
/// @dev Attester keys: docs/evidence/attesters/ATTESTER_KEYS_2026-11-23.json
///      (Yoga Pluton TPM + g6pro TPM at handle 0x81000010, Pixel Titan M3 StrongBox).
///      The broadcaster becomes owner (testnet only). Payouts are capped at 1 USDC.
///      Testnet only: refuses any other chain.
///      forge script script/DeployTpmQuorumSettler.s.sol --rpc-url https://rpc.testnet.arc.io \
///          --account qf_testnet_v2 --broadcast
contract DeployTpmQuorumSettler is Script {
    uint256 public constant ARC_TESTNET = 5042002;
    address public constant ARC_USDC = 0x3600000000000000000000000000000000000000;

    bytes32 constant YOGA_QX = 0xf5c54347850ae8d8ed0c1ef3da4e0a36b4ec52abce633392c516012a3dec5011;
    bytes32 constant YOGA_QY = 0xc875c2d30451308ec0f2bd7b6a3a72cbf6fdfa8b37f59a83cd9dde883b194c87;
    bytes32 constant G6PRO_QX = 0x0c09de8eefaea9409c02203a2a897ffcaa1d921a1cdfc785dbbf9c0fa160efcd;
    bytes32 constant G6PRO_QY = 0x57c6e56302476ef0005e77f1552a2caaf920b8fe9ea433d681b690043196dd5b;
    bytes32 constant PIXEL_QX = 0x1f575d4139e0f640ead503abda4cfde24dc962c9edc541ba55277ee1d6078a9b;
    bytes32 constant PIXEL_QY = 0xc0da8c65f2b7a78d8ba4b039ca566150f0e0b16f2df89a3a8a19bf5c4bd51593;

    function run() external returns (QuantumFlexUSDCSettler settler) {
        require(block.chainid == ARC_TESTNET, "Arc testnet only");

        vm.startBroadcast();
        (, address owner,) = vm.readCallers(); // the account actually broadcasting
        settler = new QuantumFlexUSDCSettler(ARC_USDC, owner);
        settler.setAttester(YOGA_QX, YOGA_QY);
        settler.addAttester(G6PRO_QX, G6PRO_QY);
        settler.addAttester(PIXEL_QX, PIXEL_QY);
        settler.setAttestationThreshold(2);
        settler.setMaxPayout(1_000_000); // 1 USDC cap on testnet
        settler.setLegacySettlementAllowed(true); // attester-supplied path, as in the local e2e
        vm.stopBroadcast();

        console.log("Settler      :", address(settler));
        console.log("Owner        :", owner);
        console.log("Attesters    :", settler.registeredAttestersCount());
        console.log("Threshold    :", settler.attestationThreshold());
        console.log("Max payout   :", settler.maxPayoutUSDC());
    }
}
