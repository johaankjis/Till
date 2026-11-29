/**
 * M7D progressive coarse-to-fine custom amount editor (docs/53 §2.2, docs/54).
 *
 * - deterministic gesture sequences for the docs/53 §2.1 targets (from 1.0 GRAM; opening the
 *   editor not counted, the final Click on [Use X GRAM] counted);
 * - snapping, clamping and no wraparound (BigInt nano arithmetic only);
 * - stage indication text, limit lines, Edit Again, Back, customer preservation;
 * - lens budgets for every editor state, capable and pre-M7C backends.
 */
import { describe, expect, it } from 'vitest'
import { auditLensRegion } from '../src/lens-view-model'
import {
  DEFAULT_MERCHANT_GATES,
  EDITOR_STAGE_STEP_NANO,
  editorStartNano,
  stepEditorValue,
  type EditorStage,
} from '../src/merchant-model'
import type { SnapshotMessage } from '../src/types'
import {
  HANDLE_32,
  boot,
  click,
  confirmFrame,
  createHarness,
  down,
  focusOf,
  open,
  screenOf,
  standardSnapshot,
  up,
  type Harness,
} from './m7b-helpers'

const G = (gram: string): string => {
  // Exact decimal GRAM -> nano string (test helper; string arithmetic, no floats).
  const [whole, frac = ''] = gram.split('.')
  return (BigInt(whole) * 1_000_000_000n + BigInt((frac + '000000000').slice(0, 9))).toString(10)
}

const CAPS = ['prepare_params', 'customers', 'list_orders', 'get_order']
function capable(overrides: Partial<SnapshotMessage> = {}): SnapshotMessage {
  return standardSnapshot({
    capabilities: CAPS,
    customers: [
      { customer_id: 1001, username: 'alex' },
      { customer_id: 1002, username: 'maria_coffee_roasters' },
      { customer_id: 1004, username: HANDLE_32 },
    ],
    ...overrides,
  })
}

const value = (h: Harness): string => h.app.getState().nav.stepper.valueNano
const stage = (h: Harness): EditorStage => h.app.getState().nav.stepper.stage
const editing = (h: Harness): boolean => h.app.getState().nav.stepper.editing
const view = (h: Harness) => h.app.getState().lensView

/** Hub -> presets -> [1 GRAM] -> hub -> presets -> [Custom Stepper...]: the editor opens at 1.0. */
function openAtOneGram(h: Harness): void {
  open(h, 'amount')
  open(h, 'preset:1000000000')
  expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
  open(h, 'amount')
  open(h, 'custom')
  expect(screenOf(h)).toBe('AMOUNT_CUSTOM')
  expect(value(h)).toBe(G('1'))
  expect(stage(h)).toBe('COARSE')
  expect(editing(h)).toBe(true)
}

type G1 = 'U' | 'D' | 'C'
function play(h: Harness, seq: readonly G1[]): void {
  for (const g of seq) {
    if (g === 'U') up(h)
    else if (g === 'D') down(h)
    else click(h)
  }
}
const rep = (g: G1, n: number): G1[] => Array.from({ length: n }, () => g)

