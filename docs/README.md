# Till docs

Till is a hands free payment terminal for people who sell on the move. The seller names an amount and an onboarded customer, confirms a charge, and receives testnet payment status on the lens. The planned customer flow uses Telegram plus a testnet wallet; external integrations remain verification tasks.

Planned for **Heads Up**, working dates Nov 23–29, 2026, target track **02 · Crypto & DeFi**. Confirm official dates, rules and Gram Wallet/Tonkeeper eligibility before claiming compliance.

## Approved Milestone 0 and preserved baseline

Original pre-hackathon baseline: `ce3fb97b6d49b9c3968e78e90963ba16160e6a0d`. That commit contains documentation only. This milestone records approved architecture decisions and subsequent documentation preparation; it does not implement the app. Preserve this SHA and disclose later documentation work separately in the submission.

Authoritative contracts: [schema/state machine](02-architecture.md), [payment correctness/recovery](05-payment-flow.md), [exact parsing](06-voice-pipeline.md), [authentication/snapshots](08-api-reference.md). One process, SQLite, one locally provisioned seller, testnet only, required known username, permanent full codes and a payment ledger. Lens references are display-only shortened suffixes.

**Known limitation (amended by M6D-R2, [docs42](42-milestone-6d-r2-history-head-verification.md)):** a verified transfer sent on chain before expiry is allocated to its expired order if it is first processed within 24 hours of expiry, and recorded as a delayed confirmation. Later processing, or a chain time at or after expiry, stays late: such funds remain recorded but unallocated. There is no reopening of active orders and no voice reconciliation. Daily totals are completed requested sales in `Asia/Dubai`, excluding extras/unmatched funds.

External claims in these notes are verification tasks until supported by primary-source or integration evidence; see [open tasks](13-risks-and-open-questions.md).

Milestone 1 adds isolated integration probes. Verified observations and remaining manual/credential gates are tracked in the [integration evidence report](14-integration-validation.md); mock results never establish live service performance.

Milestone 2 implements the hardcoded payment thin path with real local HTTP/WebSocket, SQLite and explicitly simulated chain/Telegram/SDK transport. [Run instructions](../README.md) and [implementation evidence](16-milestone-2-results.md) distinguish this from live service/device verification. M3 adds the explicitly simulated voice pipeline, vendor adapters tested with mocks/loopback, and gated SDK microphone hooks. Contextual-menu bindings and live provider/device verification remain deferred. See [M3 evidence](18-milestone-3-results.md).

## Read in this order

| # | Doc | What it covers |
|---|-----|----------------|
| 1 | [Overview](01-overview.md) | Problem, user, solution, why glasses, prior art |
| 2 | [Architecture](02-architecture.md) | Components, data flow, data model |
| 3 | [Tech stack](03-tech-stack.md) | Every tool and why it was picked |
| 4 | [Setup](04-setup.md) | Accounts, wallets, keys, local dev |
| 5 | [Payment flow](05-payment-flow.md) | Payment links, order codes, matching, edge cases |
| 6 | [Voice pipeline](06-voice-pipeline.md) | Mic audio to a structured charge |
| 7 | [Glasses UI](07-glasses-ui.md) | Screens, states, input mapping for 576 × 288 |
| 8 | [API reference](08-api-reference.md) | Backend endpoints, WebSocket messages, bot commands |
| 9 | [Build plan](09-build-plan.md) | Day by day plan for the build week |
| 10 | [Demo script](10-demo-script.md) | The 3 minute video and the live Demo Day version |
| 11 | [Judging strategy](11-judging-strategy.md) | How each judging criterion is earned |
| 12 | [Submission checklist](12-submission-checklist.md) | Everything DoraHacks needs |
| 13 | [Risks and open questions](13-risks-and-open-questions.md) | What could break and what to verify first |
| 14 | [Integration evidence](14-integration-validation.md) | Probe provenance, actual tests and unresolved gates |
| 15 | [Milestone 2 contracts](15-milestone-2-contracts.md) | Worker ownership and shared implementation interfaces |
| 16 | [Milestone 2 results](16-milestone-2-results.md) | Integrated thin flow, worker provenance, tests and runbook |

