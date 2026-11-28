# 90. M12 operational readiness, upgrade and rollback (supersedes docs/86 §2 and §5 where they differ)

**Status:** NOT EXECUTED. Live deployment and the production migration need **Johaan's explicit approval**. M7D `9ba6bda` stays unchanged until then.

The docs/86 rules (§0), operator onboarding (§3) and controlled live acceptance (§4) still apply, with the M12 additions below.

## 1. What changes operationally with M12

| Area | M12 behaviour |
|---|---|
| Schema | **v7** (provisioning-audit layer). M11 and older binaries **refuse** v7. M12 refuses older files until `migrate --backup-verified`. |
| Provisioning audit | An append-only, SHA-256 hash-chained `provisioning_audit` row is written in the **same transaction** as each successful `provision`, `merchant-provision`, `merchant-key`, `suspend` and `activate`, plus refused `merchant-key` for an unverified receiver. The row holds the merchant, the public receiver, the result, the plan or approval digest and head, the time, the config file SHA-256, the network, the app commit (`TILL_APP_COMMIT` or read from `.git`) and flag names. **No keys, tokens or key hashes.** The chain is verified at every start; a broken chain stops startup. |
| Read the audit | `python -m app.live audit --config C [--merchant N]` (local, read-only) |
| Startup readiness | `diagnose` and `serve` print a per-merchant table on **stderr**: audit state, watched or not, checkpoint present, refusal reason. stdout and exit codes are unchanged. |
| Unverified receivers | Never polled; cannot charge; `pair` and `merchant-key` are refused (M11 F-1 rule, now also audited) |
| Watcher | One poll thread per merchant. With more than one merchant, a cycle waits at most 8 s per merchant; a slow merchant continues from its own checkpoint and is never polled twice at once. One shared pacer keeps **≥ 1.5 s** between all provider requests. |
| Exceptions | `order_detail.exceptions` (docs/88 §2.1) explains partial, excess, late and after-paid payments. Late, after-paid and excess amounts **never** enter sales totals. Expired orders never reopen. |

## 2. Capacity (offline benchmark; scaled synthetic time)

Run `cd backend && python tools/watcher_bench.py --baseline` (kit: `s m12-bench`). Settings: 1.5 s pacing, 5 s poll interval, staleness limit 30 s.

| Merchants | Healthy (worst staleness) | One slow provider: healthy merchants' worst staleness | M11 serial schedule, slow provider |
|---|---|---|---|
| 1 | 6.9 s | n/a | n/a |
| 3 | 13.9 s | **18.5 s** | 53.4 s (stale) |
| 5 | 20.8 s | **26.8 s** | 60.4 s (stale) |
| 10 | **38.3 s (stale)** | 44.2 s (stale) | 77.8 s (stale) |

**Operating limit:**
- **At most 5 merchants per process** at the 5 s poll interval.
- 10 healthy merchants need a poll interval of about 10 s or more (42.9 s against a 45 s limit in the backend worker's run). One slow provider still exceeds that once.
- These are synthetic measurements. Live Toncenter latency is unmeasured.

## 3. Production upgrade path (future, approval required)

The production database is **v5** (M7D). Upgrade path:

1. Stop M7D.
2. Back up with SQLite `.backup`.
3. Verify the backup (integrity, `user_version = 5`, ledger digest; docs/73 §3).
4. `python -m app.cli migrate --backup-verified --database till.db` with the **M12** binary. It migrates v5 → v7 in one audited run, or goes through v6 → v7; both are rehearsed with identical ledger digests. Expect `Schema v7 ready` and both layers reported `(identical)`.
5. `python -m app.live backup-check --config C --backup till.db.v5-backup`. It covers schema versions 1–7. Use it before any new activity, to record the baseline, and before any rollback.
6. Start M12 (`serve`). Read the stderr readiness table: seller 1 must be `audited` or `legacy-unattested`, never `UNVERIFIED`.
7. Issue the seller-1 console key (`merchant-key --merchant 1 --key-file NEW`). This writes the first audit row. Check it with `audit`.
8. Add merchants only through `merchant-plan` / `merchant-provision` (docs/86 §3). Each one adds an audit row.

## 4. Rollback

1. Stop M12.
2. Run `backup-check` against the pre-upgrade backup. Record every post-backup difference (exit 3); a restore discards them. Reconcile any real testnet payments from the chain before deciding.
3. Delete `till.db`, `-wal` and `-shm`. Restore the verified backup.
4. Start the **matching older binary**: M7D `9ba6bda` for a v5 backup, or M11 `7726711` for a v6 backup. Older binaries refuse v7, so a forgotten restore cannot run silently.
5. Never drop v7 tables to "downgrade".

## 5. Rehearsals performed (synthetic copies only; docs/89 §4)

- **Kit v6 → v7:** a populated M11-era kit database (3 merchants, orders, payments) migrated with an **identical** ledger digest.
- **M11 refuses v7:** the M11 binary refuses the migrated v7 file (`unsupported schema version 7`).
- **v6 restore:** the restored v6 backup opens in the M11 binary with the same digest.
- **Backend suites:** they cover v5 → v6 → v7 and v5 → v7, interrupted and killed migrations, `backup-check` across v1–v7, and hash-chain tampering.

## 6. Blockers before any live deployment

1. Johaan's explicit approval.
2. A supervised production migration window (v5 → v7) with a verified backup.
3. Live verification of Toncenter multi-receiver polling and the real provider latency against the §2 limit.
4. Telegram delivery for additional merchants (webhook unchanged; live check needed).
5. The docs/86 §4 controlled live acceptance with two operator-provisioned merchants and small testnet amounts.
6. Physical G2 remains unverified. The microphone stays disabled and animations OFF.
