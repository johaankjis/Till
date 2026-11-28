/**
 * M13 release gates (docs/91 §5: B-4 package, B-6 production-build hygiene; feature freeze).
 *
 * The RELEASE build shape is a remote HTTPS `VITE_API_BASE_URL` (the operator's stable
 * origin — docs/91 B-5) with no `?preview=1`, packaged under the release `app.json`.
 * These tests pin, for that shape AND for `?preview=1` against a testnet-mode snapshot:
 * - no mock payment control (`canSimulateCustomerPayment` / `canOfferMockActions`),
 * - no registration / "Create a merchant account" (`canOfferRegistration` — the only
 *   thing that ever shows the create entry, on a paired or unpaired backend),
 * - no developer control (preview mode off; the shipped developer view/nav/pill/dock
 *   stay hidden and inert — nothing but `?preview=1` lifts them),
 * - the voice gate stays closed: `voiceSimMode` is false on a non-loopback origin even
 *   with `?voice=sim`, so `audioControl(true, …)` is unreachable in a normal build and
 *   the removed `g2-microphone` permission matches the code,
 * - lens animations stay OFF by default (unchanged; the toggle remains opt-in).
 *
 * The release app.json is pinned exactly (B-4): name "Till", version "1.0.0",
 * package_id "com.till.g2probe", NO `g2-microphone`/`phone-microphone` permission, and
 * the `network` permission with a non-empty https-only origin whitelist — per the Even
 * Hub networking contract, a packaged WebView blocks any origin not whitelisted, so the
 * release package cannot reach its backend without it.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isPreviewMode, resolveRuntimeConfig } from '../src/config'
import {
  canOfferMockActions,
  canOfferRegistration,
  mockActionGateReason,
  verifyBackendMode,
  verifyUnpairedBackendMode,
  type BackendHealthFields,
  type SellerReadinessFields,
} from '../src/backend-mode'
import { canSimulateCustomerPayment, mockPaymentGateReason } from '../src/ui/dashboard-model'
import { loadAnimationsPreference, type StorageLike } from '../src/storage'
import { voiceGate } from '../src/merchant-model'
import type { SnapshotMessage } from '../src/types'

// ---------------------------------------------------------------------------
// Release fixtures
// ---------------------------------------------------------------------------

/** The release build's backend origin shape: remote, HTTPS, not loopback. */
const RELEASE_API_BASE_URL = 'https://till-backend.example.com'

const HEALTH_TESTNET: BackendHealthFields = { mode: 'testnet-demo', network: 'testnet', simulation: false }
const READINESS_TESTNET: SellerReadinessFields = {
  mode: 'testnet-demo',
  network: 'testnet',
  simulation: false,
  ready: true,
  watcherStatus: 'healthy',
}

const snapshot = (mode: string, simulation: boolean): SnapshotMessage =>
  ({
    type: 'snapshot',
    server_time: '2026-11-26T08:00:00Z',
    business_date: '2026-11-26',
    timezone: 'Asia/Dubai',
    watcher: { status: 'healthy', last_checked_at: '2026-11-26T08:00:00Z' },
    today: { count: 0, total_nano: '0' },
    open_orders: [],
    recent_terminal_orders: [],
    problems: [],
    mode,
    simulation,
    network: 'testnet',
  }) as SnapshotMessage

const SNAP_TESTNET = snapshot('testnet-demo', false)

/** The verified mode main.ts derives for an authenticated testnet session (all sources agree). */
const verifiedTestnet = () =>
  verifyBackendMode({
    connection: 'authenticated',
    snapshot: SNAP_TESTNET,
    health: HEALTH_TESTNET,
    readiness: READINESS_TESTNET,
  })

/** An empty origin-scoped storage: nothing ever persisted (fresh install). */
const emptyStorage = (): StorageLike => {
  const map = new Map<string, string>()
  return {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => void map.set(key, value),
    removeItem: key => void map.delete(key),
  }
}

// ---------------------------------------------------------------------------
// B-4: the release app.json
// ---------------------------------------------------------------------------

