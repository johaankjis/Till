/**
 * M10 companion index.html structure tests (docs/77 §3.2/§4.1-§4.4).
 *
 * Static assertions on the shipped markup. They pin:
 * - the new companion shell (app bar with the ALWAYS-visible environment pill,
 *   connection dot, developer pill; tab navigation; onboarding view; the five
 *   dashboard panels; the detail panel);
 * - developer-mode gating WITHOUT ?preview=1: the developer view ships hidden +
 *   inert + aria-hidden, the dock ships hidden, and every legacy diagnostic
 *   section (with every element id main.ts binds) lives inside the developer
 *   view, never in the merchant views;
 * - the one developer-mode addition to merchant views: the mock payment action
 *   button exists ONLY inside the transaction detail panel and ships hidden;
 * - the frozen index.html assertions' subject matter stays intact: the masked
 *   pairing input, the voice preset data-text attributes, the demo presets, the
 *   animations control, and the "no long-press" wording.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8')

/** Everything between two markers (used to prove which section owns an element). */
const between = (start: string, end: string): string => {
  const a = html.indexOf(start)
  const b = html.indexOf(end, a)
  expect(a).toBeGreaterThanOrEqual(0)
  expect(b).toBeGreaterThan(a)
  return html.slice(a, b)
}

describe('M10 companion shell markup', () => {
  it('has the app bar with the always-visible environment pill, connection dot and developer pill', () => {
    expect(html).toContain('id="app-bar"')
    expect(html).toContain('id="env-pill"')
    expect(html).toContain('id="conn-dot"')
    expect(html).toContain('id="dev-pill"')
    expect(html).toMatch(/id="dev-pill" class="pill pill-warning hidden"/)
    // The environment pill is a live status region (§3.3: always visible).
    expect(html).toMatch(/id="env-pill"[\s\S]*?aria-live="polite"/)
  })

  it('has the tab navigation with the five dashboard tabs and the preview-only Developer tab', () => {
    const nav = between('id="main-nav"', '</nav>')
    for (const id of ['nav-overview', 'nav-transactions', 'nav-customers', 'nav-glasses', 'nav-settings']) {
      expect(nav).toContain(`id="${id}"`)
    }
    expect(nav).toContain('role="tablist"')
    expect(nav).toMatch(/id="nav-developer"[^>]*class="[^"]*hidden/)
    expect(nav).toContain('aria-controls="panel-overview"')
  })

  it('has the onboarding view with the three Welcome entries and every create-flow step', () => {
    const onboarding = between('id="view-onboarding"', '<!-- ================= Dashboard')
    expect(onboarding).toContain('Welcome to Till')
    expect(onboarding).toContain(
      'Take payments from your glasses. Customers pay from their own wallet; Till never holds funds.',
    )
    expect(onboarding).toContain('id="btn-ob-create"')
    expect(onboarding).toContain('id="btn-ob-key"')
    expect(onboarding).toContain('id="btn-ob-pair"')
    for (const step of ['Business', 'Wallet & time zone', 'Customers', 'Glasses', 'Done']) {
      expect(onboarding).toContain(step)
    }
    // One-time key reveal: the stored-key checkbox gates Continue (disabled by default).
    expect(onboarding).toContain('I stored this key somewhere safe')
    expect(onboarding).toMatch(/id="btn-ob-key-continue"[^>]*disabled/)
    expect(onboarding).toContain('Never enter a seed phrase or private key.')
    expect(onboarding).toContain('id="ob-tz-list"')
  })

  it('has all five dashboard panels with their widget anchors', () => {
    const dashboard = between('id="view-dashboard"', '<!-- ================= Developer view')
    for (const id of [
      'panel-overview',
      'overview-today',
      'overview-paid-count',
      'overview-awaiting',
      'overview-attention',
      'overview-recent',
      'overview-health',
      'panel-transactions',
      'tx-filters',
      'tx-list',
      'btn-load-earlier',
      'panel-customers',
      'customer-search',
      'customers-list',
      'invite-body',
      'panel-glasses',
      'glasses-pairing',
      'glasses-connection',
      'glasses-voice',
      'panel-settings',
      'settings-key-input',
      'settings-profile-form',
      'settings-wallet',
      'btn-settings-switch',
      'btn-settings-forget',
    ]) {
      expect(dashboard).toContain(`id="${id}"`)
    }
    // The exact capability explanations (§4.3 Glasses).
    expect(dashboard).toContain('Charges are confirmed on the glasses: Prepare, review, then Send.')
    expect(dashboard).toContain('Voice never sends or confirms a payment.')
    expect(dashboard).toContain('Double-tap exits Till.')
    expect(dashboard).toContain('Long press is not used.')
    expect(dashboard).toContain('The physical glasses microphone is not enabled in this build.')
  })
})

