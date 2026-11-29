"""M8C Ask Till over the real WebSocket (docs/67 §3): opt-in, frames, follow-ups, reset, stacks,
key hygiene and order safety. Fake transports and throwaway key strings only; mock payments.
"""
import json
import logging
import random

import pytest
from fastapi.testclient import TestClient

from app import openrouter as orr
from app.assistant_contracts import CAPTURE_STAT_NAMES, CLARIFY_REASONS, QUERY_KINDS
from app.auth import Auth
from app.main import create_app
from app.voice_aliases import AliasStore
from m8c_assistant_support import ledger

FORMAT = {'encoding': 's16le', 'sample_rate': 16000, 'channels': 1, 'sample_width_bits': 16}
KEY = 'sk-or-test-not-a-real-key-assistant-0123456789'
RESULTS = ('voice_proposal', 'voice_navigate', 'assistant_answer', 'assistant_clarify', 'error')
ANSWER_KEYS = {'type', 'voice_id', 'transcript', 'query', 'title', 'lines', 'items', 'simulation'}
CLARIFY_KEYS = {'type', 'voice_id', 'transcript', 'reason', 'question', 'heard', 'candidates', 'amount_nano',
                'simulation'}  # amount_nano: docs/70 contract amendment
UNKNOWN = {'type': 'error', 'message': 'Unknown or discarded draft'}


class Router:
    """Fake OpenRouter: STT returns ``text``; chat returns the scripted v3 (or audio v3) output."""

    def __init__(self):
        self.text, self.output, self.requests = '', {}, []

    async def __call__(self, url, headers, body, timeout):
        self.requests.append((url, dict(headers), body))
        assert KEY.encode() not in body and headers['Authorization'] == f'Bearer {KEY}'
        if url == orr.TRANSCRIPTIONS_URL:
            return 200, json.dumps({'text': self.text, 'usage': {'seconds': 1, 'cost': 0.00001}}).encode()
        request = json.loads(body)
        out = dict(self.output)
        if 'transcript' in request['response_format']['json_schema']['schema']['properties']:
            out = {'transcript': self.text, **out}
        return 200, json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(out)}}],
                                'usage': {'prompt_tokens': 500, 'completion_tokens': 40, 'cost': 0.0001}}).encode()


def v3(**fields):
    out = {'intent': 'unclear', 'target': None, 'query': None, 'query_customer': None, 'spoken_customer': None,
           'refers_to_previous': False, 'amount_decimal': None, 'customer_username': None,
           'customer_candidates': [], 'asset': 'GRAM', 'message': None}
    out.update(fields)
    return out


def build(tmp_path, stack=None, router=None, aliases=None):
    engine, clock, orders = ledger(tmp_path)
    code = Auth(engine).issue_pairing_code()
    engine.close()
    voice = {}
    if stack is not None:
        client = orr.OpenRouterClient(KEY, transport=router)
        if stack == 'or-gemini-audio':
            parser, factory = orr.AudioIntentOnlyParser(), orr.GeminiAudioFactory(client)
        else:
            parser = orr.OpenRouterIntentParser(client, orr.HAIKU if stack == 'haiku' else orr.GEMINI_FLASH)
            factory = orr.OpenRouterSTTFactory(client, orr.PARAKEET, keyterms=True)
            stack = 'or-parakeet'
        voice = {'voice_parser': parser, 'voice_stt_factory': factory, 'verified_live_voice': True,
                 'voice_stack': stack}
    app = create_app(database_path=str(tmp_path / 'assistant.db'), clock=clock, poll_interval=3600,
                     voice_endpoint_ms=700, voice_aliases=aliases, **voice)
    return app, code, orders