| 17 | [Milestone 3 contracts](17-milestone-3-contracts.md) | Audio, transcript, draft interfaces and ownership |
| 18 | [Milestone 3 results](18-milestone-3-results.md) | Voice integration, latency provenance and remaining gates |

| 19 | [Milestone 4 contracts](19-milestone-4-contracts.md) | Isolation, configuration and worker ownership |
| 20 | [Live adapter checks](20-live-adapter-checks.md) | Explicit authorization gates and precise integration checks |
| 21 | [Live demo setup](21-live-demo-setup.md) | Consolidated operator setup and remaining gates |
| 22 | [Milestone 4 results](22-milestone-4-results.md) | Worker provenance, combined tests and blocked visual/live gates |

| 23 | [Glasses design system](23-glasses-design-system.md) | v1.2 native-first layout, finite motion and calibration boundaries |
| 24 | [Milestone 5A handoff](24-milestone-5a-handoff.md) | Ownership, preserved behavior and validation boundary |
| 25 | [Milestone 5A results](25-milestone-5a-results.md) | Static renderer evidence, Mac sync and smoke checklist |

| 26 | [Milestone 5B handoff](26-milestone-5b-handoff.md) | Argon ownership, compact hierarchy and motion bounds |
| 27 | [Milestone 5B results](27-milestone-5b-results.md) | Final style/progress/fallback evidence and Mac checks |

| 28 | [Milestone 5C handoff](28-milestone-5c-handoff.md) | Native parity, one Argon worker and bounded motion contract |
| 29 | [Milestone 5C results](29-milestone-5c-results.md) | Integrated evidence, supported transitions and Mac acceptance |

| 30 | [Milestone 6 execution plan](30-milestone-6-execution-plan.md) | Review reconciliation, latest operator readiness, ordered live gates and proposed worker scopes |
| 31 | [Archived Fable review](31-fable-review-archive.md) | Unedited historical read-only report at exact M4 review SHA; recommendations are not implemented fixes |

| 32 | [Milestone 6A handoff](32-milestone-6a-handoff.md) | Bounded reliability scope, approved policies and unchanged recovery contract |
| 33 | [Milestone 6A results](33-milestone-6a-results.md) | Integration evidence, verified F3–F6 fixes, partial F1 and remaining decisions |

| 34 | [F1 recovery contract proposal](34-f1-recovery-contract-proposal.md) | Approved contract: immutable evidence, narrow non-credit eligibility, atomic history journal and recovery acceptance |

| 35 | [Milestone 6B handoff](35-milestone-6b-handoff.md) | Single Claude worker, journal/migration ownership and disabled production non-credit profiles |
| 36 | [Milestone 6B results](36-milestone-6b-results.md) | Integration, schema migration, regression evidence and remaining semantic approvals |

| 37 | [Milestone 6C deployment preparation](37-milestone-6c-deployment-preparation.md) | One-origin Quick Tunnel topology, exact ZimaOS/Mac commands, private runtime files and approval gates |

| 38 | [F1 genuine TON record review](38-f1-genuine-ton-record-review.md) | Proposed external WalletV5R1 profile, rejected positive aborted cases, genuine fixtures and pinned semantic evidence |

