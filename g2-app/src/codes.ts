/**
 * Full-code preservation, collision-safe shortened suffix display references,
 * and ASCII-safe lens text helpers.
 *
 * Full codes (e.g. `TILL-7F3K9Q2M6R8X`) are ALWAYS retained internally and in all commands.
 * Shortened suffix references (e.g. `...2M6R8X`) are display-only and extend automatically
 * whenever two distinct full codes collide within a snapshot.
 */

const DEFAULT_SUFFIX_LENGTH = 6
const CODE_PREFIX = 'TILL-'

/**
 * Converts text into clean printable ASCII safe for unverified G2 LVGL firmware fonts.
 */
export function toAsciiSafe(input: string): string {
  return input
    .replace(/\u2026/g, '...')
    .replace(/\u00b7/g, '|')
    .replace(/\u2192/g, '->')
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201c\u201d]/g, '"')
    .replace(/[\u2013\u2014]/g, '-')
    .replace(/[^\x20-\x7e\n]/g, '?')
}

function suffixBody(fullCode: string): string {
  return fullCode.startsWith(CODE_PREFIX) ? fullCode.slice(CODE_PREFIX.length) : fullCode
}

function formatWithSuffixLength(fullCode: string, suffixLen: number): string {
  const body = suffixBody(fullCode)
  if (suffixLen >= body.length) {
    return fullCode
  }
  return `...${body.slice(body.length - suffixLen)}`
}

/**
 * Computes collision-safe ASCII display references for all distinct full codes in a snapshot.
 *
 * Rules (docs/05-payment-flow.md, docs/07-glasses-ui.md, docs/08-api-reference.md):
 * - Start with the final 6 characters prefixed by `...` (ASCII fallback for `…`).
 * - Repeated appearances of the SAME full code share the same reference and do not collide.
 * - Distinct full codes that collide at length `k` extend `k` until every distinct full code
 *   has a unique display reference, up to the full code itself if necessary.
 */
export function computeDisplayRefs(codes: Iterable<string>): Map<string, string> {
  const uniqueCodes = Array.from(
    new Set(
      Array.from(codes)
        .map(c => c.trim())
        .filter(c => c.length > 0),
    ),
  )

  const lengths = new Map<string, number>()
  for (const code of uniqueCodes) {
    lengths.set(code, DEFAULT_SUFFIX_LENGTH)
  }

  let changed = true
  while (changed) {
    changed = false
    const byCandidate = new Map<string, string[]>()
    for (const code of uniqueCodes) {
      const candidate = formatWithSuffixLength(code, lengths.get(code) ?? DEFAULT_SUFFIX_LENGTH)
      const list = byCandidate.get(candidate) ?? []
      list.push(code)
      byCandidate.set(candidate, list)
    }

    for (const group of byCandidate.values()) {
      if (group.length <= 1) continue
      for (const code of group) {
        const bodyLen = suffixBody(code).length
        const currentLen = lengths.get(code) ?? DEFAULT_SUFFIX_LENGTH
        if (currentLen < bodyLen) {
          lengths.set(code, currentLen + 1)
          changed = true
        }
      }
    }
  }

  const result = new Map<string, string>()
  for (const code of uniqueCodes) {
    const ref = formatWithSuffixLength(code, lengths.get(code) ?? DEFAULT_SUFFIX_LENGTH)
    result.set(code, toAsciiSafe(ref))
  }
  return result
}

/**
 * Returns the display reference for a full code using a precomputed map, or a standalone fallback.
 */
export function displayRefForCode(
  fullCode: string | null | undefined,
  displayRefs?: ReadonlyMap<string, string>,
  fallbackRef?: string | null,
): string | null {
  if (fullCode && fullCode.trim().length > 0) {
    const trimmed = fullCode.trim()
    const mapped = displayRefs?.get(trimmed)
    if (mapped) return mapped
    return toAsciiSafe(formatWithSuffixLength(trimmed, DEFAULT_SUFFIX_LENGTH))
  }
  if (fallbackRef && fallbackRef.trim().length > 0) {
    return toAsciiSafe(fallbackRef.trim())
  }
  return null
}
