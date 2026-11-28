# Even Hub packaging and submission requirements — M13 verification record

Status date: 2026-11-28. Verified by the M13 frontend worker (branch `m13/frontend`, base 66c51e5).
Scope: what the release `app.json` / `.ehpk` must satisfy **today**, what was verified from which
source, and what could not be verified without an operator account or physical hardware.
No sign-in, no submission and no upload was performed; everything below is read-only.

## 1. Sources used

| # | Source | Version / date |
|---|---|---|
| S1 | `g2-app/node_modules/@evenrealities/evenhub-cli` README 15,112 B + `evenhub pack --help` + the manifest validation schema extracted from `main.js` (zod: `Mt`, permission union `Ty`, edition enum `Ay`, SDK floor map `tL`) | CLI 0.2.0 (bundled in the repo lockfile) |
| S2 | `g2-app/node_modules/@evenrealities/even_hub_sdk` README (requirements, changelog, `minAppVersion` floor) | SDK 0.0.16 (bundled in the repo lockfile) |
| S3 | `g2-app/node_modules/@evenrealities/evenhub-simulator` README (screenshot export, automation API) | simulator 0.9.5 (bundled in the repo lockfile) |
| S4 | Public docs `https://hub.evenrealities.com/docs/ship/packaging` ("Packaging & Deployment") | page dated 2026-08-29 |
| S5 | Public docs `https://hub.evenrealities.com/docs/build/networking` ("Networking") | page dated 2026-06-11 |
| S6 | Public docs `https://hub.evenrealities.com/docs/ship/app-submission` ("App Submission & QA Guidelines") | page dated 2026-10-09 |
| S7 | Public docs `https://hub.evenrealities.com/docs/reference/changelog` ("Current versions") and `/docs/reference/versioning` | pages dated 2026-10-20 / 2026-08-25 |
| S8 | Public docs `https://hub.evenrealities.com/docs/test/simulator` (screenshot + automation) | page dated 2026-08-29 |
| S9 | npm registry metadata (read-only GETs, the same lookup `evenhub pack` performs): `registry.npmjs.org/@evenrealities/even_hub_sdk` | fetched 2026-11-28 |

## 2. Verified requirements and where each comes from

### 2.1 `app.json` manifest schema (S1 schema extraction + S4 field reference)

| Field | Requirement (verified) | Release value |
|---|---|---|
| `package_id` | Required. Regex `^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$` — lowercase reverse-domain, ≥2 segments, no hyphens (S1 schema, S4, S6) | `com.till.g2probe` (kept; see §4 operator decisions) |
| `edition` | Required. Enum with exactly one value: `"202601"` (S1 `Ay` enum; S4 "Must be `202601` (current edition)") | `"202601"` |
| `name` | Required. ≤ 20 characters (S1 `max(20)`; S4). **Must not contain "Even" (case-insensitive) — auto-rejected as impersonation** (S6) | `"Till"` (4 chars, no "Even") |
| `version` | Required. Regex `^\d+\.\d+\.\d+$`, semver x.y.z, no prefix/suffix (S1 `nr` regex, S4, S6) | `"1.0.0"` |
| `min_app_version` | Optional in the source manifest. The CLI stamps the **higher** of the declared value and the SDK floor into the packed `.ehpk`; the source `app.json` is never rewritten (S1 pack flow, S4, S7). SDK 0.0.16's floor is **2.2.10** (S2 README requirements, S9 npm `minAppVersion`, S1 bundled map `tL["0.0.16"]`) | `"2.2.10"` = the floor, so it is stamped unchanged (verified: online and offline packs are byte-identical) |
| `min_sdk_version` | Required string (S1 schema; S4; S6 reviewer rubric "required", floor 0.0.14). Best practice: match the installed SDK (S7 versioning) | `"0.0.16"` = the installed SDK (current, see §3) |
| `entrypoint` | Required. Must resolve to a real file inside the build folder at pack time (S1 pack flow `LF`; S4 troubleshooting "Entrypoint file not found") | `"index.html"` (exists in `dist/` after `npm run build`) |
| `permissions` | Required **array of objects** (may be empty `[]`; a key-value map fails validation). Each has `name` + `desc` (1–300 chars). Valid names: `network`, `location`, `g2-microphone`, `phone-microphone`, `album`, `camera` (S1 `Ty` + discriminated union; S4) | `network` only (see §2.3) |
| `supported_languages` | Required array; valid values `en, de, fr, es, it, zh, ja, ko` (S1 schema + lowercasing transform; S4) | `["en"]` |

### 2.2 Permissions actually used (review rule)