describe('M10 developer mode gating in the shipped markup (no ?preview=1)', () => {
  it('ships the developer view hidden + inert + aria-hidden by default', () => {
    expect(html).toMatch(
      /<section id="view-developer" class="view hidden" inert aria-hidden="true"/,
    )
  })

  it('ships the simulated glasses dock hidden by default', () => {
    expect(html).toMatch(/<aside id="developer-dock" class="developer-dock hidden"/)
    expect(html).toContain('id="dock-body"')
    expect(html).toContain('id="dock-slot-narrow"')
    expect(html).toContain('id="dock-toggle"')
  })

  it('contains every legacy diagnostic section and bound element id inside the developer view', () => {
    const developer = between('id="view-developer"', '</main>')
    const requiredIds = [
      'mode-banner',
      'connection-banner',
      'transport-warning',
      'exit-dialog-banner',
      'provenance-card',
      'badge-sdk-mode',
      'detail-sdk-mode',
      'badge-payment-mode',
      'detail-payment-mode',
      'badge-voice-mode',
      'detail-voice-mode',
      'preview-lens-card',
      'sim-lens-status',
      'sim-lens-primary',
      'sim-lens-footer',
      'sim-meta',
      'btn-tap',
      'btn-scroll-up',
      'btn-scroll-down',
      'btn-double-tap',
      'voice-preview-panel',
      'btn-run-sim-voice',
      'voice-sim-controls',
      'sim-voice-text',
      'btn-send-sim-pcm',
      'chk-auto-sim-pcm',
      'voice-status-box',
      'endpoint-info',
      'session-status',
      'pair-form',
      'pair-code-input',
      'btn-pair',
      'btn-reconnect-now',
      'btn-unpair',
      'btn-refresh-snapshot',
      'pair-feedback',
      'merchant-warning',
      'merchant-register-form',
      'merchant-name-input',
      'merchant-wallet-input',
      'merchant-tz-input',
      'btn-merchant-register',
      'merchant-register-feedback',
      'merchant-key-box',
      'merchant-key-text',
      'btn-copy-merchant-key',
      'btn-merchant-key-saved',
      'merchant-use-key-form',
      'merchant-key-input',
      'btn-merchant-use-key',
      'btn-merchant-lock',
      'merchant-console-feedback',
      'merchant-profile-box',
      'merchant-profile-text',
      'merchant-onboarding-link',
      'merchant-edit-form',
      'merchant-edit-name-input',
      'merchant-edit-tz-input',
      'merchant-code-box',
      'merchant-code-text',
      'btn-merchant-issue-code',
      'btn-merchant-pair-here',
      'btn-switch-merchant',
      'state-summary',
      'native-voice-status',
      'voice-metrics-box',
      'capture-stats-box',
      'chk-animations-enabled',
      'animations-status-text',
      'companion-lens-meta',
      'companion-lens-status',
      'companion-lens-primary',
      'companion-lens-footer',
      'btn-discard-draft',
      'btn-retry-confirm',
      'btn-restore-problems',
      'orders-container',
      'terminal-container',
      'problems-container',
      'demo-panel',
      'demo-mode-notice',
      'demo-tx-form',
      'demo-code-input',
      'demo-amount-input',
      'btn-demo-pay',
      'btn-use-selected-code',
      'demo-tx-result',
      'btn-demo-messages',
      'demo-messages-list',
    ]
    for (const id of requiredIds) {
      expect(developer).toContain(`id="${id}"`)
    }
  })

  it('keeps every simulated voice preset and demo preset inside the developer view', () => {
    const developer = between('id="view-developer"', '</main>')
    const voicePresets = [
      'Twelve gram to at Alex',
      'Twelve, no, fifteen gram to at Alex',
      'Three gram',
      '25 gram to at Alex',
      'send it',
      'go home',
      "show today's sales",
      'show pending payments',
      'show payment history',
      'show my customers',
      'show system status',
      'How much did I make today?',
      'How many payments are pending?',
      'Has Alex paid?',
      'Who are my customers?',
      'Is everything connected?',
      'Charge Alex three grams.',
      'Actually, make that five.',
      'Show me those payments.',
      'charge carol two grams',
    ]
    for (const text of voicePresets) {
      expect(developer).toContain(`data-text="${text}"`)
    }
    for (const nano of ['500000000', '300000000', '200000000', '600000000']) {
      expect(developer).toContain(`data-nano="${nano}"`)
    }
    // No voice/demo preset exists outside the developer view.
    const before = html.slice(0, html.indexOf('id="view-developer"'))
    expect(before).not.toContain('voice-preset')
    expect(before).not.toContain('demo-preset')
  })

  it('puts the ONLY developer-mode merchant-view addition inside the detail panel, hidden', () => {
    const detail = between('id="order-detail"', '</aside>')
    expect(detail).toContain('id="btn-detail-mock-pay"')
    expect(detail).toContain('Simulate customer payment (mock chain)')
    expect(detail).toMatch(/id="btn-detail-mock-pay"[^>]*class="[^"]*hidden/)
    // And it appears nowhere else.
    const count = html.split('btn-detail-mock-pay').length - 1
    expect(count).toBe(1)
  })
})

