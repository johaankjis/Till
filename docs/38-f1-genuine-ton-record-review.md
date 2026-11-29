# 38. F1 genuine testnet record review and narrow profile proposal

**Status: PROPOSAL ONLY — no runtime/profile implementation or activation is authorized by this document.** Codex manager prepared this directly; no workers or Fable. Runtime and the prepared deployment remain unchanged. Database provisioning, checkpoint operations, webhook registration, transfers and paid APIs remain paused.

## Decision in brief

Of the three rejected records, **only the WalletV5R1 external activation request is a proposed non-credit candidate** under the approved zero-incoming-value rule. The current error incorrectly calls it an inbound bounce return because `bounced` is null. Both genuinely aborted transactions have positive incoming native value and positive credit; neither may be classified non-credit, even where funds were subsequently bounced.

Recommended candidate: `wallet_v5r1_external_activation_no_credit.v1`, limited to the successful, typed external-in activation shape specified below. This is a versioned provider/schema interpretation, not a generic allowance for all external, outgoing, aborted or bounced transactions. Approval must name the profile and its predicates/evidence. No production registry entry is changed in this preparation task.

Even if approved and implemented, this profile would cover only one rejected record. The two positive aborted records still block a complete history batch. Do not present the proposal as making the four-record window ready or authorizing an initial checkpoint to bypass its findings.

## 1. Genuine capture and provenance

Using the operator-authorized read-only testnet scope, the manager fetched one anonymous bounded window from the existing fixed Toncenter testnet v3 endpoint, limit20, for the supplied seller receiver. It returned exactly four records, one accepted and three unsupported, matching the operator's reported counts. Capture time: `2026-11-25T15:20:15.146667+00:00`. Current four-record hashes/LTs must be compared with the operator's saved Stage6 report before claiming they are the exact same capture.

The existing read-only `inspect_history_window` reported no identity/account/predecessor findings; the oldest predecessor is zero/0. This is bounded provider continuity evidence, not independent blockchain inclusion proof. No engine, SQLite database or checkpoint was opened or written.

[Fixture manifest](references/f1-testnet-records-2026-11-25/manifest.json) records endpoint, capture metadata, original parsed-window digest and each individual fixture's digest. The four complete per-transaction JSON fixtures are genuine provider data encoded reproducibly as `till-cjson.v1` plus a final newline, with no invented semantic fields or synthetic marker. They contain public chain data, including public signed-message bodies; no private keys or bot credentials were read. This is not an exact original HTTP-byte capture.

[Source provenance](references/f1-testnet-records-2026-11-25/semantic-sources.json) records pinned primary-source URLs and SHA-256 of retrieved bytes. An additional anonymous bounded v2 raw-BOC request returned HTTP542; it was stopped without authentication/retry. No raw transaction/full inbound-envelope BOC was obtained through that request. This proposal therefore retains the existing trusted-Toncenter JSON boundary and makes no independent full-envelope/inclusion-verification claim.

## 2. Transaction-by-transaction findings

| LT / fixture | Actual observed evidence | Contract result |
|---|---|---|
| [112001405000004](references/f1-testnet-records-2026-11-25/tx-112001405000004.json) | `nonexist → uninit`; aborted; compute skipped `no_state`; internal inbound value **2,000,000,000 nano (2 TON)**; credit **2,000,000,000**; non-bounceable; no outgoing messages; after-balance2,000,000,000 | **Not non-credit.** Compute failure did not erase receipt of native value. Keep blocked; recognizing such funding would require a separately reviewed positive-value acceptance/accounting policy |
| [112001505000003](references/f1-testnet-records-2026-11-25/tx-112001505000003.json) | `uninit → uninit`; aborted; compute skipped `no_state`; inbound value and credit **1,000,000 nano (0.001 TON)**; incoming `bounce=true, bounced=false`; bounce phase `ok`; one outgoing message with `bounced=true`, value933,333 nano | **Not non-credit.** It received positive value and emitted a bounce. Outgoing refund/net balance must not be substituted for incoming value. Keep blocked |
| [112003666000001](references/f1-testnet-records-2026-11-25/tx-112003666000001.json) | `uninit → active`; not aborted/destroyed; successful compute/action; `credit_ph` omitted by documented `omitempty` mapping; nullable internal-header fields; **non-null import_fee="0" and hash_norm**; decoded WalletV5 external signed request, StateInit present; one outgoing0.1TON message | **Narrow external-in candidate**, subject to the complete predicate/source mapping below. It is not an established inbound bounce return |
| [112006266000003](references/f1-testnet-records-2026-11-25/tx-112006266000003.json) | Successful positive incoming **100,000,000 nano (0.1 TON)** from the supplied customer address; matching credit, supported plain-comment shape | Existing positive-payment control remains unchanged. Accepted normalization is not an allocation or settlement claim; no Till database exists |