S6: "Every requested permission must actually be used in app code. Unused permissions are
flagged. Common mappings: … `g2-microphone` for `audioControl(true, AudioInputSource.Glasses)`."
The release therefore **removes** the probe's `g2-microphone` entry (docs/91 B-4: the physical
G2 microphone stays disabled) — nothing in a normal build calls `audioControl(true, …)`
(pinned by `g2-app/tests/m13-release.test.ts`: the voice gate needs the loopback-only
`?voice=sim` kit flag, which a deployed origin can never set).

### 2.3 Network permission and origin whitelist — REQUIRED for Till (S5, S4)

S5 ("The two gates"): "Every outgoing request has to clear **both** checks: … The destination
domain must be in your `app.json` `network` permission `whitelist`. The Even Realities App
enforces it before the request ever leaves the WebView. **Anything not in the whitelist is
blocked — no traffic generated at all.**" Entries: "One whitelist entry per origin. Use the
full origin (`https://api.example.com`) — bare hostnames and wildcards aren't supported.
HTTPS in production." S4 permission table: `whitelist` is `network`-only, optional, defaults `[]`.
S6 privacy rubric: "Backend service domains, if any, are documented and traceable to the
developer."

The probe manifest declared **no** `network` permission at all, so a packaged build would have
been unable to reach its backend on device. The release manifest adds:

```json
{ "name": "network",
  "desc": "Pairs the glasses with the merchant's Till demo backend (one operator-hosted HTTPS origin), mirrors orders live, and settles TON testnet payment requests. No other origin is contacted.",
  "whitelist": ["https://till-backend.example.com"] }
```

**The whitelist origin is a placeholder — OPERATOR DECISION (see §4).** The app embeds
`VITE_API_BASE_URL` at build time and the whitelist must name exactly that origin.

### 2.4 Packing (S1 `pack --help` + pack flow, S4)

- `evenhub pack <manifest> <project> [-o out] [--sdk-ver <v>]` builds a `.ehpk` from the
  manifest plus the built output folder. Ordinary packing needs **no credentials**; only
  `--check` (package-id availability) is an authenticated request.
- Offline behaviour (S4 "Offline and pre-0.0.13 SDKs"): if the registry is unreachable the CLI
  warns and falls back to the **bundled** SDK→floor map, which covers 0.0.16 → 2.2.10 (S1 `tL`).
  Verified: packing with `EVENHUB_NPM_REGISTRY` pointed at a dead host produced a
  byte-identical `.ehpk` to the online pack (same sha256), including with `--sdk-ver 0.0.16`.
- The `.ehpk` container is produced by the bundled WASM packer (`ehpkg`, magic `EHPK`);
  it is not a zip.

### 2.5 Store listing / QA requirements (S6, S1 create/update)

- Listing completeness gates the Submit button: developer information, **product
  screenshots**, permission information and the **app icon** (S6 state machine note).
- Icon: 24×24 PNG ≤ 1 MB; every pixel fully transparent or opaque `#F4F4F4`; lit pixels
  form raster-aligned 2×2 blocks (S1 "Icon rules"); both foreground and background supplied;
  monochrome/greyscale only (S6).
- Screenshots must match what the app actually renders; capture via the simulator's
  screenshot function (S6; S3/S8: the simulator exports the 576×288 RGBA glasses framebuffer).
- CLI listing limits (S1 `create`/`update`): name 1–20 chars, tagline 1–50, description
  1–2000 (Unicode code points); `upload` changelog required, ≤ 500 chars; release notes are
  1–3 lines per locale (S6).
- First-run: never a black screen; setup remembered across launches (S6).
- CORS: the whitelist is **not** a CORS bypass — the operator's backend must send correct
  `Access-Control-Allow-Origin` etc. (S5, S6).
- Exit: root-page double-tap must call `shutDownPageContainer(1)` (system exit dialog);
  mode 0 or a custom in-app exit on the root page is rejected (S6). Till already does
  `shutDownPageContainer(1)` after `discard_draft` (src/sdk-bridge.ts).
- Privacy policy must cover **every** requested permission (S6) — see `privacy.md`.
- Locked-phone/beta behaviour and BLE/lifecycle checks require a **beta build on real
  hardware** (S6 "Test in the right mode") — physical-device items, listed in §5.

### 2.6 Version floors and toolchain currency (S7, S9, S2, S1)

| Package | Repo pin | Current per public docs/registry (2026-11-28) | Verdict |
|---|---|---|---|
| `@evenrealities/even_hub_sdk` | 0.0.16 | 0.0.16 (S7 "Current versions" 2026-09-24; S9 `dist-tags.latest` = 0.0.16) | current — no upgrade |
| `@evenrealities/evenhub-cli` | 0.2.0 | 0.2.0 (S7, shipped 2026-10-20) | current — no upgrade |
| `@evenrealities/evenhub-simulator` | 0.9.5 | 0.9.5 (S7, shipped 2026-09-01) | current — no upgrade |
| `min_app_version` (Even App floor) | 2.2.10 in `app.json` | 2.2.10 for SDK 0.0.16 (S9 npm `minAppVersion`; S1 bundled map) | equal to the floor — stamped unchanged |
| `min_sdk_version` | 0.0.16 | 0.0.14 is the reviewer-rubric minimum (S6); best practice is match-installed (S7) | compliant (newer than the minimum) |

