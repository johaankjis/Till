import { StartUpPageCreateResult, waitForEvenAppBridge } from '@evenrealities/even_hub_sdk'
import { createG2Probe, type ProbeState } from './probe'

const statusEl = document.querySelector<HTMLDivElement>('#probe-status')

function renderCompanionStatus(state: ProbeState): void {
  if (!statusEl) return
  statusEl.textContent = [
    `startup: ${state.startupResult ?? 'pending'}`,
    `taps: ${state.tapCount} | scrolls: ${state.scrollCount} | page: ${state.pageIndex + 1}`,
    `last event: ${state.lastEventLabel}`,
    `audio frames observed: ${state.audio.framesReceived} (last: ${state.audio.lastByteLength ?? 'n/a'}B)`,
    `exited: ${state.exited}`,
  ].join('\n')
}

const bridge = await waitForEvenAppBridge()
const probe = createG2Probe(bridge, renderCompanionStatus)
const result = await probe.start()

console.log(
  'Till G2 Probe page created:',
  result === StartUpPageCreateResult.success ? 'success' : `failed (${result})`,
)

window.addEventListener('beforeunload', () => {
  probe.dispose()
})
