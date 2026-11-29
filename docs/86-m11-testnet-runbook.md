# 86. M11 testnet runbook: deployment, rollback, merchant onboarding, controlled live acceptance

**Status:** NOT EXECUTED. This runbook is a plan for a later stage that needs **Johaan's explicit approval**.
- Nothing here has been run against the live M7D deployment (`9ba6bda`), its database, Toncenter, Telegram, the webhook or any wallet.
- All M11 evidence so far is offline: temporary SQLite files, synthetic testnet chains and injected transports (docs/85).

**Code:** the reviewed M11 application commit (docs/85 §1). The operator commands below are `python -m app.live …` from `backend/`, with a public settings JSON (`--config`, no secrets) and secret *files* only. The full help is `python -m app.live --help`.

## 0. Rules that never change

- **Testnet only.** No mainnet. Till never signs, sends or holds funds.
- **Only receiving addresses.** Till accepts a receiving address (`0:<64 hex>` or the friendly form) and never a seed phrase or private key; secret-like input is refused before any service call.
- **No public registration.** There is no HTTP registration path in testnet mode. Merchants are added **only** by the operator (§3).
- **Explicit charges.** Every charge is still Prepare → confirm card (Discard focused) → Down → Send on the glasses. Voice only proposes.
- **No paid AI.** Live voice stays off (`--enable-live-voice` is not used in this runbook). The US$5 cap is unchanged.

## 1. Current production state (read-only facts)

| Item | Value |
|---|---|
| Live deployment | M7D `9ba6bdabd4da5c1ee0633b92f6061b544b7fa349`, single merchant |
| Its database | **schema v5** (M7D predates the M9 v6 merchant layer) |
| M11 database | schema **v6** (unchanged from M9; M11 adds no schema layer; see docs/85 §4) |

## 2. Upgrade procedure (future, approval required)

1. **Freeze.** Announce a window. Confirm no order is awaiting payment (or accept that open orders resume after restart; the watcher checkpoint preserves them).
2. **Stop** the M7D service (and anything else that opens the database).
3. **Back up** with SQLite's backup API, not a plain copy: `sqlite3 till.db ".backup 'till.db.v5-backup'"`.
4. **Verify the backup**, following docs/73 §3 steps 3–4:
   - `PRAGMA integrity_check` returns `ok`;
   - `PRAGMA user_version` returns `5`;
   - the merchant ledger digest equals the live file's.
5. **Migrate v5 → v6** with the M11 binary: `python -m app.cli migrate --backup-verified --database till.db`. It must print the before and after ledger digests marked `(identical)`; any difference aborts and leaves v5.
6. **Compare:** `python -m app.live backup-check --config C --backup till.db.v5-backup`.
   - The migration itself is expected to differ in schema. Use this check **before any new activity**, to establish the baseline, and again **before any rollback** (§5).
   - Exit codes: `0` equivalent, `3` the backup lacks post-backup history (a restore would discard it), `2` refused (wrong database, damaged, unknown version).
7. **Start** the M11 binary: `serve` with the existing secret files.
8. **Diagnose:** `python -m app.live diagnose --config C`. Then confirm `/health` reports `mode: testnet-demo`, `simulation: false`.
9. **Seller 1:**
   - `python -m app.live merchants --config C` lists seller 1 with its audit state: `audited`, or `legacy-unattested` for a pre-M6D boundary.
   - Issue its console key: `python -m app.live merchant-key --config C --merchant 1 --key-file /secure/new/m1.key`. The file is new, mode 0600, and written durably before the hash is committed.

## 3. Onboarding a testnet merchant (operator only)

Inputs from the merchant:
- the display name;
- an IANA time zone, e.g. `Europe/London`;
- the **testnet receiving address** of a wallet the merchant controls.

**Never ask for, accept or store a seed phrase or private key.**

1. **Plan** (read-only: the database is opened read-only, and the new receiver is read once at a paced rate):

   ```
   python -m app.live merchant-plan --config C --authorize-live-services \
     --name "Noor Bakery" --wallet 0:<64 hex> --timezone Europe/London
   ```

   It prints a disclosure of the receiver's current head and the exact value `--confirm-merchant <head_lt|empty>:<approval_digest>`.
   - It refuses a duplicate wallet, an invalid name, time zone or wallet, and any secret-like input.
