"""Manager review: no ignored currency symbols or malformed model field types."""
import asyncio
import pytest
from app.charge_parser import OfflineChargeParser, extract
from app.voice_contracts import VoiceError

CUSTOMERS = [{'customer_id': 1001, 'username': 'alex'}]

@pytest.mark.parametrize('text', ['.5 gram to at Alex', '−12 gram to at Alex', '12₹ gram to at Alex', '12💵 gram to at Alex'])
def test_offline_grammar_does_not_drop_unrecognized_amount_symbols(text):
    with pytest.raises(VoiceError):
        asyncio.run(OfflineChargeParser().parse(text, CUSTOMERS))

@pytest.mark.parametrize('intent', [[], {}, True, None])
def test_malformed_model_intent_is_a_safe_voice_error(intent):
    with pytest.raises(VoiceError):
        extract({'amount_decimal': '12', 'asset': 'GRAM', 'customer_username': 'alex', 'intent': intent}, CUSTOMERS)

@pytest.mark.parametrize('text', ['12 dollars to at Alex', '12 USD to at Alex', '12 euro to at Alex'])
def test_live_parser_rejects_unsupported_currency_before_provider_call(text):
    from app.charge_parser import ClaudeChargeParser
    called = []
    async def transport(*args):
        called.append(True)
        raise AssertionError('Unsupported currency must not reach provider')
    parser = ClaudeChargeParser('fake-test-key', 'explicit-test-model', transport=transport)
    with pytest.raises(VoiceError):
        asyncio.run(parser.parse(text, CUSTOMERS))
    assert not called
