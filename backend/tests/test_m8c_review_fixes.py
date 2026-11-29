"""docs/70: fixes for the Argon exact-commit review of d2ae585 (findings 1 and 2). Offline only."""
import pytest

from app import assistant as a
from app.assistant_grammar import OfflineAssistantGrammar

ALEX = {"customer_id": 1001, "username": "alex"}
ROSTER = [ALEX, {"customer_id": 1003, "username": "bob"}, {"customer_id": 1005, "username": "johaan_jis"},
          {"customer_id": 1006, "username": "maria_santos"}, {"customer_id": 1007, "username": "maria_coffee_roasters"},
          {"customer_id": 1008, "username": "sam_lee"}]


def model(**fields):
    """A v3 model output; by default it names NO customer (the 'prefer null over a guess' case)."""
    out = {"intent": "charge", "target": None, "query": None, "query_customer": None, "spoken_customer": None,
           "refers_to_previous": False, "amount_decimal": None, "customer_username": None,
           "customer_candidates": [], "asset": "GRAM", "message": None}
    out.update(fields)
    return out


@pytest.mark.parametrize("context_kw", [{"client_customer": ALEX}, {"pending_customer": ALEX}])
def test_finding1_model_omits_an_unknown_name_and_the_old_customer_never_stands_in(context_kw):
    ctx = a.AssistantContext(**context_kw)
    decision = a.decide(model(amount_decimal="5"), "charge carol five grams", ROSTER, ctx)
    assert decision.kind == "clarify" and decision.reason == "UNKNOWN_CUSTOMER"
    assert decision.heard == "Carol" and decision.amount == 5_000_000_000
    assert all(c["customer_id"] != ALEX["customer_id"] for c in decision.candidates)


def test_finding1_a_close_unknown_name_offers_picks_but_never_chooses():
    decision = a.decide(model(amount_decimal="2"), "charge Johann two grams", ROSTER, a.AssistantContext(client_customer=ALEX))
    assert decision.kind == "clarify" and decision.reason == "UNKNOWN_CUSTOMER"
    assert [c["username"] for c in decision.candidates] == ["johaan_jis"]


@pytest.mark.parametrize("text, amount", [("Actually, make that five", "5"), ("change it to five grams", "5"),
                                          ("make it one gram", "1")])
def test_finding1_amount_only_corrections_still_merge(text, amount):
    decision = a.decide(model(amount_decimal=amount), text, ROSTER, a.AssistantContext(client_customer=ALEX))
    assert decision.kind == "proposal" and decision.proposal["customer"] is None
    assert decision.proposal["amount_nano"] == int(amount) * 1_000_000_000


def test_finding1_known_names_are_unaffected():
    decision = a.decide(model(amount_decimal="3"), "charge alex three grams", ROSTER, a.AssistantContext())
    assert decision.kind == "proposal" and decision.proposal["customer"]["username"] == "alex"


def test_finding2_bare_ambiguous_name_keeps_the_asked_amount():
    ctx = a.AssistantContext(pending_amount=3_000_000_000)
    decision = a.decide(OfflineAssistantGrammar().output("Maria"), "Maria", ROSTER, ctx)
    assert decision.kind == "clarify" and decision.reason == "AMBIGUOUS_CUSTOMER"
    assert decision.amount == 3_000_000_000


def test_finding2_bare_unknown_name_is_unknown_customer_with_close_picks_and_the_amount():
    ctx = a.AssistantContext(pending_amount=3_000_000_000)
    decision = a.decide(model(intent="unclear"), "Johann", ROSTER, ctx)
    assert decision.kind == "clarify" and decision.reason == "UNKNOWN_CUSTOMER"
    assert [c["username"] for c in decision.candidates] == ["johaan_jis"] and decision.amount == 3_000_000_000


def test_finding2_model_charge_with_unknown_name_and_no_amount_keeps_the_pending_amount():
    ctx = a.AssistantContext(pending_amount=3_000_000_000)
    decision = a.decide(model(spoken_customer="carol"), "carol", ROSTER, ctx)
    assert decision.kind == "clarify" and decision.reason == "UNKNOWN_CUSTOMER"
    assert decision.amount == 3_000_000_000


def test_bare_non_name_noise_stays_unclear():
    ctx = a.AssistantContext(pending_amount=3_000_000_000)
    assert a.decide(model(intent="unclear"), "um", ROSTER, ctx).reason == "UNCLEAR"
