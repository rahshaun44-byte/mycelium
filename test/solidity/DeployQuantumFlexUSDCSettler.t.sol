// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {DeployQuantumFlexUSDCSettler} from "../../script/DeployQuantumFlexUSDCSettler.s.sol";

contract DeployQuantumFlexUSDCSettlerTest is Test {
    DeployQuantumFlexUSDCSettler private deployScript;

    function setUp() public {
        deployScript = new DeployQuantumFlexUSDCSettler();
    }

    function testBaseChainDefaults() public view {
        assertEq(deployScript.defaultUsdcForChain(84532), deployScript.BASE_SEPOLIA_USDC());
        assertEq(deployScript.defaultUsdcForChain(8453), deployScript.BASE_MAINNET_USDC());
    }

    function testArcMainnetDefault() public view {
        assertEq(deployScript.defaultUsdcForChain(5042), deployScript.ARC_USDC_PRECOMPILE());
    }

    function testArcTestnetDefault() public view {
        assertEq(deployScript.defaultUsdcForChain(5042002), deployScript.ARC_USDC_PRECOMPILE());
    }

    function testUnrecognizedArcChainIdReverts() public {
        vm.expectRevert(
            abi.encodeWithSelector(
                DeployQuantumFlexUSDCSettler.UnsupportedChainId.selector,
                5042001
            )
        );
        deployScript.defaultUsdcForChain(5042001);
    }

    function testUnsupportedChainRevertsInsteadOfDefaultingToSepolia() public {
        vm.expectRevert(
            abi.encodeWithSelector(
                DeployQuantumFlexUSDCSettler.UnsupportedChainId.selector,
                1
            )
        );
        deployScript.defaultUsdcForChain(1);
    }
}