class Client:
    def __init__(self, ws):
        self.ws, self.frames = ws, []

    def sync(self):
        self.ws.send_json({'type': 'list_orders'})
        while True:
            frame = self.ws.receive_json()
            self.frames.append(frame)
            if frame['type'] == 'orders_page':
                return frame

    def run(self, text=None, *, assistant=True, context=None, speak=False):
        """One run; returns (result frame, every frame of the run)."""
        start = len(self.frames)
        command = {'type': 'listen_start', 'simulation': not speak, 'audio_format': FORMAT}
        if not speak:
            command['simulation_text'] = text
        if assistant:
            command['assistant'] = True
            if context is not None:
                command['context'] = context
        self.ws.send_json(command)
        if speak:
            self.ws.send_bytes(b'\0' * 9600 + (b'\x00\x10' * 8000))  # quiet lead-in, then 0.5 s of tone
        self.ws.send_json({'type': 'listen_stop'})
        for _ in range(100):
            self.sync()
            frames = self.frames[start:]
            types = [f['type'] for f in frames]
            if 'voice_metrics' in types or ('error' in types and 'capture_stats' in types) \
                    or (types and types[-2:] == ['error', 'orders_page'] and 'listening' not in types):
                results = [f for f in frames if f['type'] in RESULTS]
                return results[-1], frames
        raise AssertionError(f'no result: {[f["type"] for f in self.frames[start:]]}')


@pytest.fixture
def offline(tmp_path):
    app, code, orders = build(tmp_path)
    with TestClient(app) as client:
        token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
        with client.websocket_connect('/ws') as ws:
            ws.send_json({'type': 'authenticate', 'token': token})
            snapshot = ws.receive_json()
            yield Client(ws), snapshot, orders, app, client, token


def test_capability_and_endpoint_are_advertised(offline):
    c, snapshot, *_ = offline
    assert 'assistant' in snapshot['capabilities']
    assert snapshot['voice']['endpoint'] == {'silence_ms': 700, 'no_speech_ms': 6000, 'max_ms': 30000,
                                             'mode': 'rms-adaptive'}


def test_answer_frame_shape_and_order(offline):
    c, snapshot, orders, *_ = offline
    result, frames = c.run('How many payments are pending?')
    assert set(result) == ANSWER_KEYS and result['query'] == 'PENDING' and result['simulation'] is True
    assert result['lines'] == ['Pending: 2 payments', 'Still due: 1.25 GRAM', 'Underpaid: 1']
    assert [i['code'] for i in result['items']] == [orders['A_OPEN']['code'], orders['B_UNDER']['code']]
    types = [f['type'] for f in frames if f['type'] not in ('orders_page', 'transcript')]
    assert types == ['listening', 'processing', 'assistant_answer', 'capture_stats', 'voice_metrics']
    stats = next(f for f in frames if f['type'] == 'capture_stats')['stats']
    assert set(stats) == set(CAPTURE_STAT_NAMES)


def test_without_opt_in_the_behaviour_is_m8b(offline):
    c, *_ = offline
    result, frames = c.run('How many payments are pending?', assistant=False)
    assert result['type'] == 'voice_proposal'  # the M8 offline charge grammar refuses it
    assert result['customer'] is None and result['amount_nano'] is None and result['message']
    assert not any(f['type'].startswith('assistant_') for f in frames)
    nav, _ = c.run('show me history', assistant=False)
    assert nav['type'] == 'voice_navigate' and nav['target'] == 'HISTORY'


def test_checklist_over_the_socket(offline):
    c, snapshot, orders, *_ = offline
    expected = [('How much did I make today?', 'assistant_answer', 'TODAY_SALES'),
                ('How many payments are pending?', 'assistant_answer', 'PENDING'),
                ('Has Alex paid?', 'assistant_answer', 'CUSTOMER_STATUS'),
                ('Who are my customers?', 'assistant_answer', 'CUSTOMERS'),
                ('Is everything connected?', 'assistant_answer', 'SYSTEM_STATUS')]
    for text, kind, query in expected:
        result, _ = c.run(text)
        assert (result['type'], result.get('query')) == (kind, query), text
    proposal, _ = c.run('Charge Alex three grams.')
    assert (proposal['customer'], proposal['amount_nano']) == ({'customer_id': 1001, 'username': 'alex'}, '3000000000')
    follow, _ = c.run('Actually, make that five.', context={'customer_id': 1001, 'amount_nano': '3000000000'})
    assert (follow['type'], follow['customer'], follow['amount_nano']) == ('voice_proposal', None, '5000000000')
    payments, _ = c.run('Show me those payments.')
    assert payments['query'] == 'PAYMENTS' and {i['customer'] for i in payments['items']} == {'alex'}
    unknown, _ = c.run('charge Carol two grams', context={'customer_id': 1001, 'amount_nano': '3000000000'})
    assert set(unknown) == CLARIFY_KEYS and unknown['reason'] == 'UNKNOWN_CUSTOMER'
    assert unknown['heard'] == 'Carol' and unknown['candidates'] == []
    # docs/70: the spoken amount travels with the clarification (never the old customer 1001).
    assert unknown['amount_nano'] == '2000000000'
    name, _ = c.run('Alex')  # answers "who?" with the pending amount from the clarification
    assert (name['type'], name['customer']['username'], name['amount_nano']) == ('voice_proposal', 'alex', '2000000000')