The bounced aborted record changes the reported wallet balance from2,000,000,000 to1,999,999,999 nano, while still reporting1,000,000 nano of incoming credit. This is direct genuine evidence for the contract's warning that a zero/negligible net balance change cannot establish zero incoming value.

The external request also has real financial effects: it sends0.1TON and pays fees from existing wallet funds. **Non-credit means no new incoming payment value, not “nothing financial happened” or permission to discard evidence.** Its raw outgoing actions/value remain in the immutable audit record.

## 3. Verified semantic basis and limits

### TON schema and execution phases

The [pinned TON TL-B schema](https://github.com/ton-blockchain/ton/blob/63fd327887587545c0a8a8a61fb4a4d20ffd1684/crypto/block/block.tlb) defines:

- `int_msg_info$0` with an incoming `CurrencyCollection value` and bounce/bounced flags.
- `ext_in_msg_info$10` with external source, internal destination and import fee, **without an attached currency value field**.
- Ordinary transaction credit, compute, action, aborted and bounce data as separate fields/phases. An aborted flag is not proof that credit was zero.

The [official phase documentation](https://docs.ton.org/llms/foundations/phases/content.md) defines credit as the amount credited from the incoming message, describes `no_state` compute skipping, and describes bounce generation separately. It also distinguishes a bounced return (`bounced` set) from the original message's request to bounce (`bounce` set). These explain why neither positive aborted fixture can be silently disregarded.

The [official external-message definition](https://docs.ton.org/llms/foundations/messages/external-in/content.md) establishes why a **positively identified external-in envelope** has no attached native coins. This does not permit interpreting an unknown/missing internal value as zero. Known optional phase absence must use the exact independently verified serialization mapping described below; a generic missing-field fallback is forbidden.

### Positive provider mapping beyond null fields

In the [pinned Toncenter parser](https://github.com/toncenter/ton-indexer/blob/574cedc0cf14d0034617ce9961793305aabba2f6/ton-index-worker/tondb-scanner/src/DataParser.cpp), `ParseQuery::parse_message` switches on the decoded `CommonMsgInfo` constructor. Only its `ext_in_msg_info` branch emits `import_fee` and the normalized external-message `hash_norm`; the internal branch instead sets value/currencies, sender, creation fields and bounce flags. The same file's `ext_in_msg_get_normalized_hash` explicitly requires the external-in constructor. Its ordinary-transaction parser reads credit/bounce only when their TL-B `Maybe` tag is present; the API description model uses `omitempty` for those pointers, so the genuine row omits both keys rather than returning JSON null. The [API message model](https://github.com/toncenter/ton-indexer/blob/574cedc0cf14d0034617ce9961793305aabba2f6/ton-index-go/index/models/blockchain.go) preserves those nullable/provider fields.

Thus the genuine fixture's non-null `import_fee`, `hash_norm`, known destination, successful phase shape and external signed body provide corroboration **independent of merely observing source/value null**. This is provider-supplied semantic evidence checked against primary parser source, not evidence from an independent provider or a full-envelope proof. The deployed endpoint's exact software build is not advertised/attested here; any changed/incomplete mapping must block. A release must explicitly approve the cited mapping/trust assumption, or defer the profile pending independently decoded envelope evidence.

### WalletV5R1 and why opcode alone is unsafe

The [WalletV5 schema](https://github.com/ton-blockchain/wallet-contract-v5/blob/ff2a9cdb5abe3efdba1e773e4d03a53dea1550b1/types.tlb) identifies `0x7369676e` as `w5_external_signed_request`. The [official compiled artifact](https://github.com/ton-blockchain/wallet-contract-v5/blob/ff2a9cdb5abe3efdba1e773e4d03a53dea1550b1/build/wallet_v5.compiled.json) publishes code hash `IINLe3KxEhR+Gy+0V7hOdNGjDwT3N9T2KmaOlVLSty8=`, matching the genuine after-state. The supplied StateInit hash also matches the receiver account hash; this comparison uses provider fields and does not claim an independent BOC rehash.

The [WalletV5 implementation](https://github.com/ton-blockchain/wallet-contract-v5/blob/ff2a9cdb5abe3efdba1e773e4d03a53dea1550b1/contracts/wallet_v5.fc) makes a crucial distinction: its internal handler can simply accept coins when a body does not match internal control opcodes. Consequently an **internal positive-value transfer carrying a `sign`/external-looking body must never qualify**. Outer-envelope evidence, absence of credit, known phases and all profile predicates are mandatory; an opcode or decoded body label alone is insufficient.

## 4. Proposed profile specification

Profile ID/version: **`wallet_v5r1_external_activation_no_credit`, version1**. Reason: `wallet_v5r1_external_activation_no_credit`. This is a new profile, not release of the broad deferred `external_in_no_credit.v1` candidate.

All conditions are conjunctive; missing required keys, conflicting values, unfamiliar relevant semantics or failed proof blocks. No transaction hash whitelist or operator override is proposed.

1. **Existing recovery boundary:** configured fixed testnet provider, canonical receiving account, finalized/non-emulated ordinary transaction, valid hash/LT/predecessor and complete continuous window. Existing ledger/journal identity/fact-conflict checks still apply before any disposition or checkpoint change.
2. **Successful known transaction:** `aborted=false`, `destroyed=false`, transaction bounce phase omitted only in the approved Toncenter `omitempty` representation of an absent TL-B optional phase; compute not skipped and successful with exit0; action successful/valid with no-funds false, result0, no skipped/special actions, exactly one created ordinary message. Unsupported phases or currencies block. This profile does not cover either aborted fixture.
3. **Positively identified external-in provider envelope:** required keys are present; canonical destination matches the receiver; `import_fee` is explicit exact decimal string `"0"`; `hash` and `hash_norm` are valid256-bit message hashes. `source`, `value`, value-extra-currencies and internal-only flag/creation/fee fields have the documented external-in null representation. Require the approved constructor-specific Toncenter mapping and all corroborating fields; nulls alone never establish type or zero. A reported internal type, any positive/ambiguous value/credit, contradictory internal header or incomplete mapping blocks.
4. **Known absence of incoming credit:** in this genuine shape, `credit_ph` is **absent**, not JSON null or a reported zero. The pinned parser handles the absent TL-B `Maybe` and the API model omits its nil pointer via `omitempty`. V1 must recognize only that explicitly approved representation, after condition3 independently establishes the external-in envelope. Only then may the assessment derive `incoming_value_nano="0"`. A present credit phase, undocumented alternative representation or missing constructor proof blocks. Never use `value or 0`, treat a missing credit key by itself as proof, subtract outgoing value, or infer zero from balances.
5. **Observed WalletV5R1 activation family only:** account before-state `uninit`, after-state `active`; after-code hash matches the cited official artifact; StateInit is present with account-matching hash. Body opcode is `0x7369676e`, decoded type is `w5_external_signed_request`, known testnet workchain0 wallet ID2147483645, initial sequence0, well-formed512-bit signature representation and supported signed-request structure. Validate historical `valid_until` against chain time, not the current review/replay wall clock. Do not claim signature/BOC verification unless actually implemented with reviewed decoding. Different state transitions, wallet versions, IDs or body variants remain outside v1.
6. **Understand the observed action set:** exactly one signed `action_send_msg`, mode3, no extension actions; one matching outgoing native internal message from this receiver, exact positive amount, valid recipient, no extra currencies/bounce, and a supported plain text body. Compare the declared signed action with the actual outgoing message's recipient/value/flags. No modes64/128, arbitrary cell payloads, extra actions, plugins, token messages or unknown semantics are admitted by v1. Do not hardcode the observed recipient/amount to create an identity-specific exemption.
7. **Disposition and immutability:** retain full canonical row, stable reason, constructor-mapping evidence, profile/source/fixture/validator versions, raw nulls, exact mapped phase-key omissions and the derived zero proof. Insert only `verified_non_credit`, never a payment row or allocation. Commit only with the entire verified batch under M6B; all other unsupported rows still stop that batch.

This interprets the already-approved external-in candidate using explicit semantic evidence; it does not amend the zero-incoming-value invariant. Existing general wording excluding outgoing-only classification is retained: no record qualifies merely because it has outgoing messages. This one qualifies, if approved, because its incoming envelope is positively established to contain no native value. Unknown or actual incoming bounced value is not covered.

## 5. Implementation/release impacts to review before coding

No code changes are made now. If implementation is authorized:

- Correct misleading diagnostics: `bounced is not False` currently conflates null/inapplicable flags with true. A real `bounced=true` internal return must remain distinct from unknown or typed-external header data; changing the message must not itself make a record accepted.
- The existing `assess_row` only considers non-credit profiles after the positive normalizer returns `non_credit_candidate`. This genuine external row currently returns `unsupported` earlier. A reviewed dispatch change is needed so the independently complete new profile can evaluate its explicitly typed external family; **never** weaken the positive validator or add a generic unsupported→non-credit path.
- Add a versioned semantic evidence projection covering every new material fact (external markers, StateInit/code hash, wallet/body/action fields) and include it in contradiction checking. Existing generic projections do not cover all of them. Preserve old evidence/profiles and explicitly review migration/version compatibility if needed; do not rewrite immutable schema metadata or silently reinterpret v1 artifacts.
- Freeze source/fixture digests and full validator dependency digest; descriptor/profile-version changes require a reviewed release. Prove same-version provenance mismatch refuses reuse, including restart.
- Keep production registry unchanged until the named profile, complete acceptance results and release scope have explicit user approval. The proposal/captured fixture alone is not an enabled production capability.

## 6. Required tests

1. **Genuine acceptance isolation:** candidate passes only LT112003666000001 under an explicitly supplied candidate registry; production default still blocks until release approval. Both genuine aborted positives continue to block, and the0.1TON positive control stays on the existing payment path.
2. **Field-by-field denial:** remove/mutate every required constructor marker and explicit-null header field; add a credit/bounce phase or change its mapped omission representation; mutate hash, account/network/finality, code hash, state transition, StateInit, wallet ID/sequence, opcode/body/action and currency field. Missing/ambiguous/conflicting data must block.
3. **Adversarial envelope:** positive internal message with identical external-looking opcode/body; false/missing/null versus true bounced flags; fake normalized hash/unsupported mapping; positive credit with external-looking metadata; actual positive bounce return. None may become non-credit.
4. **Known payload boundaries:** extra/extension/plugin actions, unsupported modes, failed compute/action, exotic/token/currency messages and inconsistent declared versus actual outgoing value/recipient block. Existing M6B atomicity/dedup tests are not replaced by a simple parser test.
5. **Replay/recovery:** real durable SQLite test for positive→external-no-credit→positive, close/reopen, repeated polls and crash-after-commit-before-broadcast: one disposition per identity, exactly-once allocation, no phantom sale. Include the two aborted positives in the same captured window and assert **whole batch rollback/checkpoint unchanged**.
6. **Durable conflicts:** mutate a retained material external/profile fact after blocked assessment or after commitment; retain both variants, latch integrity error and never overwrite/reclassify. Include fields newly added to the versioned semantic projection.
7. **Continuity/cancellation/migration:** omit an interior row, mismatch a predecessor/anchor, use stale expected checkpoint or stop/deadline mid-assessment/commit. Preserve the existing boundary. Test every required additive evidence-version transition without altering legacy money history.
8. **Regression/release evidence:** complete backend/frontend/probe suites, typecheck/build/pack at the proposed integration SHA; source/fixture/predicate matrix and explicit defaults/registry inspection. No live fixture replay may instantiate the deployed engine or advance its checkpoint.

Preparation validation passed: all four fixture digests, reconstruction of the original captured-window digest, existing continuity checks, current1/3 classification counts, exact phase-key omission/source-marker facts, wallet code/StateInit-hash comparisons and local documentation links. These are offline evidence checks, not implementation acceptance tests or processing against a live database. Application/profile/deployment files are unchanged.

## 7. Requested decision and deployment status

Approve only the proposed external-activation profile specification for a subsequent implementation/test task, explicitly accepting the pinned Toncenter semantic mapping within the existing provider-trust boundary, **or** defer it until independent full-envelope evidence is available. This document does not request approval to classify positive aborted/bounced receipts as non-credit, broaden money semantics, provision a database, register a webhook or resume a transfer rehearsal.

The two positive aborted records would require a separate positive-value accounting/acceptance proposal if they must be reconciled. That is outside this non-credit proposal. Pre-provisioning historical treatment remains the existing separately approved initial-boundary policy; a decision about that boundary must be made openly after this review, never by deleting/resetting a database or quietly skipping records. No provisioning action is authorized here.
