"""docs/75: fixes for the Argon review of 59e28bd (F-1, F-2, F-3). Offline only."""
import pytest
from fastapi.testclient import TestClient

from app import assistant as a
from app import merchant_contracts as mc
from tests.test_m9_s1_safety import ALEX, BOB, FIVE, ROSTER, amount_only, model
from tests.test_m9_multi_merchant import auth, build_world


@pytest.mark.parametrize("context_kw", [{"client_customer": ALEX}, {"pending_customer": ALEX}])
@pytest.mark.parametrize("text", ["charge G five grams", "charge g 5 grams", "G, five grams", "charge just five grams",
                                  "charge now five grams", "charge um ok five grams", "charge so five grams"])
def test_f1_vocabulary_word_in_a_name_position_never_inherits(text, context_kw):
    assert not a.is_pure_correction(text), text
    decision = a.decide(model(amount_decimal="5"), text, ROSTER, a.AssistantContext(**context_kw))
    assert decision.kind == "clarify" and decision.amount == FIVE, (text, decision)
    assert all(c["customer_id"] != ALEX["customer_id"] for c in decision.candidates)


@pytest.mark.parametrize("text", ["five g", "5 g", "make it 5 g", "charge five grams", "charge it five grams",
                                  "charge um five grams", "Actually, make that five", "change it to five grams",
                                  "make it one gram", "um, sorry, charge three grams please"])
def test_f1_corrections_and_unit_g_after_a_number_still_merge(text):
    assert a.is_pure_correction(text), text
    amount = "1" if "one" in text else "3" if "three" in text else "5"
    assert amount_only(a.decide(model(amount_decimal=amount), text, ROSTER, a.AssistantContext(client_customer=ALEX)))


def test_f2_pending_amount_never_rides_on_a_read_only_question():
    ctx = a.AssistantContext()
    first = a.decide(model(amount_decimal="5"), "five grams", ROSTER, ctx)
    assert (first.reason, ctx.pending_amount) == ("MISSING_CUSTOMER", FIVE)
    query = model(intent="query", query="CUSTOMER_STATUS", query_customer="Sammy", spoken_customer="Sammy")
    second = a.decide(query, "Has Sammy paid?", ROSTER, ctx)
    assert second.kind == "clarify" and second.reason == "UNKNOWN_CUSTOMER"
    assert second.amount is None


def test_f2_bare_name_answering_who_should_pay_still_keeps_the_amount():
    ctx = a.AssistantContext(pending_amount=3_000_000_000)
    decision = a.decide(model(intent="unclear"), "Johann", ROSTER, ctx)
    assert decision.reason == "UNKNOWN_CUSTOMER" and decision.amount == 3_000_000_000


@pytest.mark.parametrize("raw, status", [(b"{not json", 400), (b"[1, 2]", 400), (b'{"display_name": "' + b"x" * 9000 + b'"}', 413)])
def test_f3_malformed_or_oversized_merchant_bodies_are_invalid_request(tmp_path, raw, status):
    app, _db, _clock, keys = build_world(tmp_path)
    with TestClient(app) as client:
        for route, headers in ((mc.ROUTE_PROFILE, auth(keys[1])), (mc.ROUTE_REGISTER, {})):
            response = client.post(route, content=raw, headers={**headers, "Content-Type": "application/json"})
            assert response.status_code == status, (route, response.text)
            assert response.json()["detail"]["code"] == "invalid_request"


def test_f3_unknown_fields_are_still_unsupported_field(tmp_path):
    app, _db, _clock, keys = build_world(tmp_path)
    with TestClient(app) as client:
        response = client.post(mc.ROUTE_PROFILE, json={"seller_id": 2}, headers=auth(keys[1]))
        assert (response.status_code, response.json()["detail"]["code"]) == (400, "unsupported_field")