describe('M13 release app.json (B-4)', () => {
  const raw = readFileSync(resolve(process.cwd(), 'app.json'), 'utf8')
  const manifest = JSON.parse(raw) as {
    package_id: string
    edition: string
    name: string
    version: string
    min_app_version?: string
    min_sdk_version: string
    entrypoint: string
    permissions: Array<{ name: string; desc: string; whitelist?: string[] }>
    supported_languages: string[]
  }

  it('is the Till 1.0.0 release manifest on the probe package_id', () => {
    expect(manifest.name).toBe('Till')
    expect(manifest.version).toBe('1.0.0')
    // package_id is an OPERATOR DECISION (docs/91 B-4): kept from the probe unless the
    // operator renames it before submission. It must satisfy the evenhub-cli schema.
    expect(manifest.package_id).toBe('com.till.g2probe')
    expect(manifest.package_id).toMatch(/^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$/)
    expect(manifest.edition).toBe('202601')
    expect(manifest.min_sdk_version).toBe('0.0.16')
    expect(manifest.entrypoint).toBe('index.html')
    expect(manifest.supported_languages).toEqual(['en'])
    // min_app_version equals the SDK 0.0.16 floor (2.2.10): the CLI stamps it unchanged.
    expect(manifest.min_app_version).toBe('2.2.10')
    expect(manifest.version).toMatch(/^\d+\.\d+\.\d+$/)
    expect(manifest.min_app_version).toMatch(/^\d+\.\d+\.\d+$/)
  })

  it('passes the store review rules for the display name', () => {
    expect(manifest.name.length).toBeLessThanOrEqual(20)
    // Review auto-rejects names containing "Even" (case-insensitive impersonation rule).
    expect(manifest.name.toLowerCase()).not.toContain('even')
  })

  it('requests NO microphone permission (the physical G2 microphone stays disabled)', () => {
    const names = manifest.permissions.map(p => p.name)
    expect(names).not.toContain('g2-microphone')
    expect(names).not.toContain('phone-microphone')
    expect(raw).not.toContain('microphone')
    // Every permission still carries the human-readable reason the schema requires.
    for (const permission of manifest.permissions) {
      expect(permission.desc.length).toBeGreaterThanOrEqual(1)
      expect(permission.desc.length).toBeLessThanOrEqual(300)
    }
  })

  it('declares the network permission with a non-empty https-only origin whitelist', () => {
    const network = manifest.permissions.filter(p => p.name === 'network')
    expect(network).toHaveLength(1)
    const whitelist = network[0]?.whitelist ?? []
    expect(whitelist.length).toBeGreaterThanOrEqual(1)
    // The Even Hub WebView blocks any origin not whitelisted, so the release package is
    // dead without this entry. Each entry must be a full https origin (no path, no query).
    for (const entry of whitelist) {
      expect(entry.startsWith('https://')).toBe(true)
      const parsed = new URL(entry)
      expect(parsed.pathname).toBe('/')
      expect(parsed.search).toBe('')
      expect(parsed.hash).toBe('')
    }
    // OPERATOR DECISION (docs/91 B-5): the whitelist origin is a PLACEHOLDER. The operator
    // must replace it with the chosen stable HTTPS backend origin and re-pack before any
    // submission. The placeholder itself is pinned so a silent swap cannot slip in.
    expect(whitelist).toContain('https://till-backend.example.com')
  })
})

// ---------------------------------------------------------------------------
// B-6: the release runtime shape (remote HTTPS origin, no ?preview=1)
// ---------------------------------------------------------------------------

describe('M13 release runtime: remote HTTPS origin, no ?preview=1', () => {
  it('resolves to a production config with preview and voice sim both off', () => {
    const config = resolveRuntimeConfig({ VITE_API_BASE_URL: RELEASE_API_BASE_URL }, '')
    expect(config.apiBaseUrl).toBe(RELEASE_API_BASE_URL)
    expect(config.wsUrl).toBe('wss://till-backend.example.com/ws')
    expect(config.previewMode).toBe(false)
    expect(config.voiceSimMode).toBe(false)
    expect(config.isLoopback).toBe(false)
    expect(config.isInsecureRemote).toBe(false)
  })

  it('keeps the voice gate closed even with ?voice=sim (a deployed build ignores the kit flag)', () => {
    for (const search of ['', '?voice=sim', '?preview=1', '?preview=1&voice=sim']) {
      const config = resolveRuntimeConfig({ VITE_API_BASE_URL: RELEASE_API_BASE_URL }, search)
      expect(config.voiceSimMode, `search "${search}"`).toBe(false)
    }
    // The native gate flags main.ts passes to the flow are both derived from
    // voiceSimMode (src/main.ts), so the mic can never open on a remote origin.
    const config = resolveRuntimeConfig({ VITE_API_BASE_URL: RELEASE_API_BASE_URL }, '?voice=sim')
    const flow = {
      snapshot: { ...SNAP_TESTNET, capabilities: ['voice_proposal'], voice: { live_configured: true } },
      nativeVoiceGate: { verifiedFormatGate: config.voiceSimMode, liveBackendConfigured: config.voiceSimMode },
    }
    // Control: with every OTHER gate open (backend capability + live voice + bridge), the
    // kit flag is the only thing holding the mic closed on a deployed origin.
    expect(voiceGate(flow, true)).toEqual({ configured: false, reason: 'Needs ?voice=sim kit flag' })
    // The same flags on a loopback kit session DO open it, so this assertion can fail.
    const kitConfig = resolveRuntimeConfig({ VITE_API_BASE_URL: 'http://127.0.0.1:8000' }, '?voice=sim')
    const kitFlow = {
      snapshot: flow.snapshot,
      nativeVoiceGate: { verifiedFormatGate: kitConfig.voiceSimMode, liveBackendConfigured: kitConfig.voiceSimMode },
    }
    expect(voiceGate(kitFlow, true)).toEqual({ configured: true, reason: 'ok' })
  })

  it('keeps lens animations OFF by default (fresh install, corrupted store, or no storage)', () => {
    expect(loadAnimationsPreference(RELEASE_API_BASE_URL, emptyStorage())).toBe(false)
    expect(loadAnimationsPreference(RELEASE_API_BASE_URL, null)).toBe(false)
    const corrupted = emptyStorage()
    corrupted.setItem(
      `till.g2.animations.v1::${RELEASE_API_BASE_URL}`,
      '{not json at all',
    )
    expect(loadAnimationsPreference(RELEASE_API_BASE_URL, corrupted)).toBe(false)
  })
})

