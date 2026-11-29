# 92. M13 controlled testnet launch: deployment and two-merchant live acceptance

**Status:** NOT EXECUTED. Every step needs **Johaan's explicit approval**. Approvals are separate: **(A)** deploy and migrate (steps 1–4), **(B)** live testnet payments for merchant A (steps 5–9), **(C)** onboard merchant B and repeat (steps 10–11). Stop at any `STOP:`/abort condition and send the log.

**Inputs:**
- the RC deployment package `/home/node/artifacts/till-m13-deploy/` (`deploy/m13`, built by `mkpkg.sh` for the reviewed RC; docs/93 §1);
- a root shell on ZimaOS;
- the Mac with the M12 kit's simulator (`npx evenhub-simulator`);
- two testnet wallets the operator controls (a **customer** wallet that pays, and merchant B's **receiving** wallet);
- small testnet amounts (≤ 1 GRAM per payment). **Never mainnet. Never a seed phrase or key in Till.**

Shell setup on ZimaOS for the operator commands below:

```sh
export TILL_ROOT=/DATA/AppData/till-demo
. "$TILL_ROOT/source/deploy/m6c/operator-functions.sh"
C=/run/till-config/testnet-public.json
```

## Steps

| # | Do (exact command) | Expect | Stop if |
|---|---|---|---|
| 1 | **Verified backup** (approval A). `cd /tmp/till-m13-staging && sha256sum -c SHA256SUMS && bash deploy.sh 1 2>&1 \| tee -a deploy.log`, then `bash deploy.sh 2 …` | `STAGE 1 PASS` (no open order, no pending Telegram update, tools present, webhook matches origin, tunnel PIDs recorded); `STAGE 2 PASS` (change list, gateway routes, both images built) | any `STOP:` |
| 2 | **Supervised migration.** `bash deploy.sh 3 2>&1 \| tee -a deploy.log` | backup SHA-256 equals the stopped file, `integrity ok`, `user_version 5`; `Schema v7 ready`, both digests `(identical)`; every v5 row byte-identical; readiness `1 active audited\|legacy_unattested eligible present`; `backup-check` exit 3 (migration tables only); RC started; `STAGE 3 PASS` | any other `backup-check` difference; seller 1 `unverified`; migrate error (the file stays v5: run `bash deploy.sh rollback`) |
| 3 | **Deploy the RC.** `bash deploy.sh 4 …`, `bash deploy.sh 5 …`, `bash deploy.sh 6 …` | `STAGE 4/5/6 PASS`: watcher healthy, totals unchanged, capabilities, audit page, unauthenticated `/merchant/me` → 401 through the public origin, `/merchants/register` and `/demo/*` not published, 120 s polling + one restart with ledger preserved | any `STOP:` → `bash deploy.sh rollback` |
| 4 | **Health.** `curl -s https://<origin>/health`; `till_readiness`; `bash deploy.sh status` | `mode: testnet-demo`, `simulation: false`; watcher healthy; merchant count 1, no WARNING | `simulation: true`; watcher unhealthy > 60 s |
| 5 | **Pair merchant A** (approval B). `bash deploy.sh key --issue-seller-1-console-key` (once; key file only, never printed). On the Mac: `npx evenhub-simulator 'https://<origin>/'` (no `?preview=1`); on ZimaOS `till_python -m app.live pair --config $C --merchant 1` → enter the 6-digit code | Companion shows **TESTNET**, merchant A's name; no Create account, no mock or developer controls; lens Home | SIMULATION shown; any mock control |
| 6 | **Payment request.** Lens: New Charge → customer (an onboarded test customer of A) → 0.1 GRAM → Prepare → confirm card (**Discard focused**) → Down → Send | One order `TILL-…` pending on the lens and companion | two orders; Send without the confirm card |
| 7 | **Telegram delivery.** The customer's Telegram chat | One message from `@TillPaymentsDemoBot`: `Pay 0.1 GRAM to <A>` + the code; the pay link names A's receiver | no message within 60 s; wrong merchant or receiver |
| 8 | **Operator pays** from the customer testnet wallet: exactly 0.1 GRAM to A's receiver with the exact order code as the comment (use the pay link) | Wallet shows the testnet transfer sent | any mainnet prompt: **cancel** |
| 9 | **Settlement and receipt.** Wait ≤ 2 min | Lens `[OK] PAID`; companion detail "Standard settlement", Requested = Applied 0.1; Telegram message edited to PAID; lens Home and companion Today include 0.1 GRAM, 1 paid | not paid after 5 min with the transfer visible on a testnet explorer; double credit; receipt to a wrong chat |
| 10 | **Merchant B** (approval C). **B's receiving wallet must already be active (deployed: it has sent at least one transaction; Toncenter `walletStates` status `active`).** Till verifies only credits to a deployed wallet; a credit to a never-used or `uninit` address is an unsupported record that blocks that merchant permanently (docs/94 §10). Never fund or "activate" a receiver after provisioning it. Follow `deploy/m13/README.md` "Onboarding merchant B": `merchant-plan` → review the disclosure (address exactly B's) → `merchant-provision` → `till_audit --merchant 2` (one record) → `till_merchants` (B `audited`). Customer opens `https://t.me/<bot>?start=m_<slug-B>`. Pair B in a second simulator window; repeat steps 6–9 for B with 0.1 GRAM to **B's** receiver | B: one order, one Telegram request naming B, PAID, receipt in the customer's chat; `status` merchant count 2 | B shows `unverified`; any refusal not explained |
| 11 | **Independence.** A and B: lens Home and companion Today; both companions' Transactions. (Ask Till is voice-only and voice stays closed in a deployed build.); `till_merchants` | A reports only A's 0.1; B only B's 0.1; each history has only its own order; the customer's two memberships are separate | any cross-merchant total, order or receipt |
| 12 | **Rollback available.** `bash deploy.sh status`; `ls -l $TILL_ROOT/backups/m13-<short>/backup/`; read-only `backup-check` of the live file against the verified copy that stage 3 prepared: `W=$TILL_ROOT/backups/m13-<short>; docker run --rm --init --network host --read-only --cap-drop ALL --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m --mount "type=bind,src=$TILL_ROOT/state,dst=/var/lib/till" --mount "type=bind,src=$TILL_ROOT/config,dst=/run/till-config,readonly" --mount "type=bind,src=$W/check,dst=/run/till-backup,readonly" --entrypoint python "$(till_image)" -m app.live backup-check --config $C --backup /run/till-backup/live-testnet.db; echo "exit $?"` | Verified v5 backup present with the recorded SHA-256; `backup-check` exit **3** listing exactly the acceptance rows (2 orders, 2 payments, B's merchant rows, audit rows, sessions). The documented rollback (`bash deploy.sh rollback`) would refuse without `--accept-loss`: correct, because live payments now exist | backup missing or SHA mismatch |

## Abort conditions (stop the service: `bash deploy.sh rollback`, or `docker stop till6c-backend` if the rollback refuses)

- any cross-merchant credit, total or receipt;
- a Telegram message to a wrong chat;
- any mock control or `SIMULATION` in the deployed companion;
- a watcher integrity fault (`head_conflict`) or an unverified receiver being polled;
- any prompt involving mainnet, a seed phrase or a private key.

A rollback after live payments loses those rows from the database (the chain keeps them). Reconcile first (docs/90 §4), then `bash deploy.sh rollback --accept-loss` only with approval.

## Not covered (stated limits)

- Physical G2 glasses and microphone: not used (simulator only; microphone disabled).
- More than two merchants; the operating limit is five per process (docs/90 §2).
- Toncenter latency is observed in steps 9–10, not benchmarked.
