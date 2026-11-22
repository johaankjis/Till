// Drives the official @deepgram/sdk (pinned 5.20.0) against a LOCAL MOCK to check its wire behaviour:
// auth header, query-string names, binary media frames, text control frames, message parsing.
// This validates the SDK's protocol usage offline; it says nothing about Deepgram service behaviour or latency.

import { DeepgramClient } from '@deepgram/sdk';
import { frames } from './synth-audio.mjs';

export async function sdkWireCheck({ baseUrl, pcm, frameBytes, query, apiKey = 'mock-not-a-real-key' }) {
  const dg = new DeepgramClient({ apiKey, baseUrl }); // key passed explicitly; env is not consulted
  const conn = await dg.listen.v1.connect(query);
  const types = [];
  const errors = [];
  let close = null;
  conn.on('message', (m) => types.push(m.type === 'Results' ? `Results:${m.is_final ? 'final' : 'interim'}${m.from_finalize ? ':from_finalize' : ''}` : m.type));
  conn.on('error', (e) => errors.push(String(e?.message ?? e)));
  conn.on('close', (e) => { close ??= e?.code ?? null; });
  conn.connect();
  await conn.waitForOpen();
  for (const f of frames(pcm, frameBytes)) { conn.sendMedia(f); await new Promise((r) => setTimeout(r, 1)); }
  conn.sendKeepAlive({ type: 'KeepAlive' });
  conn.sendFinalize({ type: 'Finalize' });
  conn.sendCloseStream({ type: 'CloseStream' });
  await new Promise((r) => { const t = setInterval(() => { if (types.includes('Metadata')) { clearInterval(t); r(); } }, 10); setTimeout(() => { clearInterval(t); r(); }, 2000); });
  conn.close(); // stop the SDK's ReconnectingWebSocket (auto-reconnect, up to 30 retries by default) so the process can exit
  return { types, errors, close };
}
