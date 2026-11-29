# 81. Till 90-second demo script (M10)

**What this demo is:** simulation. Every payment in it is a **simulated transaction on the mock chain**. No real or testnet funds move, and nothing is billed.

The four kinds of evidence are kept separate and labelled on screen:

| Label | Meaning | Where it appears |
|---|---|---|
| **Simulated transaction** | Mock chain and mock Telegram inside the local backend (`mode=mock`, `simulation=true`) | App bar pill "Simulation · mock payments"; "Simulate customer payment (mock chain)" |
| **Browser mock transport** | The real Even Hub SDK running in a desktop browser on a mock native bridge (`?preview=1`) | Pill "Developer mode · simulated glasses"; the "Simulated glasses" dock |
| **Native simulator** | `evenhub-simulator` 0.9.5 (`s sim`) with the default page (no `?preview=1`) | Optional variant below; not physical G2 |
| **Testnet evidence** | Already recorded M6 acceptance: order `TILL-RYZRUX6JTWUW`, automatic payment confirmation PASS (docs/45) | Mentioned only. Not repeated live, and no new transfers. |

Not shown, and not claimed: physical G2 glasses, the physical G2 microphone, real-microphone accuracy, mainnet, and real money.

## 1. Deterministic setup (before recording, about 2 minutes)

This uses the kit's separate **demo profile**. Your normal kit state (`~/till-m7b-sim/state`) is never touched.

```sh
alias s="bash $PWD/sim.sh"
s demo-prepare          # backend stopped: fresh demo DB, 2 merchants, customers, keys (state-demo/ only)
s demo voice            # T1: mock backend + OFFLINE simulated Ask Till (free)
s web                   # T2: companion on http://127.0.0.1:5173
```

**Tab A (developer mode, merchant 1).**
1. Open `http://127.0.0.1:5173/?preview=1` and leave it on **Welcome**.
2. Widen the window to ≥1280 px so the "Simulated glasses" dock sits beside the dashboard.

**Tab B (merchant 2, with its own simulated glasses).**
1. Open `http://localhost:5173/?preview=1`. It's a different origin, so it has its own session.
2. Choose **I have a merchant key** and paste `~/till-m7b-sim/state-demo/merchant2.key`.
3. Choose **Pair this device**, then **Go to dashboard**. The companion lands on Glasses for Noor Bakery, and the dock shows its lens.

Leave a terminal ready for `s demo pair 1`.

After `s demo-prepare`, both merchants start at **0 GRAM today**, with no orders. Re-run `s demo-prepare` (backend stopped) before every take for an identical start.

## 2. The 90 seconds (glasses-first)

Keep the **simulated glasses dock** (the lens) as the visual centre of the recording. Crop or zoom to it if you can. The companion beside it only supports the lens.

Lens text below is what this build renders (docs/m10-screenshots); your amounts follow the script.

| Time | Beat | Do | The lens shows | Say (suggested) | Label |
|---|---|---|---|---|---|
| 0:00–0:12 | **A. Merchant identity** | Tab A: **Welcome** → **I have a pairing code** | (not paired yet) | "Till turns smart glasses into a payment terminal." | Simulation · mock payments |
| 0:12–0:20 | **B. Pair glasses** | `s demo pair 1` → type the code → **Pair**. The companion lands on **Glasses**. | `SAM'S COFFEE \| SIM \| 0 GRAM`, then `NO SALES YET TODAY` | "Pairing binds these glasses to one merchant." | Developer mode · simulated glasses |
| 0:20–0:30 | **C. Ask Till** | Dock preset **How much did I make today?** → **Run Simulated Voice on Glasses** → **Tap** (stop) | `ASK TILL \| Today's sales`, `Page 1/2 \| read only` | "Ask Till answers from the merchant's own ledger. It's read-only." | SIM (simulated voice, not a microphone) |
| 0:30–0:42 | **D. Voice charge** | Preset **Charge Alex three grams.** → Run → **Tap** (stop). Then **Tap** = `[Use in New Charge ->]`, and **Tap** = `[Prepare Draft ->]`. | `ASK TILL \| SIM SET BOTH`, `@alex`, `3 GRAM`, then `NEW CHARGE \| SIM VOICE` | "Voice only fills the form. It can never send or pay." | SIM |
| 0:42–0:52 | **E. Explicit confirmation** | Confirm card. **Scroll Down**, then **Tap**. | `CONFIRM \| GRAM ON SIM`, `3 GRAM`, `@alex`, `1/2 > [Discard]`, then `2/2 > [Send Request]` | "Discard is the default. Nothing is sent until I move to Send and tap." | Simulated transaction |
| 0:52–1:02 | **F. Telegram request** | Watch the lens. Then **Developer** tab → **Refresh Mock Telegram Messages**. | `WAITING …`, `DUE 3 GRAM`, `SENT TO @alex ON TELEGRAM` | "Alex gets a payment request in Telegram and pays from their own wallet. Till never holds funds." | Mock Telegram (simulation) |
| 1:02–1:12 | **G. Settlement** | **Transactions** → the @alex order → **Simulate customer payment (mock chain)** | `[OK] PAID \| … \| SIM`, `PAID 3 GRAM`, `RECEIPT SENT TO @alex`; then back to Home with `3 GRAM` | "The watcher sees the payment and the glasses confirm it." | Simulated transaction (mock chain) |
| 1:12–1:20 | **C again. Updated sales** | When the lens is on **Home**: Ask Till **How much did I make today?** → Run → Tap | `Total: 3 GRAM` | "Sales update from the ledger, not from the screen." | SIM |
| 1:20–1:30 | **H. Independent merchants** | Switch to **Tab B** (Noor Bakery, paired with its own key) | `NOOR BAKERY \| SIM \| 0 GRAM` (Tab B in `?preview=1`), or the companion's Glasses page for Noor Bakery | "Each merchant has its own wallet, customers, orders and glasses session." | Simulation · mock payments |

**Ask Till runs only from Home or Ask Till.** While the lens shows the PAID screen, a Run is refused. Wait for Home (it returns by itself when no other order is open), or move to `[< Home]` and tap.

**Optional (5 s):** Dock preset **Charge Alex three grams.**, then type **Carol, five grams** and Run. The lens shows `ASK TILL | CHECK`. Till never guesses a different customer.

**Closing line (optional, 5 s):** "Testnet: an earlier milestone settled a real testnet transfer end to end (order `TILL-RYZRUX6JTWUW`). Today's run is simulation."

For beat H with a lens, open Tab B as `http://localhost:5173/?preview=1` instead of the plain page.

## 3. Variant: native simulator instead of the browser lens

Use this to show the lens on the Even Hub simulator.
1. `s sim` (T3).
2. In the simulator's companion page, use **I have a pairing code** with `s demo pair 1`.
3. Drive the lens with `s g up|down|click`.

Simulated voice on the native simulator needs `s sim-voice` and the Mac microphone (M8C path). That path is real-microphone and unverified for accuracy, so use the browser dock for beats C, D and G if the run must be deterministic.

Label the lens as **native simulator (not physical G2)**.

## 4. If something goes wrong on camera

| Problem | Fix |
|---|---|
| "Too many pairing attempts" | Wait one minute (backend rate limit), then try again |
| A beat ran twice, or numbers don't match the script | Stop T1, `s demo-prepare`, `s demo voice`, re-pair |
| Lens stuck on Listening | Press **Tap** (simulated voice runs stop on tap) |
| Run does nothing | The lens is not on Home or Ask Till (e.g. still on PAID). Go Home first. |
| Tab B lost its session | Settings → Switch merchant, then repeat the Tab B setup |
