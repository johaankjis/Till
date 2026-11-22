# TON testnet inspection probe

This Milestone 1 probe reads a bounded public testnet account window, checks hash/LT continuity, and reports transaction evidence. Its acceptance label describes a narrow incoming transfer shape. Order lookup, allocation, and durable checkpoint handling belong to Till's application.

## Evidence

All sources and observations below were retrieved on 2026-11-22. TON docs were inspected at repository commit `c7c28e61891403bb73ccfc7c8cc9e05e725e4e41`. Toncenter's live Swagger reported spec version `1.2.6` and HTTP header `x-api-version: 1.3.0`. The same header was observed on a bounded transaction GET. Deployment commit is unknown. The retrieved Swagger SHA-256 is `eadbe5574b47b7f210411101d370b651585a29045ca09282006ac744044257d5`.

| Finding | Status and method | Exact source |
|---|---|---|
| TON documents `ton://transfer/<ADDRESS>?amount=<AMOUNT>&text=<TEXT>` and 1 GRAM = 1,000,000,000 nanograms. The friendly address uses a test-only bit and CRC16. | source-inspected, pinned Markdown | [Deep links](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/onboarding/wallet-apps/deep-links.mdx), [Address formats](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/foundations/addresses/formats.mdx) |
| Tonkeeper parses a transfer path, takes `amount` and converts `text` to a comment cell. HTTPS remains a handoff candidate. | source-inspected, Tonkeeper source commit `207dfa68dae267f1f05299785d7599075a387ea8` | [Transfer parsing source](https://github.com/tonkeeper/tonkeeper-web/blob/207dfa68dae267f1f05299785d7599075a387ea8/packages/core/src/service/deeplinkingService.ts#L598) |
| Both generated link strings carry the full example code and exact integer nano. Mainnet-friendly, raw and invalid-checksum addresses are rejected for link generation. | offline/mock-tested, Python 3.11.2 URL and validation assertions against the contracts above | [Deep links](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/onboarding/wallet-apps/deep-links.mdx), [Address formats](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/foundations/addresses/formats.mdx) |
| Transaction pagination supports account, descending LT and inclusive `end_lt`. Credit, compute, action and bounce are distinct phases. | source-inspected, live Swagger 1.2.6 and pinned TON Markdown | [Testnet Swagger](https://testnet.toncenter.com/api/v3/doc.json), [Ordinary transactions](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/foundations/messages/ordinary-tx.mdx), [Phases](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/foundations/phases.mdx) |
| Anonymous GET retrieved and verified 40 contiguous records across two pages for the public testnet account in Acton's docs. | live-tested, two account-filtered GETs with 20 records each, v3 header 1.3.0 and Acton commit `484f08cb11f57ff20fc5c10c75b0aefcbb6b8599` | [Public account source](https://github.com/ton-blockchain/acton/blob/484f08cb11f57ff20fc5c10c75b0aefcbb6b8599/docs/content/docs/wallets.mdx), [Bounded head query](https://testnet.toncenter.com/api/v3/transactions?account=0%3Af7e97472d4849f481f339a5490281b1ae5b99e8b1016c03eaf51484e5d7babf1&limit=20&sort=desc), [Second page from observed predecessor](https://testnet.toncenter.com/api/v3/transactions?account=0%3Af7e97472d4849f481f339a5490281b1ae5b99e8b1016c03eaf51484e5d7babf1&limit=20&sort=desc&end_lt=88205133000001) |
| Following one known outbound message from that documented account yielded a real receiving transaction with generic comment `Yes` and value `1050000000`. | live-tested, one account query limited to eight within explicit LT bounds, v3 header 1.3.0; exact request and observation time in fixture | [Testnet transaction](https://testnet.tonviewer.com/transaction/dbb6139cef07c645ca3ceb523e683c2779995a7172a8fea040ee26b4662849d0), [Toncenter bounded query](https://testnet.toncenter.com/api/v3/transactions?account=0%3A742f4cc68694d486bdde79566275a4cffd8a6bbefdfba7482168a4ac3fab3ba2&limit=8&sort=desc&end_lt=100382666000007&start_lt=100381424000001) |
| Full-code extraction, malformed acceptance, cross-page gaps and redirect refusal were exercised locally. The exact example `TILL-7F3K9Q2M6R8X` only appears as a payment comment in the synthetic fixture. | offline/mock-tested, Python 3.11.2, against Swagger 1.2.6 and observed fields | [Testnet Swagger](https://testnet.toncenter.com/api/v3/doc.json) |
| Genuine Till-coded receipt and Telegram/device wallet handoff are pending. | blocked at the authorized manual-wallet boundary; phone app build and version unknown | [Deep link format](https://github.com/ton-blockchain/docs/blob/c7c28e61891403bb73ccfc7c8cc9e05e725e4e41/content/onboarding/wallet-apps/deep-links.mdx) |

The live fixture is a selected raw-field excerpt. It retains public chain/account/message identifiers and the incoming comment cell. It omits outbound payloads, unrelated account states and the response address book. The synthetic fixture fabricates identifiers and has no serialized message cell. Running the fixture commands replays data offline. Live reads use the exact HTTPS testnet endpoint, with all redirects rejected before following a Location and no automatic retry. Logged output contains normalized observations only. No service latency claim was derived from tests.

## Fields and acceptance

| Normalized field or evidence | v3 raw input and interpretation |
|---|---|
| `network`, `receiving_account`, `in_msg_destination` | Network from the fixed HTTPS endpoint for live reads and provenance for fixtures. Compare canonical lowercase raw `account` and `in_msg.destination` using workchain and address bytes. |
| `tx_hash`, `tx_lt`, predecessor pair | `hash` and `prev_trans_hash` are base64 32-byte hashes converted to lowercase hex. `lt` and `prev_trans_lt` are unsigned decimal strings, compared numerically. Use the account transaction LT. `in_msg.created_lt` is message identity metadata. |
| `chain_time`, `observed_at` | `now` is transaction Unix seconds converted to UTC. Observation time is the probe clock at capture. |
| `amount_nano` | `in_msg.value`, exact decimal nano string or null when absent. Require positive value, internal source and matching destination, and `value_extra_currencies == {}` for the supported path. Gross incoming value can differ from wallet balance change due to fees and contract actions. |
| `comment`, `single_till_code` | The recipient record used `in_msg.message_content.decoded.@type = text_comment` and `decoded.comment`; its opcode was `0x00000000`. `message_content.body` is the serialized BOC. An embedded outbound decoder used `text` in a different nested shape. The probe accepts the observed inbound shape and leaves other decodes unresolved. Extract one complete token after trim and case normalization. |
| Ordinary/finalized | Require `description.type == ord`, `destroyed == false`, `finality == finalized` and `emulated == false` for this evidence profile. |
| Bounce and abort | Require `description.aborted == false`, `in_msg.bounced == false` and an absent/null `description.bounce`. `in_msg.bounce` is the sender's bounce-on-error flag. It was true on the live generic receipt, with `bounced=false`. |
| Credit, compute and action | Require full `description.credit_ph.credit`, executed successful `compute_ph` and an explicit successful, valid `action` without `no_funds`. The live receipt satisfies these and has onward actions, so the fixture establishes successful incoming value evidence only. |
| Unsupported | External/no-incoming transactions, nonordinary or incomplete records, skipped compute (including potentially credited uninitialized wallets), omitted or failed action, credit mismatch, bounce/abort, nonfinalized or emulated rows, extra currencies, binary/encrypted/unknown payloads and jetton opcodes fall outside this narrow profile. Resolve ambiguous cases before any production checkpoint advancement. The probe has no independent BOC decoder, balance proof, trace settlement policy or v2 fallback. |

Field mapping status is source-inspected against Swagger 1.2.6 and the pinned TON phase definitions, live-tested for positive field values on the generic fixture, and offline/mock-tested for the negative cases in the unit suite. An indexer report of finality is the evidence source here.

## Head and pagination

The 2026-11-22 live run captured head LT `100382666000007` at observation time `2026-11-22T06:28:42.568716Z`. Page one's last LT was `88937769000003`. Its predecessor `88205133000001` and hash `867a3dbd964d1a5a9ede90259ed616ec9aee8f48ea811f2a4c3ea9fcb0ff7c00` matched page two's first row. All 39 adjacent links matched both hash and LT. The last LT was `77199398000001`. This verifies the captured account window on v3. It leaves durable-checkpoint, changing-head, empty-account and full-history recovery scenarios unverified live. [Testnet Swagger](https://testnet.toncenter.com/api/v3/doc.json)

For a future caller, pin the initial head, request descending pages with inclusive `end_lt` equal to the prior tail's predecessor LT and verify the first record of each page against the known hash/LT. Mutable head plus offset can shift between requests. A short page is insufficient to prove the end of history. Verify the stored checkpoint pair or, for a provisioned empty checkpoint, verify the chain through the zero LT and zero hash predecessor before committing a batch. Treat missing links as a continuity error. The command caps each run at two pages of up to 20 rows and does not persist a checkpoint. [Testnet Swagger](https://testnet.toncenter.com/api/v3/doc.json), [Till payment contract at baseline](../../docs/05-payment-flow.md)

## Run

From this directory with Python 3.11.2, using only the standard library:

```sh
python3 -m unittest -v
python3 inspect_ton.py fixture fixtures/live-generic-comment.json
python3 inspect_ton.py fixture fixtures/synthetic-till-code.json
python3 inspect_ton.py live --pages 2
python3 inspect_ton.py link 0QD36XRy1ISfSB8zmlSQKBsa5bmeixAWwD6vUUhOXXur8ZLd 0.5 TILL-7F3K9Q2M6R8X
```

The link command only prints strings for inspection. The example uses a public documentation address. Real handoff requires a Till-owned canonical testnet receiver, a phone with Telegram and a wallet build selected in testnet mode, and verification that both candidate paths and any QR fallback prefill the receiver, current remainder and full comment. The wallet build's handling of the test-only flag must be checked on device. Any signed testnet transfer to capture genuine Till evidence requires a separately authorized operator test. Anonymous reads needed no credentials. A future 401/403 requires separately approved testnet API access before an authenticated run. Wallet steps, credentials and the genuine Till fixture remain blocked for this assignment.
