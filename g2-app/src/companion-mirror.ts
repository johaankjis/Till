/**
 * Companion lens mirror renderer (`main.ts` `companion-lens-*` elements).
 *
 * Writes exactly the three region strings of the shared lens view model that the native
 * controller sends to containers 1/2/3, so the mirror and the glasses cannot diverge.
 */

import type { LensViewModel } from './lens-view-model'

export interface MirrorElement {
  textContent: string | null
  readonly classList: { toggle(token: string, force?: boolean): boolean }
}

export interface CompanionMirrorElements {
  readonly status: MirrorElement
  readonly primary: MirrorElement
  readonly footer: MirrorElement
}

export function renderCompanionMirror(
  elements: CompanionMirrorElements,
  view: LensViewModel,
  options: { fallbackActive: boolean },
): void {
  elements.status.textContent = view.regions.status
  elements.primary.textContent = view.regions.primary
  elements.footer.textContent = view.regions.footer
  elements.primary.classList.toggle(
    'confirm-card',
    !options.fallbackActive && view.styles.variant === 'confirm-card',
  )
  elements.status.classList.toggle('plain-fallback', options.fallbackActive)
  elements.primary.classList.toggle('plain-fallback', options.fallbackActive)
  elements.footer.classList.toggle('plain-fallback', options.fallbackActive)
}