describe('M7D snapping and clamping (pure, BigInt)', () => {
  it('COARSE snaps to the next / previous multiple of 5 GRAM', () => {
    expect(stepEditorValue(G('1'), 'COARSE', -1)).toBe(G('5'))
    expect(stepEditorValue(G('5'), 'COARSE', -1)).toBe(G('10'))
    expect(stepEditorValue(G('10'), 'COARSE', -1)).toBe(G('15'))
    expect(stepEditorValue(G('15'), 'COARSE', -1)).toBe(G('20'))
    expect(stepEditorValue(G('7.3'), 'COARSE', -1)).toBe(G('10'))
    expect(stepEditorValue(G('7.3'), 'COARSE', 1)).toBe(G('5'))
    expect(stepEditorValue(G('10'), 'COARSE', 1)).toBe(G('5'))
    expect(stepEditorValue(G('19.9'), 'COARSE', -1)).toBe(G('20'))
  })

  it('WHOLE snaps to the next / previous whole GRAM; TENTHS moves by exactly 0.1', () => {
    expect(stepEditorValue(G('7.3'), 'WHOLE', -1)).toBe(G('8'))
    expect(stepEditorValue(G('7.3'), 'WHOLE', 1)).toBe(G('7'))
    expect(stepEditorValue(G('7'), 'WHOLE', -1)).toBe(G('8'))
    expect(stepEditorValue(G('7'), 'WHOLE', 1)).toBe(G('6'))
    expect(stepEditorValue(G('7.3'), 'TENTHS', -1)).toBe(G('7.4'))
    expect(stepEditorValue(G('7.3'), 'TENTHS', 1)).toBe(G('7.2'))
    expect(stepEditorValue(G('19.9'), 'TENTHS', -1)).toBe(G('20'))
  })

  it('min edge (documented choice): Down below the first multiple clamps to the 0.1 GRAM minimum', () => {
    expect(stepEditorValue(G('4'), 'COARSE', 1)).toBe(G('0.1'))
    expect(stepEditorValue(G('5'), 'COARSE', 1)).toBe(G('0.1'))
    expect(stepEditorValue(G('0.7'), 'WHOLE', 1)).toBe(G('0.1'))
    expect(stepEditorValue(G('1'), 'WHOLE', 1)).toBe(G('0.1'))
    expect(stepEditorValue(G('0.2'), 'TENTHS', 1)).toBe(G('0.1'))
    // From the minimum, Up lands on the stage grid.
    expect(stepEditorValue(G('0.1'), 'COARSE', -1)).toBe(G('5'))
    expect(stepEditorValue(G('0.1'), 'WHOLE', -1)).toBe(G('1'))
    expect(stepEditorValue(G('0.1'), 'TENTHS', -1)).toBe(G('0.2'))
  })

  it('never wraps: Down at 0.1 and Up at 20 stay put in every stage', () => {
    for (const s of ['COARSE', 'WHOLE', 'TENTHS'] as const) {
      expect(stepEditorValue(G('0.1'), s, 1)).toBe(G('0.1'))
      expect(stepEditorValue(G('20'), s, -1)).toBe(G('20'))
    }
  })

  it('stage steps are exact nano strings', () => {
    expect(EDITOR_STAGE_STEP_NANO).toEqual({ COARSE: '5000000000', WHOLE: '1000000000', TENTHS: '100000000' })
  })

  it('start value: selection floored to tenths and clamped to 0.1..20, else 1.0 GRAM', () => {
    expect(editorStartNano(G('0.5'))).toBe(G('0.5'))
    expect(editorStartNano(G('12.4'))).toBe(G('12.4'))
    expect(editorStartNano('19999999999')).toBe(G('19.9')) // repeat-charge amount
    expect(editorStartNano('25000000000')).toBe(G('20'))
    expect(editorStartNano('50000000')).toBe(G('0.1'))
    expect(editorStartNano('0')).toBe(G('0.1'))
    expect(editorStartNano('')).toBe(G('1'))
    expect(editorStartNano('1.5')).toBe(G('1'))
    expect(editorStartNano(null)).toBe(G('1'))
  })
})