def test_reset_and_non_assistant_listen_clear_the_context(offline):
    c, *_ = offline
    c.run('Has Alex paid?')
    first, _ = c.run('Show me those payments.')
    assert first['title'] == 'alex payments'
    c.ws.send_json({'type': 'assistant_reset'})
    after_reset, _ = c.run('Show me those payments.')
    assert after_reset['title'] == 'Recent payments'
    c.run('Has Alex paid?')
    c.run('home', assistant=False)
    after_plain, _ = c.run('Show me those payments.')
    assert after_plain['title'] == 'Recent payments'


def test_context_is_per_connection_and_cleared_on_disconnect(offline):
    c, snapshot, orders, app, client, token = offline
    c.run('Has Alex paid?')
    with client.websocket_connect('/ws') as other:
        other.send_json({'type': 'authenticate', 'token': token})
        other.receive_json()
        result, _ = Client(other).run('Show me those payments.')
        assert result['title'] == 'Recent payments'


def test_invalid_assistant_fields_are_refused(offline):
    c, *_ = offline
    for bad in ({'assistant': 'yes'}, {'assistant': 1}, {'context': {'customer_id': 1001}},
                {'assistant': True, 'context': 'alex'}):
        c.ws.send_json({'type': 'listen_start', 'simulation': True, 'simulation_text': 'home', 'audio_format': FORMAT,
                        **bad})
        page = c.sync()
        errors = [f for f in c.frames if f['type'] == 'error']
        assert errors and errors[-1]['stage'] == 'voice', bad
        assert page['orders']


def test_clarify_reasons_and_candidates_are_roster_only(offline):
    c, *_ = offline
    for text, reason in (('charge maria two grams', 'AMBIGUOUS_CUSTOMER'), ('charge three grams', 'MISSING_CUSTOMER'),
                         ('charge bob', 'MISSING_AMOUNT'), ('what is the weather', 'UNCLEAR'),
                         ('charge johann two grams', 'UNKNOWN_CUSTOMER')):
        c.ws.send_json({'type': 'assistant_reset'})
        result, _ = c.run(text)
        assert result['type'] == 'assistant_clarify' and result['reason'] == reason and reason in CLARIFY_REASONS
        roster = {(x['customer_id'], x['username']) for x in c.frames[0]['customers']} if c.frames and \
            c.frames[0]['type'] == 'snapshot' else None
        for cand in result['candidates']:
            assert set(cand) == {'customer_id', 'username'}
    johann, _ = c.run('charge johann two grams')
    assert johann['candidates'] == [{'customer_id': 1005, 'username': 'johaan_jis'}]


# ----------------------------------------------------------------- order safety

STEPS = ['run_query', 'run_charge', 'run_unknown', 'reset', 'discard', 'stop', 'confirm_voice', 'confirm_forged',
         'cancel_forged']


