/**
 * M12 app-bar layout regression test (manager integration review of 4696157).
 *
 * With `?preview=1` the developer pill (`Developer mode · simulated glasses`, a
 * `white-space: nowrap` pill) made the single-line app bar overflow horizontally at
 * 640-660px (document scrollWidth 661 at a 640 viewport; the overflowing element was
 * `#dev-pill`). The M10 build only guarded <640px (where the bar wraps).
 *
 * Pure static check on the shipped stylesheet (same technique as
 * `m10-companion-html.test.ts`). The chosen fix for 640-1023px: the bar stays ONE row
 * (wrapping it would break the 41px sticky offsets shared by the app bar and the nav),
 * and the right group shrinks with its pills ellipsizing instead of overflowing the
 * document. Nothing clips a nav label; in prod (no developer pill) nothing shrinks.
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8')

/** The CSS inside the nth `@media` query with this condition (unformatted text). */
const mediaBlock = (query: string, occurrence = 0): string => {
  let at = -1
  for (let n = 0; n <= occurrence; n += 1) {
    at = html.indexOf(`@media ${query}`, at + 1)
    expect(at, `the stylesheet contains @media ${query} #${n}`).toBeGreaterThanOrEqual(0)
  }
  const open = html.indexOf('{', at)
  // Match braces from the first `{` of the media block to its closing `}`.
  let depth = 0
  for (let i = open; i < html.length; i += 1) {
    if (html[i] === '{') depth += 1
    if (html[i] === '}') {
      depth -= 1
      if (depth === 0) return html.slice(open, i)
    }
  }
  throw new Error(`unbalanced @media ${query}`)
}

describe('M12 app bar: no horizontal overflow with the developer pill at 640-1023px', () => {
  it('the right group shrinks and its pills ellipsize in the whole 640-1023 range', () => {
    const block = mediaBlock('(min-width: 640px) and (max-width: 1023px)')
    // The pill degradation: the pill becomes a block flex item with min-width 0,
    // overflow hidden and ellipsis (an inline-flex pill is itself a flex container,
    // where text-overflow never reaches the text), so the developer pill shrinks
    // instead of pushing the document wider than the viewport.
    expect(block).toMatch(/\.app-bar-right\s*\{\s*min-width:\s*0;\s*\}/)
    expect(block).toMatch(
      /\.app-bar-right \.pill\s*\{\s*display:\s*block;\s*min-width:\s*0;\s*overflow:\s*hidden;\s*text-overflow:\s*ellipsis;\s*\}/,
    )
    // The M10 column shell rule stays.
    expect(block).toMatch(/\.app-shell\s*\{\s*flex-direction:\s*column;/)
    // The bar itself keeps its single-row base layout (no wrap in this range), so the
    // sticky offsets (top: 41px on the nav) keep matching the bar height.
    expect(block).not.toMatch(/\.app-bar\s*\{[^}]*flex-wrap/)
  })

  it('keeps the original <640 wrap rules intact (no regression of the M10 fix)', () => {
    // The SECOND (max-width: 639px) block holds the app-bar wrap rules; the first is the nav bar.
    const block = mediaBlock('(max-width: 639px)', 1)
    expect(block).toMatch(/\.app-bar\s*\{\s*flex-wrap:\s*wrap;/)
    expect(block).toMatch(/\.app-bar-left\s*\{\s*flex:\s*1 1 0;\s*\}/)
    expect(block).toMatch(/\.app-bar-right\s*\{[^}]*flex-wrap:\s*wrap/)
  })

  it('does not clip nav labels: the 640-1023 tab row still wraps instead of scrolling', () => {
    const navBlock = mediaBlock('(max-width: 1023px)')
    expect(navBlock).toMatch(/\.nav-tabs\s*\{[^}]*flex-wrap:\s*wrap/)
    expect(navBlock).toMatch(/\.nav-tabs\s*\{[^}]*overflow-x:\s*visible/)
    expect(navBlock).toMatch(/\.nav-item\s*\{[^}]*white-space:\s*nowrap/)
  })

  it('the base app bar and pill styles are unchanged, and the LEFT side cannot overflow either', () => {
    // The base sticky bar keeps its layout; the ellipsis is strictly an
    // intermediate-width rule scoped to the app-bar pills (never the nav labels).
    expect(html).toMatch(/\.app-bar\s*\{[^}]*position:\s*sticky[^}]*justify-content:\s*space-between/)
    expect(html).toMatch(/id="dev-pill" class="pill pill-warning hidden"/)
    // The merchant name keeps its base ellipsis rule (a long name cannot overflow either).
    expect(html).toMatch(
      /\.app-bar-merchant\s*\{[^}]*overflow:\s*hidden;\s*text-overflow:\s*ellipsis;\s*white-space:\s*nowrap;\s*\}/,
    )
    // The BASE `.pill` rule (first occurrence) keeps nowrap text and gains no ellipsis;
    // the scoped intermediate-width rule is the only `.pill` rule that ellipsizes.
    const pillAt = html.indexOf('.pill {')
    const pillRule = html.slice(pillAt, html.indexOf('}', pillAt))
    expect(pillRule).toMatch(/white-space:\s*nowrap/)
    expect(pillRule).not.toContain('text-overflow')
    const pillEllipsis = html.match(/^[^\n]*\.pill\s*\{[^}]*text-overflow[^\n]*$/gm) ?? []
    expect(pillEllipsis.every(line => line.includes('.app-bar-right .pill'))).toBe(true)
    expect(pillEllipsis).toHaveLength(1)
    // The connection dot is not a pill: it never shrinks or hides (honest status).
    expect(html).toMatch(/\.conn-dot\s*\{[^}]*flex:\s*0 0 auto/)
  })
})
