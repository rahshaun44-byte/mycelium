# QF-AUDIT-010 unaudited delta

11 net-new, 0 modified in scope since 6476e9d9

- Head: `bbeda7b27ae80abcf070e0158cb8a31e87bb2286`
- Audited baseline: `6476e9d91245b0934377ef09edd201f6bf0e46ec`
- Audit report: audits/2026-10-12-midnight-adapter-cantina-draft.pdf
- Scope: src/adapters/midnight

## Files

| Status | Path | From | Content changed | Note |
|---|---|---|---|---|
| RENAMED | `src/adapters/midnight/MidnightAdapter.sol` | `src/adapters/MidnightAdapter.sol` | yes |  |
| RENAMED | `src/adapters/midnight/MidnightAdapterFactory.sol` | `src/adapters/MidnightAdapterFactory.sol` | yes |  |
| NET_NEW | `src/adapters/midnight/README.md` |  | yes | not a Solidity file |
| NET_NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGateFactory.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/WhitelistEnterSubGateFactory.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IEnterGateFactory.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IEnterSubGate.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGateFactory.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` |  | yes |  |
| NET_NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGateFactory.sol` |  | yes |  |
| RENAMED | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `src/adapters/interfaces/IMidnightAdapter.sol` | yes |  |
| RENAMED | `src/adapters/midnight/interfaces/IMidnightAdapterFactory.sol` | `src/adapters/interfaces/IMidnightAdapterFactory.sol` | yes |  |
| RENAMED | `src/adapters/midnight/libraries/PackedDurationsLib.sol` | `src/adapters/libraries/DurationsLib.sol` | yes |  |
| RENAMED | `src/adapters/midnight/ratifiers/MidnightAdapterPriceRatifierV1.sol` | `src/adapters/ratifiers/MidnightAdapterPriceRatifierV1.sol` | yes |  |
| RENAMED | `src/adapters/midnight/ratifiers/MidnightAdapterRateRatifierV1.sol` | `src/adapters/ratifiers/MidnightAdapterRateRatifierV1.sol` | yes |  |
| RENAMED | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | `src/adapters/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | yes |  |
| RENAMED | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | `src/adapters/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | yes |  |

## Where to look (P0–P2)

