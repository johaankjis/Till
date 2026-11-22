# Glossary

**TON / GRAM:** provisional product terminology for the native coin. Verify current naming against primary sources. Till's agreed amount scale is 1 unit = 1,000,000,000 nano; no token/jetton payments in MVP.

**Gram Wallet / Tonkeeper:** candidate wallet products. Current availability, testnet procedures and organizer eligibility are verification tasks, not established by this repository.

**Testnet:** development network with no real-value payments. Till pins its endpoint/network and immutable receiver. Address presentation flags alone do not prove the selected network.

**Wallet address:** receiving account identifier; compare canonical account values, not formatted strings. Till never receives seeds or signing keys.

**Nano:** smallest agreed unit. Store integer nano; API values are decimal strings. Never calculate money using binary floating point.

**Order code:** permanent globally unique full invoice reference, e.g. `TILL-7F3K9Q2M6R8X`. Goes into payment URL and transaction comment. Never reused.

**Display reference:** lens-only suffix, e.g. `…2M6R8X`; extend on visible collisions. Never sufficient for matching or commands.

**Transaction comment:** decoded text payload carrying exactly one valid full order-code token.

**Transaction identity / logical time:** account-chain identifiers used for deduplication and recovery. Verify actual API fields and continuity using fixtures.

**Payment ledger:** immutable received-transfer evidence, including accepted allocations and unmatched/late problems. Distinct from the completed-sales total.

**Checkpoint:** durable account-history boundary. Advance only after a complete validated batch commits; never jump to head after restart.

**Expiry:** fixed ten-minute order deadline evaluated at backend processing time. A previously timely chain transfer discovered afterward is still flagged late.

**Daily sales:** count and requested amounts of orders first marked paid within the Dubai calendar day; excludes extras, partial and unmatched funds.

**Custody:** holding funds or private keys. Till has neither; payments go directly from customer to seller.

**Pairing / session:** one-use short code exchanged for a random seller-scoped token. All private operations require an unexpired, unrevoked session.

**TON Connect / TON Pay:** possible stretch checkout tools; external API support and current package interfaces require verification before use.