## 3. Verified builds and artifacts (offline)

`npm run typecheck` (tsc --noEmit): PASS. `npm run build`: PASS. `npm run pack` (offline,
registry unreachable): PASS, `.ehpk` produced and stamped `min_app_version 2.2.10`.

| Artifact | Origin baked at build | Size (bytes) | sha256 |
|---|---|---|---|
| `out.ehpk` = `npm run pack` (default `VITE_API_BASE_URL`, loopback default) | `http://127.0.0.1:8000` | 129,246 | `318da2d9440616f50b88df3ad6131f228799931a7f1bc5f8983f3574e8336687` |
| `out-release.ehpk` (release shape: `VITE_API_BASE_URL=https://till-backend.example.com`, packed offline with `--sdk-ver 0.0.16`) | `https://till-backend.example.com` (placeholder) | 129,273 | `6fd1b15437f769d09d2b40013adcf8f8ea8cb0a0a3322ee9965b1c2716cd04ef` |

The offline pack, the offline pack with `--sdk-ver 0.0.16`, and the online pack are all
byte-identical for the same build input. Neither artifact is committed (`.gitignore` excludes
`dist/` and `*.ehpk`). **Neither artifact is submittable as-is**: the backend origin is not
final (docs/91 B-5, §4 below).

## 4. OPERATOR DECISIONS (flagged; not decided by this worker)

1. **Backend origin / network whitelist (docs/91 B-5).** The Quick Tunnel origin is ephemeral
   and must NOT go into a release package. The operator must choose the stable HTTPS origin,
   then (a) build with `VITE_API_BASE_URL=https://<stable-origin>`, (b) replace
   `"whitelist": ["https://till-backend.example.com"]` in `g2-app/app.json` with exactly that
   origin, and (c) re-pack. The whitelist placeholder is pinned by
   `tests/m13-release.test.ts` so it cannot be shipped silently.
2. **Package ID.** `com.till.g2probe` was kept (docs/91 B-4: keep unless requirements force
   otherwise; the requirements do not). The name is probe-shaped; the operator may prefer a
   release id (e.g. `com.till.merchant`) before first `create`. Availability of any id needs
   an authenticated `evenhub pack --check` or the portal (not performed — no sign-in).
3. **Portal-only listing fields.** Exact required screenshot count/aspect and any category
   field for the store listing are not published in the docs; they are portal form fields the
   operator sees at listing time (docs/91 B-7 covers the official-page confirmation).
4. **Icon.** No 24×24 icon exists yet. The portal offers a canvas (S1); drawing or
   commissioning the icon is an operator/manager step (`docs/m13-screenshots/` is the
   manager's area per FILE_OWNERSHIP).

## 5. Not verified (and why)

- **Physical G2 anything**: no hardware in this environment. The locked-phone, BLE,
  background/lifecycle and permission-prompt checks (S6) all require a beta build on a real
  device; they remain deferred (docs/91 §2.3).
- **Whether `wss://` needs its own whitelist entry.** The docs (S5) specify "one whitelist
  entry per origin" and show only `https://` examples; Till's WebSocket is derived from the
  same host (`wss://<origin>/ws`). It is unknown whether the Even-side check covers the
  derived `wss` scheme from the `https` origin entry. Must be confirmed with a beta build on
  device before submission; if blocked, add the `wss://<host>` entry and re-pack.
- **Even Hub availability of `com.till.g2probe`** (needs an account; no sign-in performed).
- **The store portal's exact listing form** (fields, screenshot count, category vocabulary):
  portal-only, operator confirms (docs/91 B-7).
- **Live `testnet-demo` backend locally**: by design it cannot run on this machine — the
  backend's config validation refuses non-public hosts for `testnet-demo`
  (`backend/app/config.py`: "testnet-demo requires a publicly reachable host"). The demo
  backend referenced by the package is TON **testnet only** (never mainnet), and its
  origin/ownership is the operator's.

## 6. The demo backend is TON testnet only

All store text in this directory says so, and never claims mainnet, real money, physical-G2
validation, or microphone/voice on physical glasses. Voice capture on the physical G2 is
disabled for this release (no `g2-microphone` permission; the voice gate stays closed in a
deployed build by code and by `tests/m13-release.test.ts`).
