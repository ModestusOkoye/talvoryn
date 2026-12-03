# Holder Signals evidence: 53M NEAR moved from an exchange account

The Nov 26–Dec 2 balance sample reported a decline of 53,000,000 NEAR for `binancecold3.near` at its displayed precision. [NearBlocks account receipts](https://api.nearblocks.io/v3/accounts/binancecold3.near/receipts?limit=25) show two successful native TRANSFER receipts on Nov 27 (UTC); the associated transaction list agrees.

| Principal (NEAR) | Receiver | Transaction | Transfer receipt |
| --- | --- | --- | --- |
| 3,000,000 | `3d9ccff55cef5a3efd1fe14b14509b726123910845243ef1671b45e46f214324` | [NearBlocks](https://nearblocks.io/txns/G3bTdCjWVMuLWc5BWFETVWaTzPS9aosKzdC5atzxTTMK) | `BGKKhH7TkF3kdE27KUNuBjJL7iEvs4BFREL5jfEvSNBb` |
| 50,000,000 | `27ddc83845172d5ee380af7ba6bcc524145892ff0b91a6078e9ae6d26655e56a` | [NearBlocks](https://nearblocks.io/txns/H17Yi9qkAftMcvXozNzra6LPe11Lqq1RkzbNdfz8MX2b) | `E9u8tWtM62sNcVCn49Q23umKHbPTHaeNDB8HH3fvDshh` |

The two transfer principals reconcile to the displayed balance decline. Do not double-count the transaction and receipt records, or count minor system receipts as principal. Neither transfer was a swap. The receiving accounts' beneficial ownership was not established by this trace, so this is not a verified exchange withdrawal, intra-entity reallocation, trade, or early-holder event. Safe card wording: **“Binance cold wallet moved 53M NEAR in two transfers.”** It belongs in activity; no buy/sell score.

Source: NearBlocks public transaction and receipt API (retrieved 2026-12-03 UTC). This checks the largest balance change only, not full attribution of the 100-account cohort.

## Attribution follow-up
[ChainAlert’s Binance reserve tracker](https://app.chainalert.me/data/exchange-reserves/binance/) lists the 50M destination under Binance. This supports a likely internal transfer, not independently confirmed ownership. The 3M destination remains unverified. Do not convert either movement into a trade signal.
