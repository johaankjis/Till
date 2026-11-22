/**
 * Exact decimal-string / BigInt monetary arithmetic for Till (1 GRAM = 1,000,000,000 nano).
 *
 * Floating-point `Number` arithmetic is strictly avoided for all money values.
 */

export const NANO_DECIMALS = 9
export const NANO_PER_GRAM = 1_000_000_000n

const UNSIGNED_INT_RE = /^\d+$/
const DECIMAL_GRAM_RE = /^(\d+)(?:\.(\d+))?$/

export function isValidNanoString(value: unknown): value is string {
  return typeof value === 'string' && UNSIGNED_INT_RE.test(value)
}

export function parseNano(value: string): bigint {
  if (!isValidNanoString(value)) {
    throw new Error(`Invalid nano decimal string: ${String(value)}`)
  }
  return BigInt(value)
}

export function isPositiveNano(value: string): boolean {
  return parseNano(value) > 0n
}

export function compareNano(a: string, b: string): -1 | 0 | 1 {
  const left = parseNano(a)
  const right = parseNano(b)
  if (left < right) return -1
  if (left > right) return 1
  return 0
}

export function addNano(a: string, b: string): string {
  return (parseNano(a) + parseNano(b)).toString(10)
}

export function subNanoClampZero(a: string, b: string): string {
  const diff = parseNano(a) - parseNano(b)
  return (diff > 0n ? diff : 0n).toString(10)
}

/**
 * Formats a non-negative decimal-string nano amount into an exact decimal string.
 * Examples:
 * - "0" -> "0" (or "0 GRAM")
 * - "500000000" -> "0.5" (or "0.5 GRAM")
 * - "500000001" -> "0.500000001"
 * - "12345678901234567890" -> "12345678901.23456789"
 */
export function formatGram(
  nano: string,
  options?: { includeAsset?: boolean; asset?: string },
): string {
  const amount = parseNano(nano)
  const whole = amount / NANO_PER_GRAM
  const frac = amount % NANO_PER_GRAM

  let formatted: string
  if (frac === 0n) {
    formatted = whole.toString(10)
  } else {
    const padded = frac.toString(10).padStart(NANO_DECIMALS, '0')
    const trimmed = padded.replace(/0+$/, '')
    formatted = `${whole.toString(10)}.${trimmed}`
  }

  if (options?.includeAsset) {
    const asset = options.asset ?? 'GRAM'
    return `${formatted} ${asset}`
  }
  return formatted
}

/**
 * Parses a decimal GRAM string (up to 9 fractional digits, e.g. "0.5" or "1.25")
 * into a canonical non-negative nano decimal string using pure string/BigInt math.
 */
export function parseDecimalGramToNano(input: string): string {
  const trimmed = input.trim()
  const match = DECIMAL_GRAM_RE.exec(trimmed)
  if (!match) {
    throw new Error('Amount must be a non-negative decimal number')
  }
  const wholePart = match[1]
  const fracPart = match[2] ?? ''
  if (fracPart.length > NANO_DECIMALS) {
    throw new Error(`Amount cannot have more than ${NANO_DECIMALS} decimal places`)
  }
  const paddedFrac = fracPart.padEnd(NANO_DECIMALS, '0')
  const nano = BigInt(wholePart) * NANO_PER_GRAM + BigInt(paddedFrac || '0')
  return nano.toString(10)
}