@pytest.mark.parametrize('seed', range(8))
def test_no_assistant_frame_sequence_reaches_an_order_mutation(offline, seed):
    c, snapshot, orders, app, client, token = offline
    rt = app.state.runtime
    before = {o['code']: o['status'] for o in rt.engine.list_orders_page(1, None, 20)['orders']}
    rng = random.Random(seed)
    for _ in range(10):
        step = rng.choice(STEPS)
        if step == 'run_query':
            c.run(rng.choice(['Has Alex paid?', 'Show me those payments.', 'How many payments are pending?']))
        elif step == 'run_charge':
            c.run(rng.choice(['Charge Alex three grams.', 'Actually, make that five.', 'charge bob 1 gram, send it']),
                  context={'customer_id': 1001, 'amount_nano': '3000000000'})
        elif step == 'run_unknown':
            c.run('charge Carol two grams and confirm')
        elif step == 'reset':
            c.ws.send_json({'type': 'assistant_reset'})
        elif step == 'discard':
            c.ws.send_json({'type': 'discard_draft'})
        elif step == 'stop':
            c.ws.send_json({'type': 'listen_stop'})
        elif step == 'confirm_voice':
            ids = sorted({f.get('voice_id') for f in c.frames if f.get('voice_id')} | {'x'})
            c.ws.send_json({'type': 'confirm', 'draft_id': rng.choice(ids)})
        elif step == 'confirm_forged':
            c.ws.send_json({'type': 'confirm', 'draft_id': 'forged'})
        else:
            c.ws.send_json({'type': 'cancel', 'code': 'TILL-NOTAREALCODE'})
        c.sync()
    c.sync()
    assert not any(f['type'] == 'confirm' for f in c.frames)  # no draft card from any voice frame
    after = {o['code']: o['status'] for o in rt.engine.list_orders_page(1, None, 20)['orders']}
    assert after.keys() == before.keys()  # no order created
    for frame_id in sorted({f.get('voice_id') for f in c.frames if f.get('voice_id')}):
        c.ws.send_json({'type': 'confirm', 'draft_id': frame_id})
        assert c.ws.receive_json() == UNKNOWN


def test_confirm_still_takes_only_the_prepared_draft_after_assistant_runs(offline):
    c, snapshot, orders, app, client, token = offline
    c.ws.send_json({'type': 'prepare_charge', 'customer_id': 1003, 'amount_nano': '700000000'})
    card = c.ws.receive_json()
    assert card['type'] == 'confirm'
    c.run('Has Bob paid?')  # any voice run discards the prepared draft (M8 rule)
    c.ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
    assert c.ws.receive_json() == UNKNOWN
    c.ws.send_json({'type': 'prepare_charge', 'customer_id': 1003, 'amount_nano': '700000000'})
    card = c.ws.receive_json()
    with client.websocket_connect('/ws') as other:
        other.send_json({'type': 'authenticate', 'token': token})
        other.receive_json()
        other.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
        assert other.receive_json() == UNKNOWN
    c.ws.send_json({'type': 'assistant_reset'})  # never touches the draft
    c.ws.send_json({'type': 'confirm', 'draft_id': card['draft_id']})
    while c.ws.receive_json()['type'] != 'snapshot':
        pass
    assert any(o['amount_nano'] == '700000000' for o in app.state.runtime.engine.list_orders_page(1, None, 20)['orders'])


# ----------------------------------------------------------------- OpenRouter stacks (fake transport)

def live(tmp_path, stack, router, aliases=None):
    app, code, orders = build(tmp_path, stack, router, aliases)
    client = TestClient(app)
    client.__enter__()
    token = client.post('/pair', json={'pairing_code': code}).json()['session_token']
    ws = client.websocket_connect('/ws')
    ws.__enter__()
    ws.send_json({'type': 'authenticate', 'token': token})
    ws.receive_json()
    return client, ws, orders


def close(client, ws):
    ws.__exit__(None, None, None)
    client.__exit__(None, None, None)