| Priority | Change | Path | Function | Signals |
|---|---|---|---|---|
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.decreaseMaxNetSellRate(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.decreaseMaxTtm(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.decreaseMinNetBuyRate(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.decreaseShortfallAllowance(uint256)` | auth, external_call, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.forceRemove(bytes32)` | external_call |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.increaseMaxNetSellRate(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.increaseMaxTtm(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.increaseMinNetBuyRate(uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.increaseShortfallAllowance(uint256)` | state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.multicall(bytes[])` | auth, external_call |
| P0 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.setMinForceSellPrice(bytes32,uint256)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/MidnightAdapterFactory.sol` | `MidnightAdapterFactory.createMidnightAdapter(address,uint256[],address,bytes32)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.addAdmitterFactory(address)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.admit(address,address)` | auth, external_call, state_write |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.canIncreaseCredit(address)` | auth, external_call |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.canIncreaseDebt(address)` | auth, external_call |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.roleSetter()` | auth, external_call |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.unadmit()` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGateFactory.sol` | `IKRCompatibleEnterGateFactory.createIKRCompatibleEnterGate(address,bool,bytes32)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.DOMAIN_SEPARATOR()` |  |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.creditIncreaseAllowed(address)` | auth |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.debtIncreaseAllowed(address)` | auth |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.multicall(bytes[])` | auth, external_call |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.setIsWhitelisted(bool,address,bool)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.setIsWhitelistedWithSig(bool,address,bool,uint256,uint256,uint8,bytes32,bytes32)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.setIsWhitelister(bool,address,bool)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.setRoleSetter(bool,address)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGateFactory.sol` | `WhitelistEnterSubGateFactory.createWhitelistEnterSubGate(address,address,bool,bool,bytes32)` | auth, state_write |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IEnterGateFactory.sol` | `IEnterGateFactory.isCreated(address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IEnterSubGate.sol` | `IEnterSubGate.creditIncreaseAllowed(address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IEnterSubGate.sol` | `IEnterSubGate.debtIncreaseAllowed(address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IEnterSubGate.sol` | `IEnterSubGate.roleSetter(bool)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.addAdmitterFactory(address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.admit(address,address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.admitEnabled()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.admitterFactory(address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.roleSetter()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.subGate()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGate.sol` | `IIKRCompatibleEnterGate.unadmit()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IIKRCompatibleEnterGateFactory.sol` | `IIKRCompatibleEnterGateFactory.createIKRCompatibleEnterGate(address,bool,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.CREDIT_OPEN()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.DEBT_OPEN()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.DOMAIN_SEPARATOR()` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.isWhitelisted(bool,address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.isWhitelister(bool,address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.multicall(bytes[])` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.nonces(bool,address,address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.setIsWhitelisted(bool,address,bool)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.setIsWhitelistedWithSig(bool,address,bool,uint256,uint256,uint8,bytes32,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.setIsWhitelister(bool,address,bool)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGate.sol` | `IWhitelistEnterSubGate.setRoleSetter(bool,address)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGateFactory.sol` | `IWhitelistEnterSubGateFactory.createWhitelistEnterSubGate(address,address,bool,bool,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/gates/interfaces/IWhitelistEnterSubGateFactory.sol` | `IWhitelistEnterSubGateFactory.isCreated(address)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.MAX_DURATIONS()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.admitting()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.decreaseMaxNetSellRate(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.decreaseMaxTtm(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.decreaseMinNetBuyRate(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.decreaseShortfallAllowance(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.enterGateFactory()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.factory()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.forceRemove(bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.inProgressBuyMarketId()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.inProgressBuyNetCredit()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.inProgressBuyNetRate()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.increaseMaxNetSellRate(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.increaseMaxTtm(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.increaseMinNetBuyRate(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.increaseShortfallAllowance(uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.maxNetSellRate()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.minNetBuyRate()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.multicall(bytes[])` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.setMinForceSellPrice(bytes32,uint256)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapter.sol` | `IMidnightAdapterBase.shortfallAllowance()` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapterFactory.sol` | `IMidnightAdapterFactory.createMidnightAdapter(address,uint256[],address,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/interfaces/IMidnightAdapterFactory.sol` | `IMidnightAdapterFactory.isCreated(address)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/MidnightAdapterPriceRatifierV1.sol` | `MidnightAdapterPriceRatifierV1.setIsRootRatified(address,bytes32,bool,address)` | auth, external_call, state_write |
| P0 | NEW | `src/adapters/midnight/ratifiers/MidnightAdapterRateRatifierV1.sol` | `MidnightAdapterRateRatifierV1.setIsRootRatified(address,bytes32,bool,address)` | auth, external_call, state_write |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | `IMidnightAdapterPriceRatifierV1.isRootRatified(address,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | `IMidnightAdapterPriceRatifierV1.rootNonce(address,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | `IMidnightAdapterPriceRatifierV1.setIsRootRatified(address,bytes32,bool,address)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterPriceRatifierV1.sol` | `IMidnightAdapterPriceRatifierV1.setIsRootRatifiedWithSig(address,bytes32,uint256,bool,uint128,uint256,uint8,bytes32,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | `IMidnightAdapterRateRatifierV1.isRootRatified(address,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | `IMidnightAdapterRateRatifierV1.rootNonce(address,bytes32)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | `IMidnightAdapterRateRatifierV1.setIsRootRatified(address,bytes32,bool,address)` |  |
| P0 | NEW | `src/adapters/midnight/ratifiers/interfaces/IMidnightAdapterRateRatifierV1.sol` | `IMidnightAdapterRateRatifierV1.setIsRootRatifiedWithSig(address,bytes32,uint256,bool,uint128,uint256,uint8,bytes32,bytes32)` |  |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.allocate(bytes,uint256,bytes4,address)` | auth |
| P1 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.constructor(address,address,uint256[],address)` | auth, external_call, state_write |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.deallocate(bytes,uint256,bytes4,address)` | auth, external_call, state_write |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.ids(Market)` | auth |
| P1 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.isAllocator(address)` | auth, external_call |
| P1 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.isCurator(address)` | auth, external_call |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.isRatified(Offer,bytes,address)` | auth |
| P1 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.isSentinel(address)` | auth, external_call |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.onBuy(bytes32,Market,uint256,uint256,uint256,address,bytes)` | auth, external_call, state_write |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.onSell(bytes32,Market,uint256,uint256,uint256,address,address,bytes)` | auth, external_call, state_write |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.realAssets()` | auth, external_call |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.revoke(bytes)` | auth |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.setConsumed(bytes32,uint128)` | auth |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.setIsSubRatifier(address,bool)` | auth |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.submit(bytes)` | auth, state_write |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.take(Offer,bytes,uint256,bytes)` | auth, external_call |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.timelocked()` | auth |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.unsetForceSellable(bytes32)` | auth |
| P1 | MODIFIED | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.withdrawToVault(Market,uint256)` | auth, external_call |
| P1 | NEW | `src/adapters/midnight/MidnightAdapterFactory.sol` | `MidnightAdapterFactory.constructor(address)` | state_write |
| P1 | NEW | `src/adapters/midnight/gates/IKRCompatibleEnterGate.sol` | `IKRCompatibleEnterGate.constructor(address,bool)` | auth, state_write |
| P1 | NEW | `src/adapters/midnight/gates/WhitelistEnterSubGate.sol` | `WhitelistEnterSubGate.constructor(address,address,bool,bool)` | state_write |
| P1 | MODIFIED | `src/adapters/midnight/ratifiers/MidnightAdapterPriceRatifierV1.sol` | `MidnightAdapterPriceRatifierV1.setIsRootRatifiedWithSig(address,bytes32,uint256,bool,uint128,uint256,uint8,bytes32,bytes32)` | auth, external_call |
| P1 | MODIFIED | `src/adapters/midnight/ratifiers/MidnightAdapterRateRatifierV1.sol` | `MidnightAdapterRateRatifierV1.setIsRootRatifiedWithSig(address,bytes32,uint256,bool,uint128,uint256,uint8,bytes32,bytes32)` | auth, external_call |
| P2 | NEW | `src/adapters/midnight/MidnightAdapter.sol` | `MidnightAdapter.liquidationLocked(bytes32)` | external_call |

Lower priority: 10 view/pure (P3), 2 cosmetic or event-only (P4); see the JSON.

Fuzz targets are written by a human; this file only ranks where to look.