describe('M10 frozen index.html assertions stay satisfied (m4/lens suites unedited)', () => {
  it('keeps the masked pairing input, the no-long-press wording and the lens caption', () => {
    expect(html).toMatch(/id="pair-code-input"[\s\S]*?type="password"/)
    expect(html).toMatch(/id="pair-code-input"[\s\S]*?autocomplete="one-time-code"/)
    expect(html).toContain('Long-Press &'+'amp; Contextual Menu = intentionally unbound')
    expect(html).toContain('Uncalibrated Until Mac Native Simulator')
    expect(html).toContain('--lens-bg: #000000')
  })

  it('keeps the companion Animations control and the lens CSS constraints', () => {
    expect(html).toContain('id="chk-animations-enabled"')
    expect(html).toContain('id="animations-status-text"')
    const lensFrameIndex = html.indexOf('.lens-frame')
    const mediaQueryIndex = html.indexOf('@media (prefers-reduced-motion: reduce)')
    expect(lensFrameIndex).toBeGreaterThan(0)
    expect(mediaQueryIndex).toBeGreaterThan(lensFrameIndex)
    const lensCssSlice = html.slice(lensFrameIndex, mediaQueryIndex)
    expect(lensCssSlice).not.toContain('font-weight: 600')
    expect(lensCssSlice).not.toContain('1px dashed')
    expect(lensCssSlice).not.toContain('rgba(89, 255, 122')
    expect(lensCssSlice).toContain('font-weight: 400')
    expect(lensCssSlice).toContain('padding: 0 1.3889%')
  })

  it('carries the M10 design tokens exactly (docs/77 §3.1) with dark-mode overrides', () => {
    for (const token of [
      '--c-bg: #F5F6F8',
      '--c-surface: #FFFFFF',
      '--c-surface-2: #EEF0F3',
      '--c-border: #E2E5EA',
      '--c-text: #0E1420',
      '--c-text-2: #4A5466',
      '--c-text-3: #687385',
      '--c-accent: #2F4FD8',
      '--c-accent-ink: #FFFFFF',
      '--c-success: #11734F',
      '--c-warning: #9A5A00',
      '--c-danger: #B42318',
      '--c-neutral: #687385',
    ]) {
      expect(html).toContain(token)
    }
    const dark = between('@media (prefers-color-scheme: dark)', '.app-bar {')
    expect(dark).toContain('--c-bg: #0B0D10')
    expect(dark).toContain('--c-accent: #8EA6FF')
    expect(dark).toContain('--c-success: #45CF94')
    expect(dark).toContain('--c-warning: #F2B75A')
    expect(dark).toContain('--c-danger: #FF7A70')
    expect(dark).toContain('--shadow-card: none')
    expect(html).toContain('prefers-reduced-motion: reduce')
    expect(html).not.toMatch(/src=("|')https?:/) // no remote assets, works offline
    expect(html).not.toMatch(/@import\s+url/) // no external stylesheets/web fonts
    expect(html).not.toMatch(/font-family:\s*url/) // no font URLs
  })

  it('uses system font stacks only and the exact type scale anchors', () => {
    expect(html).toContain(
      '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
    )
    expect(html).toContain('ui-monospace, "SF Mono", Menlo, Consolas, monospace')
    expect(html).toContain('font-size: 40px') // hero amount
    expect(html).toContain('font-size: 28px') // onboarding title
    expect(html).toContain('font-variant-numeric: tabular-nums')
  })

  it('keeps responsive breakpoints: sidebar, top tabs, bottom bar, dock, detail sheet', () => {
    expect(html).toContain('@media (max-width: 1023px)')
    expect(html).toContain('@media (max-width: 639px)')
    expect(html).toContain('@media (max-width: 1279px)')
    expect(html).toContain('flex: 0 0 232px')
    expect(html).toContain('env(safe-area-inset-bottom')
    expect(html).toContain('min-height: 44px')
    expect(html).toContain('max-width: 1120px')
  })
})