describe('M7D docs/53 §2.1 gesture targets from 1.0 GRAM', () => {
  const cases: Array<{ target: string; gestures: G1[] }> = [
    // 1.3: whole, tenths, +0.1 x3, done, Use
    { target: '1.3', gestures: ['C', 'C', ...rep('U', 3), 'C', 'C'] },
    // 20: 5, 10, 15, 20, whole, tenths, done, Use
    { target: '20', gestures: [...rep('U', 4), 'C', 'C', 'C', 'C'] },
    // 7.5: 5, whole, 6, 7, tenths, 7.1..7.5, done, Use
    { target: '7.5', gestures: ['U', 'C', 'U', 'U', 'C', ...rep('U', 5), 'C', 'C'] },
    // 12.4: 5, 10, whole, 11, 12, tenths, 12.1..12.4, done, Use
    { target: '12.4', gestures: ['U', 'U', 'C', 'U', 'U', 'C', ...rep('U', 4), 'C', 'C'] },
  ]
  const expectedCounts: Record<string, number> = { '1.3': 7, '20': 8, '7.5': 12, '12.4': 12 }

  for (const { target, gestures } of cases) {
    it(`${target} GRAM in ${expectedCounts[target]} gestures; [Use] saves exactly ${G(target)} nano`, () => {
      const h = createHarness()
      boot(h)
      open(h, 'new')
      openAtOneGram(h)
      expect(gestures).toHaveLength(expectedCounts[target])
      play(h, gestures.slice(0, -1))
      // Before the final Click: locked, [Use X GRAM] focused, showing exactly the target.
      expect(editing(h)).toBe(false)
      expect(focusOf(h)).toBe('use')
      expect(view(h).regions.primary.split('\n')[0]).toBe(`${target} GRAM`)
      play(h, gestures.slice(-1))
      expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
      expect(focusOf(h)).toBe('prepare')
      expect(h.app.getState().nav.selection.amountNano).toBe(G(target))
      expect(h.sent).toEqual([])
    })
  }
})