// ---------------------------------------------------------------------------
// B-6: the release gates — no mock payment, registration or developer control
// ---------------------------------------------------------------------------

describe('M13 release gates: no mock payment control, no registration, no developer controls', () => {
  it('verifies the testnet backend mode exactly as main.ts does (all three sources agree)', () => {
    expect(verifiedTestnet()).toEqual({ kind: 'testnet-demo' })
    // Pre-pair (unpaired) shape: the public /health fields alone.
    expect(verifyUnpairedBackendMode(HEALTH_TESTNET)).toEqual({ kind: 'testnet-demo' })
  })

  it('offers no registration or Create account against a testnet backend (paired or not)', () => {
    expect(canOfferRegistration(verifiedTestnet())).toBe(false)
    expect(canOfferRegistration(verifyUnpairedBackendMode(HEALTH_TESTNET))).toBe(false)
    // Fail closed: an unreachable or unverified backend offers even less.
    expect(canOfferRegistration(verifyUnpairedBackendMode(null))).toBe(false)
    expect(
      canOfferRegistration({ kind: 'unverified', reason: 'health_unverified' }),
    ).toBe(false)
  })

  it('offers no mock payment control without ?preview=1 — and none with it against testnet', () => {
    const verified = verifiedTestnet()
    // Production shape (no ?preview=1): every path is closed.
    expect(canOfferMockActions({ previewMode: false, hasSession: true, verified })).toBe(false)
    expect(canSimulateCustomerPayment({ previewMode: false, simulation: false, mode: 'testnet-demo', hasSession: true })).toBe(false)
    // WITH ?preview=1 against the same testnet-mode snapshot: developer mode alone still
    // cannot mock — the verified backend mode must be a simulation, and it is not.
    expect(canOfferMockActions({ previewMode: true, hasSession: true, verified })).toBe(false)
    expect(canSimulateCustomerPayment({ previewMode: true, simulation: false, mode: 'testnet-demo', hasSession: true })).toBe(false)
    // The reasons never read 'ok'.
    expect(mockActionGateReason({ previewMode: false, hasSession: true, verified })).not.toBe('ok')
    expect(mockActionGateReason({ previewMode: true, hasSession: true, verified })).not.toBe('ok')
    expect(
      mockPaymentGateReason({ previewMode: true, simulation: false, mode: 'testnet-demo', hasSession: true }),
    ).not.toBe('ok')
    // Without a paired session the developer buttons stay closed in every mode.
    expect(canOfferMockActions({ previewMode: true, hasSession: false, verified })).toBe(false)
  })

  it('never offers mock actions on an unverified backend (remote origin unreachable at boot)', () => {
    const unverified = { kind: 'unverified', reason: 'health_unverified' } as const
    expect(canOfferMockActions({ previewMode: false, hasSession: true, verified: unverified })).toBe(false)
    expect(canOfferMockActions({ previewMode: true, hasSession: true, verified: unverified })).toBe(false)
  })

  it('keeps developer controls off without ?preview=1 (only that flag ever lifts them)', () => {
    expect(isPreviewMode('')).toBe(false)
    expect(isPreviewMode(null)).toBe(false)
    expect(isPreviewMode('?preview=0')).toBe(false)
    expect(isPreviewMode('?voice=sim')).toBe(false)
    expect(isPreviewMode('?preview=1')).toBe(true)
    // The shipped markup (exactly what the .ehpk embeds) keeps every developer surface
    // hidden + inert by default; only the config.previewMode branch in src/main.ts lifts
    // these attributes, and that branch is pinned false above.
    const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8')
    expect(html).toMatch(/id="view-developer" class="view hidden" inert aria-hidden="true"/)
    expect(html).toMatch(/id="nav-developer" class="nav-item hidden"/)
    expect(html).toMatch(/id="dev-pill" class="pill pill-warning hidden"/)
    expect(html).toMatch(/id="developer-dock" class="developer-dock hidden"/)
  })
})
