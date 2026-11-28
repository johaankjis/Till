/**
 * M10 companion inline-SVG icon set (docs/77 §3.1).
 *
 * One authored set, no icon fonts, no external sprites: every icon is a 20px inline
 * `<svg>` on the 24-unit viewBox, stroke 1.75, round caps/joins, `fill="none"`,
 * `currentColor` (it inherits the text colour). The strings contain MARKUP ONLY; they
 * are inserted with `innerHTML` and never interpolate any dynamic value, so they are
 * safe by construction.
 */

export type IconName =
  | 'overview'
  | 'transactions'
  | 'customers'
  | 'glasses'
  | 'settings'
  | 'developer'
  | 'wallet'
  | 'clock'
  | 'link'
  | 'check'
  | 'alert'
  | 'mic'
  | 'signal'
  | 'copy'
  | 'chevron'
  | 'close'
  | 'search'
  | 'logout'
  | 'arrow-left'
  | 'refresh'

const PATHS: Readonly<Record<IconName, string>> = Object.freeze({
  overview: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.75"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.75"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.75"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.75"/>',
  transactions: '<path d="M4 6.5h11.5"/><path d="M4 12h8.5"/><path d="M4 17.5h11.5"/><path d="M16.5 9.5l3.5 3.5-3.5 3.5"/>',
  customers: '<circle cx="12" cy="8" r="3.5"/><path d="M5.5 20c1.2-3.4 3.8-5.25 6.5-5.25S17.3 16.6 18.5 20"/>',
  glasses: '<circle cx="7.25" cy="14" r="3.25"/><circle cx="16.75" cy="14" r="3.25"/><path d="M10.5 14.2c.85-1 2.15-1 3 0"/><path d="M4 11.5L5.75 6.5H8"/><path d="M20 11.5L18.25 6.5H16"/>',
  settings: '<path d="M4 7h16"/><path d="M4 12h16"/><path d="M4 17h16"/><circle cx="14.25" cy="7" r="2.25"/><circle cx="8.25" cy="12" r="2.25"/><circle cx="15.75" cy="17" r="2.25"/>',
  developer: '<path d="M8.5 8.5L4.5 12l4 3.5"/><path d="M15.5 8.5l4 3.5-4 3.5"/><path d="M13.6 5.5l-3.2 13"/>',
  wallet: '<rect x="3.5" y="6.5" width="17" height="13" rx="2.5"/><path d="M3.5 10.5h17"/><path d="M15.5 15h2"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 1 0-5.66-5.66l-1.2 1.2"/><path d="M14 10a4 4 0 0 0-5.66 0l-3 3A4 4 0 1 0 11 18.66l1.2-1.2"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  alert: '<path d="M12 4.5L2.8 19.5h18.4L12 4.5z"/><path d="M12 10v4.5"/><path d="M12 17.4h.01"/>',
  mic: '<rect x="9.5" y="3.5" width="5" height="10" rx="2.5"/><path d="M6.5 11.5a5.5 5.5 0 0 0 11 0"/><path d="M12 17.5V20.5"/>',
  signal: '<path d="M5 16.5a1.4 1.4 0 1 0 .01 0"/><path d="M8 14a5 5 0 0 1 8 0"/><path d="M5 10.75a9.5 9.5 0 0 1 14 0"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M15 9V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h3"/>',
  chevron: '<path d="M9 5.5l6.5 6.5L9 18.5"/>',
  close: '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.75-4.75"/>',
  logout: '<path d="M14 4.5H7.5A2.5 2.5 0 0 0 5 7v10a2.5 2.5 0 0 0 2.5 2.5H14"/><path d="M16.5 8l4 4-4 4"/><path d="M20.5 12H10"/>',
  'arrow-left': '<path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/>',
  refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 3.5v3.5H16"/>',
})

/**
 * A complete inline `<svg>` string for `name`. Pure string assembly of static markup.
 * `class-name` is appended verbatim (callers pass fixed class strings only).
 */
export function renderIcon(name: IconName, className?: string): string {
  const cls = className !== undefined && className.length > 0 ? ` class="${className}"` : ''
  return (
    `<svg${cls} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"` +
    ' stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
    PATHS[name] +
    '</svg>'
  )
}

/** Every icon name, in declaration order (used by the tests to pin the minimum set). */
export const ICON_NAMES: readonly IconName[] = Object.freeze(Object.keys(PATHS) as IconName[])