describe('M7D stage indication, limits and transitions', () => {
  function editorAt(snap: SnapshotMessage = standardSnapshot()): Harness {
    const h = createHarness()
    boot(h, snap)
    open(h, 'new')
    openAtOneGram(h)
    return h
  }

  it('status / footer per stage; Click advances COARSE -> WHOLE -> TENTHS -> locked', () => {
    const h = editorAt()
    expect(view(h).regions).toEqual({
      status: 'CUSTOM | STEP 5 GRAM',
      primary: '1 GRAM\nRange: 0.1 to 20 GRAM',
      footer: 'Up: 5 | Down: 0.1 GRAM\nClick: finer (1 GRAM)',
    })
    expect(view(h).rowIds).toEqual(['adjust'])
    click(h)
    expect(stage(h)).toBe('WHOLE')
    expect(view(h).regions).toEqual({
      status: 'CUSTOM | STEP 1 GRAM',
      primary: '1 GRAM\nRange: 0.1 to 20 GRAM',
      footer: 'Up: 2 | Down: 0.1 GRAM\nClick: finer (0.1 GRAM)',
    })
    click(h)
    expect(stage(h)).toBe('TENTHS')
    expect(view(h).regions).toEqual({
      status: 'CUSTOM | STEP 0.1 GRAM',
      primary: '1 GRAM\nRange: 0.1 to 20 GRAM',
      footer: 'Up: 1.1 | Down: 0.9 GRAM\nClick: done',
    })
    click(h)
    expect(editing(h)).toBe(false)
    expect(view(h).rowIds).toEqual(['use', 'edit', 'back'])
    expect(focusOf(h)).toBe('use')
    expect(view(h).regions.status).toBe('CUSTOM AMOUNT | LOCKED')
    expect(view(h).regions.footer).toBe('1/3 > [Use 1 GRAM]\nDown: [Edit Again]')
    expect(view(h).rowIds).not.toContain('step') // the Step row is gone
  })

  it('at a limit the second primary line says Max 20 GRAM / Min 0.1 GRAM (never silent, never wraps)', () => {
    const h = editorAt()
    for (let i = 0; i < 6; i += 1) up(h)
    expect(value(h)).toBe(G('20'))
    expect(view(h).regions.primary).toBe('20 GRAM\nMax 20 GRAM')
    expect(view(h).regions.footer).toBe('Up: max | Down: 15 GRAM\nClick: finer (1 GRAM)')
    up(h)
    expect(value(h)).toBe(G('20'))
    for (let i = 0; i < 6; i += 1) down(h)
    expect(value(h)).toBe(G('0.1'))
    expect(view(h).regions.primary).toBe('0.1 GRAM\nMin 0.1 GRAM')
    expect(view(h).regions.footer).toBe('Up: 5 GRAM | Down: min\nClick: finer (1 GRAM)')
    down(h)
    expect(value(h)).toBe(G('0.1')) // no wrap to 20
    click(h)
    click(h)
    expect(view(h).regions.primary).toBe('0.1 GRAM\nMin 0.1 GRAM')
    expect(view(h).regions.footer).toBe('Up: 0.2 GRAM | Down: min\nClick: done')
  })

  it('each visit starts at COARSE (no persisted step) from the current selection', () => {
    const h = editorAt()
    click(h)
    click(h) // TENTHS
    up(h) // 1.1
    long(h) // Back while editing: lock, keep value
    open(h, 'use')
    expect(h.app.getState().nav.selection.amountNano).toBe(G('1.1'))
    open(h, 'amount')
    open(h, 'custom')
    expect(stage(h)).toBe('COARSE')
    expect(editing(h)).toBe(true)
    expect(value(h)).toBe(G('1.1'))
    expect(view(h).regions.status).toBe('CUSTOM | STEP 5 GRAM')
  })

  it('Edit Again restarts at COARSE from the locked value', () => {
    const h = editorAt()
    play(h, ['U', 'C', 'U', 'C', 'U', 'C']) // 5 -> 6 -> 6.1, locked
    expect(value(h)).toBe(G('6.1'))
    open(h, 'edit')
    expect(editing(h)).toBe(true)
    expect(stage(h)).toBe('COARSE')
    expect(value(h)).toBe(G('6.1'))
    expect(focusOf(h)).toBe('adjust')
    up(h)
    expect(value(h)).toBe(G('10'))
    down(h)
    down(h)
    expect(value(h)).toBe(G('0.1')) // 10 -> 5 -> min
  })

  it('[< Back to Presets] returns without saving; selection keeps the previous amount', () => {
    const h = editorAt()
    play(h, ['U', 'U', 'C', 'C', 'C']) // 10, locked
    open(h, 'back')
    expect(screenOf(h)).toBe('AMOUNT_PRESET')
    expect(h.app.getState().nav.selection.amountNano).toBe(G('1'))
    expect(h.sent).toEqual([])
  })

  it('gated Back (long press): while editing locks keeping the value on [Edit Again]; locked -> presets unsaved', () => {
    const h = createHarness({ gates: { longPress: true, menu: false } })
    boot(h)
    open(h, 'new')
    openAtOneGram(h)
    up(h) // 5
    h.app.handleLongPress()
    expect(screenOf(h)).toBe('AMOUNT_CUSTOM')
    expect(editing(h)).toBe(false)
    expect(value(h)).toBe(G('5'))
    expect(focusOf(h)).toBe('edit')
    h.app.handleLongPress()
    expect(screenOf(h)).toBe('AMOUNT_PRESET')
    expect(h.app.getState().nav.selection.amountNano).toBe(G('1'))
    expect(h.sent).toEqual([])
  })

  it('gates are unchanged: long press and menu stay off by default', () => {
    expect(DEFAULT_MERCHANT_GATES).toEqual({ longPress: false, menu: false })
  })

  it('double tap in the editor is the native exit path and sends nothing financial', () => {
    const h = editorAt()
    up(h)
    h.app.handleDoubleTapExit()
    expect(h.sent.filter(c => c.type === 'confirm' || c.type === 'cancel' || c.type === 'prepare_charge')).toEqual([])
  })
})

function long(h: Harness): void {
  h.app.handleLongPress()
}