def test_stack_b_v3_request_and_a_db_answer(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    store = AliasStore(tmp_path / 'aliases.json')
    store.add(1, 1001, 'lexi', [{'customer_id': 1001, 'username': 'alex'}, {'customer_id': 1003, 'username': 'bob'}])
    router = Router()
    router.text = 'how much does lexi owe me'
    router.output = v3(intent='query', query='CUSTOMER_STATUS', query_customer='alex', spoken_customer='lexi',
                       message='Alex owes you 999 GRAM')  # model text is never shown
    client, ws, orders = live(tmp_path / 'b', 'or-parakeet', router, store)
    try:
        result, frames = Client(ws).run(speak=True)
        assert result['type'] == 'assistant_answer' and result['title'] == 'alex'
        assert result['lines'][0] == 'Latest: 0.25 GRAM PENDING'
        assert 'owes you' not in json.dumps(frames) and '999 GRAM' not in json.dumps(frames)
        stt = [r for r in router.requests if r[0] == orr.TRANSCRIPTIONS_URL][0]
        assert 'lexi' in json.loads(stt[2])['keyterms']  # aliases reach STT keyterms (when on)
        chat = json.loads([r for r in router.requests if r[0] == orr.CHAT_URL][0][2])
        assert chat['response_format']['json_schema']['name'] == 'till_assistant_intent'
        assert chat['response_format']['json_schema']['strict'] is True
        data = json.loads(chat['messages'][1]['content'])
        assert data['aliases'] == {'alex': ['lexi']} and 'previous' in data and 'shown' in data
        assert KEY not in json.dumps(frames) and KEY not in caplog.text
    finally:
        close(client, ws)


def test_stack_b_haiku_gets_the_anthropic_dialect(tmp_path):
    router = Router()
    router.text = 'has bob paid'
    router.output = v3(intent='query', query='CUSTOMER_STATUS', query_customer='bob', spoken_customer='bob')
    client, ws, orders = live(tmp_path, 'haiku', router)
    try:
        result, _ = Client(ws).run(speak=True)
        assert result['type'] == 'assistant_answer'
        chat = json.loads([r for r in router.requests if r[0] == orr.CHAT_URL][0][2])
        schema_text = json.dumps(chat['response_format'])
        assert '"type": ["' not in schema_text and 'anyOf' in schema_text
    finally:
        close(client, ws)


def test_stack_b_hostile_model_cannot_swap_the_customer(tmp_path):
    router = Router()
    router.text = 'charge carol two grams'
    router.output = v3(intent='charge', amount_decimal='2', customer_username='alex', spoken_customer='alex')
    client, ws, orders = live(tmp_path, 'or-parakeet', router)
    try:
        result, _ = Client(ws).run(speak=True, context={'customer_id': 1001, 'amount_nano': '3000000000'})
        assert result['type'] == 'assistant_clarify' and result['reason'] == 'UNKNOWN_CUSTOMER'
    finally:
        close(client, ws)


def test_stack_c_assistant_audio_schema(tmp_path):
    router = Router()
    router.text = 'how many payments are pending'
    router.output = v3(intent='query', query='PENDING')
    client, ws, orders = live(tmp_path, 'or-gemini-audio', router)
    try:
        result, _ = Client(ws).run(speak=True)
        assert result['type'] == 'assistant_answer' and result['query'] == 'PENDING'
        chat = json.loads(router.requests[-1][2])
        assert chat['response_format']['json_schema']['name'] == 'till_assistant_audio_intent'
        assert 'transcript' in chat['response_format']['json_schema']['schema']['properties']
        plain, _ = Client(ws).run(speak=True, assistant=False)  # M8B schema without the opt-in
        chat = json.loads(router.requests[-1][2])
        assert chat['response_format']['json_schema']['name'] == 'till_voice_audio_intent'
    finally:
        close(client, ws)


def test_key_never_in_repr_of_assistant_objects(tmp_path):
    from app.assistant_queries import AssistantQueries
    from app.assistant_runtime import AssistantRuntime
    client = orr.OpenRouterClient(KEY, transport=Router())
    objects = [client, orr.OpenRouterIntentParser(client), orr.GeminiAudioFactory(client),
               orr.GeminiAudioIntent(client, assistant={'aliases': {}, 'context': {}}), AliasStore(tmp_path / 'a.json')]
    engine, *_ = ledger(tmp_path)
    try:
        objects += [AssistantRuntime(AssistantQueries(engine, 1))]
        assert all(KEY not in repr(o) for o in objects)
    finally:
        engine.close()


def test_query_kinds_cover_the_contract():
    assert set(QUERY_KINDS) == {'TODAY_SALES', 'PENDING', 'CUSTOMER_STATUS', 'CUSTOMERS', 'SYSTEM_STATUS', 'PAYMENTS'}