2. **Review** the disclosure with the merchant: the address must be exactly theirs.
3. **Provision** with the identical name, wallet and time zone:

   ```
   python -m app.live merchant-provision --config C --authorize-live-services \
     --name "Noor Bakery" --wallet 0:<64 hex> --timezone Europe/London \
     --confirm-merchant <value printed by merchant-plan> --key-file /secure/new/mN.key
   ```

   - It recaptures the receiver and refuses any difference (a stale or edited approval, or a moved head).
   - The merchant, its immutable audited boundary, its checkpoint and its console key are committed in **one** transaction.
   - Any failure leaves every row untouched and no key file.
4. **List:** `python -m app.live merchants --config C` shows the new merchant as `audited`, with its `m_…` Telegram payload.
5. **Hand over**, privately:
   - the console key file;
   - the Telegram link `https://t.me/<bot>?start=m_<slug>`.

   The merchant opens the companion, chooses **I have a merchant key**, then **Pair this device** (or `python -m app.live pair --config C --merchant N`).
6. **Customers** open the merchant's link in Telegram. Each membership is per merchant: one Telegram person can belong to several merchants, with separate orders and totals.

**Local-only controls:** `suspend` / `activate --merchant N` (deny everywhere, or restore), `revoke --merchant N` (end sessions), `merchant-key --merchant N` (rotate; the old key stops working).

## 4. Controlled live acceptance checklist (future, approval required)

Run with **two** operator-provisioned merchants, A (seller 1) and B, and small testnet amounts the merchants control. Do it in a supervised window. Record the order codes and transaction hashes, never keys.

| ID | Check | Pass criterion |
|---|---|---|
| L-1 | `/health` | `mode: testnet-demo`, `simulation: false` |
| L-2 | Companion for A and B | Shows TESTNET (not SIMULATION); no Create account, no mock controls, even with `?preview=1` |
| L-3 | Telegram `/start m_<slug-B>` from a fresh test account | Customer joins **B only**; A's roster unchanged |
| L-4 | A: voice or list charge → confirm card (Discard focused) → Down → Send | One order; Telegram request names **A** and A's receiver |
| L-5 | Pay A's order from a testnet wallet (A's receiver, exact comment) | Lens PAID for A; receipt to the customer's chat; B unaffected |
| L-6 | Send a transfer to **B's** receiver carrying **A's** code | Never credits A; B records `unknown_code` (needs attention) |
| L-7 | Partial payment, then a top-up on B | Underpaid → paid, both receipts attributed to B |
| L-8 | Restart the service mid-test | No double credit; checkpoints resume; totals unchanged |
| L-9 | Ask Till "How much did I make today?" on A and on B | Each reports only its own total |
| L-10 | Suspend B, then activate B | B's sessions are refused while suspended; A is unaffected |
| L-11 | `backup-check` against the pre-test backup | Exit 3, listing exactly the new post-backup rows (expected) |

**Abort criteria:** any cross-merchant credit, any receipt to the wrong chat, any mock control in testnet, or a watcher integrity fault. Stop the service and follow §5.

## 5. Rollback

1. **Stop** the M11 service.
2. `python -m app.live backup-check --config C --backup till.db.v5-backup`. Read the post-backup differences: **a restore discards them**. Record any real testnet payments received after the backup before deciding.
3. **Restore:** delete `till.db`, `till.db-wal`, `till.db-shm`; copy the verified v5 backup to `till.db`.
4. **Start the M7D binary** (`9ba6bda`). It refuses v6, so it can only run against the restored v5 file.
5. Never "downgrade" by dropping v6 tables. Never discard post-backup payments silently. Reconcile them manually from the chain if any exist.

## 6. Known limitations (before going live)

- **Polling** is serial across receivers, with about 1.5 s between reads. More than about 3 merchants may approach the watcher staleness limit. This is not measured live.
- **Approval record.** The merchant approval binding is enforced at commit, but the approval is not stored as its own audit row (that would need a v7 layer). The boundary's acknowledged plan digest is stored and immutable.
- **Printed keys.** A key shown on screen instead of written with `--key-file` is printed after commit. If it is lost, rotate it with `merchant-key`.
- **Integrity faults are global.** One integrity fault blocks all merchants (fail-safe); a provider outage blocks only its merchant.
- **Not verified live:** Toncenter multi-receiver polling, Telegram delivery for merchant B, and the M7D v5 production migration.
