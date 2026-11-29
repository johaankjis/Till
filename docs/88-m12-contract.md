# 88. M12 contract: operational readiness and glasses UX polish

**Owner:** manager (Claude Opus 5.5). Workers change it only through the manager.

**Base:** `m12/integration` starts at the M11 kit commit `9c263bf` (application `7726711`, accepted on the Mac, docs/87). Workers branch from the commit that adds this contract.

**Offline only:**
- temporary SQLite files, synthetic testnet chains and injected transports;
- no live Toncenter or Telegram, no transfers, no paid AI, no production database, no deployment;
- M7D `9ba6bda` untouched;
- physical G2 microphone stays disabled; animations OFF by default.

## 1. Invariants (unchanged from M9–M11)

- Noncustodial, testnet only.
- Identity comes from credentials on every operation; merchant isolation holds.
- Prepare → confirm card (Discard focused) → Down → Send. Voice only proposes.
- Order codes are never reused.
- The payment ledger is immutable.
- Expired and cancelled orders are **never reopened**.
- Duplicate protection: one ledger row per `(network, receiving_account, tx_hash)` and per `tx_lt`.
- **Sales totals** (`today`, Ask Till) count paid orders' **requested** `amount_nano` only. Late, after-paid and excess amounts never enter sales totals.
- M11 mode gating is unchanged:
  - mock actions and registration only in verified simulation;
  - developer controls only with `?preview=1` and verified simulation;
  - unknown mode fails closed;
  - the backend refuses `/demo/*` and registration in testnet mode.
- Existing passing tests are never weakened or deleted. The one narrow exception is §3.A.

## 2. Shared interface (frozen by this contract)

### 2.1 `order_detail` gains an optional `exceptions` object (backend serializes, frontend decodes)

The existing WS reply `{"type": "order_detail", "order": …, "reconciliation": …}` is unchanged. The backend **adds**:

```json
"exceptions": {
  "requested_nano": "4000000000",
  "applied_nano": "5000000000",
  "extra_nano": "1000000000",
  "late_nano": "0",
  "late_count": 0,
  "after_paid_nano": "0",
  "after_paid_count": 0,
  "payments": [
    {"kind": "allocated", "amount_nano": "5000000000", "chain_time": "2026-11-28T10:00:00Z",
     "observed_at": "2026-11-28T10:00:05Z", "tx_ref": "a1b2c3d4"}
  ],
  "truncated": false
}
```

**Field semantics:**