| 39 | [M6D initial provisioning boundary proposal](39-m6d-initial-provisioning-boundary-proposal.md) | Approved one-time audited head boundary: retained/disclosed pre-Till evidence, schema v3 guards, two-phase atomic provisioning |
| 40 | [Milestone 6D handoff](40-milestone-6d-handoff.md) | One Claude worker, binding user requirements, schema v3/CLI ownership and constraints |
| 41 | [Milestone 6D results](41-milestone-6d-results.md) | Schema v3 audited boundary, two-phase atomic provisioning, regression evidence, ZimaOS upgrade bundle |
| 42 | [M6D-R2 history-head verification](42-milestone-6d-r2-history-head-verification.md) | Missed-payment incident, account-head verification, anchored forward scan, 24 h chain-time reconciliation grace, schema v4 |
| 43 | [Late-payment allocation correction](43-late-payment-allocation-correction-proposal.md) | Approved append-only correction contract for an already-recorded late receipt |
| 44 | [Late allocation offline verification](44-late-allocation-offline-verification.md) | Schema v5 correction implementation, verification and guarded operator procedure |
| 45 | [M6 live payment validation](45-m6-live-payment-validation.md) | Live testnet flow, audited recovery, restart verification and final uninterrupted payment |
| 46 | [M7A handoff](46-m7a-native-interaction-handoff.md) | Native glasses interaction research/design scope and constraints |
| 47 | [M7A gesture capability matrix](47-m7a-gesture-capability-matrix.md) | SDK/host/simulator/physical evidence per gesture and container; safety invariants |
| 48 | [M7A native merchant design](48-m7a-native-merchant-design.md) | Eleven-screen 576x288 interface, 28/34-character wireframes, per-screen gesture mapping |
| 49 | [M7B-M7D implementation plan](49-m7b-m7d-implementation-plan.md) | Verified current protocol, four proposed M7C backend additions, staged roadmap |
| 50 | [M7A simulator acceptance checklist](50-m7a-simulator-acceptance-checklist.md) | Mac simulator acceptance and glyph-calibration checks (wireframes and state diagram in design/m7a/) |
| 52 | [M7C implementation notes](52-m7c-implementation-notes.md) | Parameterised prepare, roster, cross-day history, read-only detail provenance; capability negotiation and mixed-version safety |
| 53 | [M7C acceptance and M7D plan](53-m7c-acceptance-and-m7d-plan.md) | M7C Mac acceptance record with open items, custom-amount editor review, M7D deployment and live acceptance plan (prepared, not executed) |
| 54 | [M7D progressive amount editor](54-m7d-progressive-amount-editor.md) | Coarse-to-fine custom amount editor (5 / 1 / 0.1 GRAM stages, no Step row): behaviour, deviations, tests |
| 55 | [M7D review and deployment rehearsal](55-m7d-review-and-deployment-rehearsal.md) | Argon approval of the editor at 9ba6bda, six-stage deployment package, local rehearsal with rollbacks and negative gates (not deployed) |
| 56 | [M7D closeout and M8 plan](56-m7d-closeout-and-m8-plan.md) | M7D live acceptance record and read-only ledger closeout; M8 live voice-to-charge inventory, verified provider facts, design, prerequisites, workers and checklist (for approval) |
| 57 | [M8 backend voice notes](57-m8-backend-voice-notes.md) | Voice yields a form proposal only (`voice_proposal`, confirm accepts only prepared drafts), parser v2 `create_charge_v2`, Deepgram keyterms, mock-only Mac voice kit, offline/live parser benchmark with spend ledger; deviations and frontend impact |
| 58 | [M8 voice interaction design](58-m8-voice-interaction-design.md) | VOICE_CHARGE state machine, 28/34-character lens wireframes, rows/focus/gestures, correction merge, hub prefill, accidental-confirm analysis, failure copy, V-0..V-12 acceptance map |
| 59 | [M8 frontend voice notes](59-m8-frontend-voice-notes.md) | VOICE_CHARGE implemented: mic gate (`?voice=sim` + `voice_proposal` + `live_configured` + bridge), 3200 B format check, merge rule (partial never erases), ambiguity pick, refusals, companion-only simulated runs, kit parser spend ledger; deviations from doc 58 and test evidence |
| 60 | [M8 integration and review](60-m8-integration-and-review.md) | Integrated commits, manager decisions, Argon review of d6df273 (approved; reliability note), regressions, kit rehearsal; live AI not yet run |
| 61 | [M8B plan and contract](61-m8b-openrouter-voice-and-navigation-plan.md) | M8 offline acceptance PASS; verified OpenRouter/Gemini facts (transcription is upload-only); provider abstraction; voice_navigate contract C-1..C-8; spend; benchmark; work split |
| 62 | [M8B backend notes](62-m8b-backend-notes.md) | OpenRouter stacks A/B/C behind the STT adapter interface, local navigation matcher and `voice_navigate`, C-6 metrics, spend guard on the existing ledger, kit `--voice-stack`, eval set v3 and `app.voice_bench_stacks`; deviations B-1..B-18; offline only |
| 63 | [M8B voice navigation UX](63-m8b-voice-navigation-ux.md) | Voice entry rows across main screens, `voice_navigate` C-1/C-2/C-6/C-7/C-8 frontend handling, `VOICE -> <TARGET>` acknowledgement, hub correction merges, companion `eos→visible` latency, `?preview=1` simulated navigation table, renderer dump |
| 64 | [M8B integration and review](64-m8b-integration-and-review.md) | Integrated commits, removal of client-fabricated preview navigation, fresh Argon review of f583838 (approved with findings, fixed; reliability note), regressions, kit rehearsal; paid benchmark not yet run |
| 65 | [M8B paid benchmark investigation](65-m8b-paid-benchmark-investigation.md) | Haiku 5.5 default reasoning broke stacks A/B (fixed: `reasoning.effort none`, reproduced offline); missing clips (bench-audio progress, continue, paid-run refusal); Gemini plain-03 diagnosis path; sanitized per-request diagnostics, progress, `s bench-errors`; rehearsal incident disclosed |
| 66 | [M8B second benchmark and intent models](66-m8b-second-benchmark-and-intent-models.md) | Haiku 400 hypotheses (provider without structured outputs; type-array schema) with safe changes; Gemini 3.6 Flash default text intent; 8-model registry with provider filters; text-only stack T; 22-case smoke sample; exact decimals verified; plain-05 timeout |
| 67 | [M8C Ask Till plan and contract](67-m8c-ask-till-plan-and-contract.md) | Capture evidence E-1..E-6 (peak thresholds, upload gate, pre-ACK drop, tail loss, two detectors, no diagnostics); assistant architecture; frames, reset, safety rules, endpointer, capture stats; schema v3 and context; aliases outside the ledger; Ask Till UI; work split |
| 68 | [M8C backend and capture notes](68-m8c-backend-and-capture-notes.md) | E-1..E-5 reproduced on M8B code (+E-7 in-flight frame), endpointer tuning (margin 7 dB, floor -60 dBFS), Ask Till engine, read-only queries, context, aliases, eval v4, deviations C-1..C-17 |
| 69 | [M8C Ask Till interface](69-m8c-ask-till-interface.md) | Frontend: Ask Till as Home row 1 and the single voice entry, Answer/Clarification states, strict assistant frame parsing and stale rules, `listen_start` context and `assistant_reset`, companion capture diagnostics, disabled long-press design, safety tests, renderer dump, deviations U-1..U-13 |
| 70 | [M8C integration and review](70-m8c-integration-and-review.md) | Workers (GLM-5.3 frontend after Argon quota), contract amendments (clarify amount_nano, late_frames), Argon review of d2ae585 approved with findings; F-1 model-independent unknown-name guard, F-2, F-3 fixed; regressions |
| 71 | [M8C closeout](71-m8c-closeout.md) | Provisionally accepted for simulator use: 11 real-mic sessions all silence-stopped, 0 timeouts, 0 late frames, 9/11 transcripts, US$0.2305/5; deferred acoustics; I-1 moved to M9 S-1; not claimed: physical G2 or complete real-mic validation |
| 72 | [M9 multi-merchant plan and contract](72-m9-multi-merchant-plan-and-contract.md) | Existing seller-scoped schema inspected; merchant key vs glasses session; schema v6 merchant layer and migration; wallet/timezone rules; merchant API; per-merchant Telegram links; per-merchant watchers and mock chain; switch-merchant reset; S-1 pure-correction rule; work split; acceptance |
| 73 | [M9 backend notes](73-m9-backend-notes.md) | Schema v6 merchant layer, credentials, API, Telegram links, per-merchant watchers and mock chain, S-1, migration and rollback procedure, deviations D-1..D-16 |
| 74 | [M9 frontend notes](74-m9-frontend-notes.md) | Companion merchant console, in-memory key, pairing identity, lens identity lines, full session-reset inventory, defensive merchant-id reset, deviations U-1..U-11 |
| 75 | [M9 integration and review](75-m9-integration-and-review.md) | Workers, merges, real-backend three-merchant test, manager decisions (D-1, D-2 kept; D-8 suspend/activate added), regressions, Argon review of 59e28bd (approved with findings; F-1..F-3 fixed), re-check of 26ff4a8 APPROVED, kit rehearsal |
| 76 | [M9 closeout](76-m9-closeout.md) | M9 provisionally accepted for simulation; the user's Mac evidence (migration, two merchants, isolation); the extended checklist not verified |
| 77 | [M10 design and contract](77-m10-design-and-contract.md) | Glasses-first scope adjustment (§0, §5.9), companion design system and onboarding, developer mode, lens polish, demo, file ownership, acceptance. Screenshots: [m10-screenshots/](m10-screenshots/README.md) |
| 78 | [M10 companion UI notes](78-m10-companion-ui-notes.md) | GLM worker notes: onboarding, dashboard modules, data sources, developer-mode gating, deviations C-1..C-8 |
| 79 | [M10 glasses UI](79-m10-glasses-ui.md) | Lens text polish (phase 1) and the glasses-first phase 2: Telegram status, finite motion, operations audit; deviations G-1..G-13, G2-1..G2-11 |
| 80 | [M10 integration and review](80-m10-integration-and-review.md) | Workers, merges, browser-verified fixes, decisions, Argon reviews, tests, open items |
| 81 | [M10 90-second demo script](81-m10-demo-script.md) | Glasses-first demo with deterministic `s demo-prepare` setup and evidence labels |
| 82 | [Hackathon submission readiness](82-hackathon-submission-readiness.md) | What is ready, what needs the user, and the claims to make or avoid |
| 83 | [M10 closeout](83-m10-closeout.md) | Johaan's Mac acceptance of M10 in simulation; animations stay OFF |
| 84 | [M11 contract](84-m11-contract.md) | Multi-merchant TON testnet readiness: provisioning, routing, wire and evidence contract; ownership in `FILE_OWNERSHIP.md` |
| 85 | [M11 integration and review](85-m11-integration-and-review.md) | Workers, ownership compliance, migration rehearsal, verification, Argon reviews, blockers |
| 86 | [M11 testnet runbook](86-m11-testnet-runbook.md) | Not executed: upgrade, operator merchant onboarding, controlled live acceptance checklist, rollback |
| 87 | [M11 Mac acceptance](87-m11-mac-acceptance.md) | Johaan's M11 acceptance (simulation + offline synthetic testnet), observations driving M12 |
| 88 | [M12 contract](88-m12-contract.md) | Operational readiness and glasses UX polish: order_detail.exceptions, provisioning audit (v7), watcher scaling, expiry notice; ownership in `FILE_OWNERSHIP.md` |
| 89 | [M12 integration and review](89-m12-integration-and-review.md) | Workers, ownership compliance, benchmark, migration/rollback rehearsal, observation-3 cause, Argon APPROVED |
| 90 | [M12 operational readiness](90-m12-operational-readiness.md) | Not executed: v7 upgrade path, provisioning audit, readiness table, capacity limit, rollback, deployment blockers |
| 91 | [M13 release checklist and contract](91-m13-release-checklist-and-contract.md) | Feature freeze; P0 launch blockers, nonblocking and deferred items; deployment topology; worker scopes |
| 92 | [M13 controlled testnet launch](92-m13-controlled-live-acceptance.md) | Not executed: deployment, migration and two-merchant live acceptance with commands, expectations and stop conditions |
| 93 | [M13 submission readiness](93-m13-submission-readiness.md) | Even Hub package status, screenshots, honest functionality, privacy, operator actions |
| 94 | [M13 integration and review](94-m13-integration-and-review.md) | RC `3ef246c`, Argon APPROVED; blockers closed, verification, open items |

## References

* [references/links.md](references/links.md): every doc, SDK and tool link in one place
* [references/hackathon-summary.md](references/hackathon-summary.md): the rules, dates and judging weights that matter
* [references/feature-requests.md](references/feature-requests.md): running list for the required "missing API features" field
* [references/testnet-public.example.json](references/testnet-public.example.json): public testnet configuration template, no secrets
* [references/env.example](references/env.example): environment variables the backend expects
* [references/glossary.md](references/glossary.md): crypto and TON terms in plain English

## One line pitch

**Your glasses are the seller terminal.** Say the price and customer, confirm, and glance at verified testnet payment status.
