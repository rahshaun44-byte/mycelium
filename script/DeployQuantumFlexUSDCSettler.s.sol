// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console} from "forge-std/Script.sol";
import {QuantumFlexUSDCSettler} from "../contracts/QuantumFlexUSDCSettler.sol";

/**
 * @title DeployQuantumFlexUSDCSettler
 * @notice Foundry deployment script for Base Sepolia (84532), Base Mainnet (8453),
 *         Arc Testnet (5042002), and Arc Mainnet (5042)
 *
 * Canonical USDC Addresses (6 decimals):
 * - Base Sepolia (84532): 0x036CbD53842c5426634e7929541eC2318f3dCF7e
 * - Base Mainnet (8453):  0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913
 * - Arc L1 (5042/5042002): 0x3600000000000000000000000000000000000000
 * - Developer-Controlled Wallet / Initial Owner: 0x57Eb04f61f768Fc604A028c14eDA56346a3356bC
 */
contract DeployQuantumFlexUSDCSettler is Script {
    error UnsupportedChainId(uint256 chainId);

    // Official Circle USDC Contracts (6 decimals)
    address public constant BASE_SEPOLIA_USDC = 0x036CbD53842c5426634e7929541eC2318f3dCF7e;
    address public constant BASE_MAINNET_USDC = 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913;
    address public constant ARC_USDC_PRECOMPILE = 0x3600000000000000000000000000000000000000;

    // QuantumFlex Circle Developer-Controlled Wallet
    address public constant DEFAULT_OWNER = 0x57Eb04f61f768Fc604A028c14eDA56346a3356bC;

    function defaultUsdcForChain(uint256 chainId) public pure returns (address) {
        if (chainId == 84532) {
            return BASE_SEPOLIA_USDC;
        }
        if (chainId == 8453) {
            return BASE_MAINNET_USDC;
        }
        if (chainId == 5042 || chainId == 5042002) {
            return ARC_USDC_PRECOMPILE;
        }
        revert UnsupportedChainId(chainId);
    }

    function run() external returns (QuantumFlexUSDCSettler settler) {
        address usdcAddress = vm.envOr("USDC_ADDRESS", defaultUsdcForChain(block.chainid));
        address initialOwner = vm.envOr("INITIAL_OWNER", DEFAULT_OWNER);

        console.log("==================================================================");
        console.log(" Deploying QuantumFlexUSDCSettler (Chain ID:", block.chainid, ")");
        console.log("==================================================================");
        console.log("Target USDC Token :", usdcAddress);
        console.log("Initial Owner     :", initialOwner);

        vm.startBroadcast();
        settler = new QuantumFlexUSDCSettler(usdcAddress, initialOwner);
        vm.stopBroadcast();

        console.log("Settler Deployed At:", address(settler));
        console.log("attesterQx        :", vm.toString(settler.attesterQx()));
        console.log("maxPayoutUSDC     :", settler.maxPayoutUSDC());
        console.log("Settlements refused until setAttester and setMaxPayout are called.");
        console.log("==================================================================");
    }
}

/// @notice Alias contract so `forge script script/DeployQuantumFlexUSDCSettler.s.sol:DeploySettler` resolves cleanly.
contract DeploySettler is DeployQuantumFlexUSDCSettler {}
