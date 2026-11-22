"""Operator-approved Deepgram check using a consented PCM file; never prints speech/keys.

No files, credentials or services are accessed without both authorization flags.
This verifies the Python adapter independently of native G2 capture and never
creates a charge/order. Playback is deliberately rebuffered at 20 ms; it does not
claim observed G2 chunk cadence. No resampling or model fallback is performed.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from .live import secret_file
from .voice_contracts import AudioFormat
from .stt import DeepgramSTTAdapter


def load_sample(sample_path, manifest_path):
    try:
        with open(manifest_path,'rb') as handle:raw=handle.read(16385)
        if len(raw)>16384:raise ValueError()
        manifest=json.loads(raw)
        expected={'encoding':'pcm_s16le','sample_rate_hz':16000,'channels':1,
                  'sample_width_bits':16,'container':'none','byte_order':'little'}
        if any(manifest.get(k)!=v for k,v in expected.items()):raise ValueError()
        if manifest.get('conversion')!={'applied':False,'steps':[]}:raise ValueError()
        source=manifest.get('provenance',{})
        if (source.get('kind') not in ('browser-mic','even-simulator','g2-device-glasses-mic','g2-device-phone-mic')
                or not isinstance(source.get('evidence'),str) or not source['evidence'].strip()):raise ValueError()
        with open(sample_path,'rb') as handle:pcm=handle.read(960001)
        if not pcm or len(pcm)>960000 or len(pcm)%2:raise ValueError()
        return pcm,source['kind']
    except (OSError,ValueError,TypeError,AttributeError):
        raise ValueError('Provide consented raw PCM s16le/16000Hz/mono, <=30 seconds, and an exact source manifest with evidence and no conversion') from None


async def check(adapter,pcm):
    final_nonempty=False
    def_result={'partial_events':0,'final_events':0}
    async def event(e):
        nonlocal final_nonempty
        def_result['final_events' if e.final else 'partial_events']+=1
        final_nonempty=final_nonempty or (e.final and bool(e.text.strip()))
    session=await adapter.start(AudioFormat(),event)
    try:
        for offset in range(0,len(pcm),640):
            await session.feed(pcm[offset:offset+640])
            await asyncio.sleep(len(pcm[offset:offset+640])/32000)
        await session.finish()  # strict from_finalize ack after callback delivery
        if not final_nonempty:raise ValueError('No nonempty final transcript')
        result={'status':'passed','scope':'Deepgram adapter connection, final transcript and strict finalization only; no native capture or parser/order proof',
                'simulation':False,'playback_frame_ms':20,**def_result}
    finally:
        await session.close()
    result['metrics_ms']=session.metrics
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorize-paid-api',action='store_true')
    parser.add_argument('--consented-audio',action='store_true')
    parser.add_argument('--deepgram-key-file')
    parser.add_argument('--sample')
    parser.add_argument('--manifest')
    args=parser.parse_args(argv)
    if not args.authorize_paid_api or not args.consented_audio:
        print(json.dumps({'status':'blocked','reason':'Separate operator paid-API approval and consented audio acknowledgement required; no files or services accessed'}))
        return 2
    if not all((args.deepgram_key_file,args.sample,args.manifest)):
        print(json.dumps({'status':'blocked','reason':'Supply explicit Deepgram key file, PCM sample and exact manifest'}))
        return 2
    try:
        pcm,source=load_sample(args.sample,args.manifest)
        key=secret_file(args.deepgram_key_file,'Deepgram key')
        result=asyncio.run(check(DeepgramSTTAdapter(key),pcm))
        result['audio_source']=source
        print(json.dumps(result))
        return 0
    except Exception:
        print(json.dumps({'status':'failed','reason':'Speech check failed; verify private key file, exact consented PCM manifest, account/model/quota and strict finalization acknowledgement. No transcript or provider details retained.'}))
        return 1


if __name__=='__main__':raise SystemExit(main())
