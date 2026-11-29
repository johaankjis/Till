"""Manager review: no ignored currency symbols or malformed model field types (parser v2)."""
import asyncio
import pytest
from app.charge_parser import OfflineChargeParser, extract_proposal
from app.voice_contracts import VoiceError

CUSTOMERS = [{'customer_id': 1001, 'username': 'alex'}]
EMPTY = {'customer': None, 'amount_nano': None, 'candidates': []}

@pytest.mark.parametrize('text', ['.5 gram to at Alex', '−12 gram to at Alex', '12₹ gram to at Alex', '12💵 gram to at Alex'])
def test_offline_grammar_does_not_drop_unrecognized_amount_symbols(text):
    result = asyncio.run(OfflineChargeParser().parse(text, CUSTOMERS))
    assert {k: result[k] for k in EMPTY} == EMPTY and result['message']

@pytest.mark.parametrize('intent', [[], {}, True, None])
def test_malformed_model_intent_is_a_safe_voice_error(intent):
    with pytest.raises(VoiceError):
        extract_proposal({'amount_decimal': '12', 'asset': 'GRAM', 'customer_username': 'alex',
                          'customer_candidates': [], 'intent': intent}, CUSTOMERS)

@pytest.mark.parametrize('text', ['12 dollars to at Alex', '12 USD to at Alex', '12 euro to at Alex'])
def test_live_parser_rejects_unsupported_currency_before_provider_call(text):
    from app.charge_parser import ClaudeChargeParser
    called = []
    async def transport(*args):
        called.append(True)
        raise AssertionError('Unsupported currency must not reach provider')
    parser = ClaudeChargeParser('fake-test-key', 'explicit-test-model', transport=transport)
    result = asyncio.run(parser.parse(text, CUSTOMERS))
    assert result == dict(EMPTY, message='Only GRAM charges are supported')
    assert not called
