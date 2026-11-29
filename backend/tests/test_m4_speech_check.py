"""Speech check authorization and execution tested only with explicit offline doubles."""
import asyncio
import json
from unittest.mock import patch
import pytest
from app import speech_check
from app.voice_contracts import TranscriptEvent


def test_speech_cli_gate_precedes_all_file_and_transport_access(capsys):
    with patch('app.speech_check.load_sample') as sample, patch('app.speech_check.secret_file') as key, \
            patch('app.speech_check.DeepgramSTTAdapter') as adapter:
        assert speech_check.main([])==2
        assert speech_check.main(['--authorize-paid-api'])==2
        assert speech_check.main(['--authorize-paid-api','--consented-audio'])==2
        sample.assert_not_called();key.assert_not_called();adapter.assert_not_called()
    assert 'blocked' in capsys.readouterr().out


def test_real_sample_manifest_required_without_resampling(tmp_path):
    pcm=tmp_path/'sample.pcm';pcm.write_bytes(b'\0\0'*320)
    manifest=tmp_path/'manifest.json'
    data={'encoding':'pcm_s16le','sample_rate_hz':16000,'channels':1,'sample_width_bits':16,
          'container':'none','byte_order':'little','conversion':{'applied':False,'steps':[]},
          'provenance':{'kind':'browser-mic','evidence':'test fixture only, no real capture'}}
    manifest.write_text(json.dumps(data))
    assert speech_check.load_sample(pcm,manifest)==(pcm.read_bytes(),'browser-mic')
    for change in ({'sample_rate_hz':48000},{'provenance':{'kind':'simulated','evidence':'tone'}},
                   {'conversion':{'applied':True,'steps':['resample']}}):
        manifest.write_text(json.dumps(dict(data,**change)))
        with pytest.raises(ValueError):speech_check.load_sample(pcm,manifest)


@pytest.mark.parametrize('fail',[False,True])
def test_mock_adapter_check_closes_and_reports_no_transcript(fail):
    class Session:
        closed=False;metrics={'finalize_ms':1}
        async def feed(self,pcm):pass
        async def finish(self):
            if fail:raise ValueError('fixture failure')
            await self.event(TranscriptEvent('private fixture transcript',final=True))
        async def close(self):self.closed=True
    session=Session()
    class Adapter:
        async def start(self,fmt,event):session.event=event;return session
    if fail:
        with pytest.raises(ValueError):asyncio.run(speech_check.check(Adapter(),b'\0\0'))
    else:
        report=asyncio.run(speech_check.check(Adapter(),b'\0\0'))
        assert report['status']=='passed' and 'private fixture' not in json.dumps(report)
    assert session.closed