| Field | Meaning |
|---|---|
| `requested_nano` | The order's `amount_nano` |
| `applied_nano` | The sum of ledger rows **allocated** to this order (equals the order's `received_nano`) |
| `extra_nano` | The order's `extra_nano` (overpayment above the requested amount) |
| `late_nano`, `late_count` | Sum and count of ledger rows with `referenced_code = code` and `classification = 'late'` (arrived after expiry or cancellation; never allocated) |
| `after_paid_nano`, `after_paid_count` | The same for `after_paid` (arrived after the order was already paid) |
| `payments` | Every ledger row with `referenced_code = code` and classification in `allocated` / `late` / `after_paid`, oldest first by `(chain_time, tx_lt)`, at most 20, with `truncated = true` if more exist. `tx_ref` is the last 8 characters of the transaction hash (display only). No receiver address, comment, chat id or customer identity beyond what the order already carries. |

- All amounts are decimal strings; counts are integers.
- Merchant scoping follows `order_detail` (another merchant's code still returns not-found).
- `order_detail` stays read-only. Calling it must never change an order's status, beyond the existing `_expire_due` behaviour.
- **Back-compat:** the frontend treats `exceptions` as optional. Older servers omit it; the client then shows the M11 detail.
- **No new capability string:** existing tests pin the capability list.

### 2.2 Nothing else on the wire changes

These stay exactly as in M11:
- snapshot fields and capabilities;
- `/health` and `/seller/readiness` shapes;
- `orders_page`;
- the voice and Ask Till frames.

## 3. Backend worker (claudeAgent / `claude-opus-5-5`, branch `m12/backend`)

### A. Provisioning audit (persistent)

- Every operator provisioning outcome is recorded in an **append-only audit record**:
  - `provision-plan`/`provision` (first merchant);
  - `merchant-plan`/`merchant-provision`;
  - `merchant-key` rotation;
  - `suspend`/`activate`.
- Each record holds:
  - merchant id;
  - action;
  - receiving wallet (public address);
  - verification result (`audited` / `legacy_unattested` / `refused:<reason>`);
  - the bound approval or plan digest and head;
  - timestamp;
  - **configuration provenance**: config file SHA-256, network, app commit if known, operator flag set.
- **Never** record secrets, keys, tokens or key hashes.
- **Same transaction as the change.** A successful provisioning's audit row commits together with the change. A refused attempt is recorded only where a database write is otherwise safe; document the choice.
- **Schema.** This needs a persistent table, so a **v7 layer** is authorised through the existing versioned, verified, atomic migration mechanism, with a ledger-preservation digest. Old binaries must refuse v7.
- **Narrow test exception:** existing tests that pin the *current schema version number or schema object list* may be updated **mechanically**: the version number and the expected object list only. Each edited file and line must be listed in the report. No assertion may be removed or weakened. Any other edit to an existing test is forbidden.
- If a design meets A **without** a schema change and with equal integrity (transactional, immutable, verified), prefer it and explain why.

### B. Startup and watcher readiness

- An unverified receiving wallet is never ready for charging or credential issuance: poll, charge, `pair`, `merchant-key` and readiness (M11 F-1).
- **Startup:** `diagnose` and `serve` print a per-merchant readiness table: audit state, watcher eligibility, checkpoint present. Exit codes are unchanged for existing commands.
- **Watcher scaling:** add an offline benchmark (a script or test) with synthetic multi-account chains for **1, 3, 5 and 10 merchants**, including one deliberately slow or failing provider. Report the poll-cycle duration and the per-merchant staleness.
- **Prevent starvation:** one slow provider must not delay the others beyond a bounded amount, for example a per-merchant time budget, round-robin and continuation. Per-merchant checkpoints stay independent.
- Keep the 1.5 s pacing or its equivalent for real providers. Never exceed provider rate limits.

### C. Late-payment correctness

**Investigate observation 3 (docs/87 §2).** Prove offline, with synthetic events:
- **repeated deliveries** of one payment (same `tx_hash`/`tx_lt`), via replay, restart, re-polling or a duplicated mock submission, give **one** ledger row;
- **distinct** payments to the same expired order (different identities) give **separate** late rows.

**Determine the cause of three records.** Is the developer LATE button creating a new synthetic transfer per click, or is something else happening? Report the cause.

**Preserve:**
- the expired state;
- `today` and Ask Till totals unchanged by late, after-paid and excess amounts;
- Ask Till answers that do not count late payments as sales.

**Implement** `exceptions` exactly as §2.1, with tests.

### D. Migration and rollback rehearsal (synthetic copies only)

Each of these upgrade paths must preserve the ledger digest and every pre-existing row:
- populated M10/M11 v6 → v7;
- pre-M9 v5 → v6 → v7, through the supported `migrate` path(s).

Rollback is a restore of the verified backup, run with the matching older binary:
- the M11 binary (`7726711`) must refuse v7;
- the v6 backup must restore exactly.

`backup-check` must cover v7.

**Ownership:**
- `backend/app/` recursively;
- new `backend/tests/test_m12*.py`;
- new benchmark script(s) under `backend/tools/` or `backend/app/`;
- the §3.A mechanical version-pin edits to the listed existing backend tests only.

## 4. Frontend worker (opencode / `openrouter/z-ai/glm-5.3`, branch `m12/frontend`)

### A. Glasses expiration notification

When an order that this session saw as **open** (pending or underpaid) becomes `expired`, briefly show this on the lens:

```
ORDER EXPIRED
1 GRAM | @bob
Payment not received
```

The middle line uses the order's real amount and customer, within lens budgets. Then return automatically to the appropriate screen.

**Rules:**
- **Never interrupts:**
  - the confirm card or cancel card;
  - listening, thinking or any Ask Till voice phase;
  - New Charge editing.

  In those cases it is **deferred** until the merchant is idle, or dropped if it has become stale.
- **Once per order code per session.** It does not repeat on snapshots or reconnects.
- **Several expiries** queue predictably: oldest first, each shown once, or collapsed into `N ORDERS EXPIRED`. Document the choice.
- **Timing:** a fixed display period, then return. A Tap dismisses it early. Respect reduced motion (no animation is needed).
- **Frozen behaviour:**
  - row IDs, focus and commands;
  - every gesture outside the notice;
  - Prepare → Confirm → Send;
  - Discard default;
  - double-tap exit.

  The notice adds no command.
- The companion mirror shows the same lens text.

### B. Transaction exception details (companion detail panel; lens order detail where it fits)

Distinct, merchant-facing copy for:
- normal settlement;
- partial payment (`underpaid`, the remaining amount);
- excess (requested, applied, extra);
- expired with late payments (count and total, "The order stays expired");
- payments needing attention.

Keep **requested**, **applied** and exception amounts visually distinct. **Never imply an automatic refund.** Use neutral copy, for example "Handle any refund outside Till".

Show the `payments` list (kind, amount, time, `tx_ref`). Without `exceptions` (an older server), keep the M11 detail.

Replace the misleading "Standard settlement" on an order whose late or after-paid count is greater than 0.

### C. Ask Till and navigation polish

- Investigate observation 4: there must be no blank or redundant answer pages, and short answers stay on one page.
- Fix clipped navigation labels at intermediate widths, about 640–1100 px.
- Keep the companion and simulated glasses readable at 390, 768, 1024, 1280 and 1440 px.

### D. Preserve M11 gating

Exactly as §1. Nothing in M12 adds a mock action or a registration path outside verified simulation with `?preview=1`.

**Ownership:**
- `g2-app/src/` recursively, including `types.ts` for the §2.1 decoding;
- `g2-app/index.html`;
- new `g2-app/tests/m12*.test.ts`.

No existing test may be edited.

## 5. Manager

- Owns `docs/`, `FILE_OWNERSHIP.md`, the external kit (`sim.sh`, `M12.md`, `SHA256SUMS`, bundle), integration and acceptance.
- Integrates backend before frontend. Audits every commit's file list.
- Runs:
  - full suites with the real local backend enabled;
  - typecheck and build;
  - migration, restore and benchmark rehearsals;
  - an M11 wire cross-check (simulation and testnet mode).
- Commissions a read-only Argon review of the exact integrated SHA.
- Routes findings to the original owner and has every fix re-reviewed.

## 6. Acceptance (docs/89 report)

- Explicit expiry notification.
- Correct late-payment details without reopening orders.
- Synthetic duplicate and replay checks, and the observation 3 cause.
- Accurate totals after exceptional payments.
- Persistent provisioning audit.
- Watcher scaling measurements (1, 3, 5, 10).
- Startup readiness validation.
- Migration and restore rehearsal.
- No M11 regression.
- Independent review of the exact final application SHA.