describe('M7D customer preservation and exact amounts (capable backend)', () => {
  it('the chosen customer survives entering, editing, Edit Again, Back and Use; prepare carries the exact nano', () => {
    const h = createHarness({ gates: { longPress: true, menu: false } })
    boot(h, capable())
    open(h, 'new')
    open(h, 'customer')
    open(h, 'customer:1002')
    const chosen = { customerId: 1002, username: 'maria_coffee_roasters' }
    const check = () => expect(h.app.getState().nav.selection.customer).toEqual(chosen)
    open(h, 'amount')
    open(h, 'custom')
    check()
    play(h, ['U', 'U', 'C', 'U', 'U', 'C']) // 10 -> 12, TENTHS
    check()
    long(h) // Back while editing
    check()
    open(h, 'edit')
    check()
    play(h, ['C', 'C', ...rep('U', 4), 'C']) // 12.4 locked
    check()
    open(h, 'back') // to presets, unsaved
    check()
    open(h, 'custom')
    play(h, ['U', 'U', 'C', 'U', 'U', 'C', ...rep('U', 4), 'C'])
    expect(view(h).regions.primary.split('\n')[0]).toBe('12.4 GRAM')
    click(h) // [Use 12.4 GRAM]
    check()
    expect(screenOf(h)).toBe('NEW_CHARGE_HUB')
    expect(focusOf(h)).toBe('prepare')
    expect(h.app.getState().nav.selection.amountNano).toBe('12400000000')
    expect(h.sent).toEqual([])
    click(h) // [Prepare Draft ->]
    expect(h.sent).toEqual([{ type: 'prepare_charge', customer_id: 1002, amount_nano: '12400000000' }])
    h.app.handleConfirmDraft(confirmFrame('d-124', { customer: 'maria_coffee_roasters', amount_nano: '12400000000' }))
    expect(screenOf(h)).toBe('CONFIRM_CHARGE')
    expect(focusOf(h)).toBe('discard') // Discard-first
    expect(view(h).regions.primary).toBe('12.4 GRAM\n@maria_coffee_roasters')
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
  })

  it('pre-M7C backend: locked editor shows the capability note; prepare stays parameterless; card blocks the mismatch', () => {
    const h = createHarness()
    boot(h)
    open(h, 'new')
    openAtOneGram(h)
    play(h, ['C', 'U', 'C', 'C']) // 2, locked
    expect(view(h).regions.primary).toBe('2 GRAM\nServer: 0.5 GRAM only')
    click(h) // Use
    expect(h.app.getState().nav.selection.amountNano).toBe(G('2'))
    expect(view(h).regions.footer.split('\n')[1]).toBe('Server offers 0.5 GRAM only')
    click(h) // prepare
    expect(h.sent).toEqual([{ type: 'prepare_charge' }])
    h.app.handleConfirmDraft(confirmFrame('d-old'))
    expect(screenOf(h)).toBe('CONFIRM_BLOCKED')
    expect(h.sent.some(c => c.type === 'confirm')).toBe(false)
  })
})

describe('M7D lens budgets for every editor state (capable and pre-M7C)', () => {
  for (const [label, snap] of [
    ['pre-M7C', standardSnapshot()],
    ['capable', capable()],
  ] as const) {
    it(`${label}: every value in every stage, at both limits and locked, fits 1 / 2 / 2 lines and 28 chars`, () => {
      const seen = new Set<string>()
      const h = createHarness()
      boot(h, snap)
      open(h, 'new')
      openAtOneGram(h)
      const check = () => {
        const v = view(h)
        expect(v.budgetViolations).toEqual([])
        expect(auditLensRegion('status', v.lines.status)).toEqual([])
        expect(auditLensRegion('primary', v.lines.primary)).toEqual([])
        expect(auditLensRegion('footer', v.lines.footer)).toEqual([])
        expect(v.lines.status).toHaveLength(1)
        expect(v.lines.primary).toHaveLength(2)
        expect(v.lines.footer).toHaveLength(2)
        for (const line of [...v.lines.status, ...v.lines.primary, ...v.lines.footer]) {
          expect(line.text.length).toBeLessThanOrEqual(28)
        }
        seen.add(v.regions.status)
      }
      // Walk every tenth 0.1..20 in TENTHS (the longest footer texts) and the other stages.
      for (const s of ['COARSE', 'WHOLE', 'TENTHS'] as const) {
        while (stage(h) !== s) click(h)
        for (let i = 0; i < 200; i += 1) {
          check()
          down(h)
        }
        for (let i = 0; i < 200; i += 1) {
          check()
          up(h)
        }
        check()
      }
      click(h) // locked
      for (let i = 0; i < 3; i += 1) {
        check()
        down(h)
      }
      expect([...seen].sort()).toEqual(
        ['CUSTOM AMOUNT | LOCKED', 'CUSTOM | STEP 0.1 GRAM', 'CUSTOM | STEP 1 GRAM', 'CUSTOM | STEP 5 GRAM'].sort(),
      )
    })
  }
})
