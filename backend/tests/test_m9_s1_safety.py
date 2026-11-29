"""M9 S-1 (docs/72 §8; the docs/70 §7 I-1 residual): an amount-only proposal, which the client merges
onto the customer it shows, is emitted ONLY for a pure correction. Deterministic, model-independent:
every case uses a model output that leaves all name fields null. Offline only."""
import random
import string

import pytest

from app import assistant as a
from app.merchant_contracts import CORRECTION_WORDS
from app.voice_intent import NUMBER_WORDS

ALEX = {"customer_id": 1001, "username": "alex"}
BOB = {"customer_id": 1003, "username": "bob"}
ROSTER = [ALEX, BOB, {"customer_id": 1005, "username": "johaan_jis"},
          {"customer_id": 1006, "username": "maria_santos"}, {"customer_id": 1008, "username": "sam_lee"}]
FIVE = 5_000_000_000


def model(**fields):
    """A v3 model output that names NO customer (every name field null)."""
    out = {"intent": "charge", "target": None, "query": None, "query_customer": None, "spoken_customer": None,
           "refers_to_previous": False, "amount_decimal": None, "customer_username": None,
           "customer_candidates": [], "asset": "GRAM", "message": None}
    out.update(fields)
    return out


def amount_only(decision):
    return decision.kind == "proposal" and decision.proposal["customer"] is None \
        and decision.proposal["amount_nano"] is not None


CONTEXTS = [pytest.param({"client_customer": ALEX}, id="shown"), pytest.param({"pending_customer": ALEX}, id="pending"),
            pytest.param({"client_customer": ALEX, "pending_customer": BOB}, id="both")]
REQUIRED = ["Carol, five grams", "five grams Carol", "charge um carol five grams", "charge customer carol five grams",
            "charge bill five grams"]


@pytest.mark.parametrize("context_kw", CONTEXTS)
@pytest.mark.parametrize("text", REQUIRED)
def test_required_phrases_never_inherit_the_shown_or_pending_customer(text, context_kw):
    ctx = a.AssistantContext(**context_kw)
    decision = a.decide(model(amount_decimal="5"), text, ROSTER, ctx)
    assert decision.kind == "clarify", (text, decision)
    assert decision.reason in ("UNKNOWN_CUSTOMER", "MISSING_CUSTOMER")
    assert decision.amount == FIVE  # the stated amount is kept
    assert decision.customer is None
    assert ctx.pending_customer is None and ctx.pending_amount == FIVE
    if "carol" in text.lower():
        assert (decision.reason, decision.heard) == ("UNKNOWN_CUSTOMER", "Carol")
    assert all(c["customer_id"] not in (ALEX["customer_id"], BOB["customer_id"]) for c in decision.candidates)


def test_charge_bill_is_missing_customer_because_bill_is_an_action_word():
    decision = a.decide(model(amount_decimal="5"), "charge bill five grams", ROSTER,
                        a.AssistantContext(client_customer=ALEX))
    assert (decision.reason, decision.amount, decision.heard) == ("MISSING_CUSTOMER", FIVE, None)


@pytest.mark.parametrize("text, amount", [("Actually, make that five", "5"), ("change it to five grams", "5"),
                                          ("make it one gram", "1"), ("five", "5"), ("make that 2.5 instead", "2.5"),
                                          ("um, sorry, charge three grams please", "3")])
def test_pure_corrections_still_merge(text, amount):
    assert a.is_pure_correction(text)
    decision = a.decide(model(amount_decimal=amount), text, ROSTER, a.AssistantContext(client_customer=ALEX))
    assert amount_only(decision), text


def test_pure_correction_answers_how_much_for_the_pending_customer():
    decision = a.decide(model(amount_decimal="5"), "five grams", ROSTER, a.AssistantContext(pending_customer=ALEX))
    assert decision.kind == "proposal" and decision.proposal["customer"] == ALEX


def test_bill_and_invoice_are_not_correction_vocabulary():
    assert "bill" not in CORRECTION_WORDS and "invoice" not in CORRECTION_WORDS
    assert not a.is_pure_correction("bill five") and not a.is_pure_correction("invoice five grams")


def test_without_a_shown_customer_the_result_is_a_clarification_as_before():
    decision = a.decide(model(amount_decimal="5"), "five grams", ROSTER, a.AssistantContext())
    assert (decision.kind, decision.reason, decision.amount) == ("clarify", "MISSING_CUSTOMER", FIVE)


def test_a_named_known_customer_is_unaffected():
    decision = a.decide(model(amount_decimal="5"), "bob five grams", ROSTER, a.AssistantContext(client_customer=ALEX))
    assert decision.kind == "proposal" and decision.proposal["customer"] == BOB


PURE = ["actually make that five", "change it to five grams", "make it one gram", "five grams please",
        "no sorry make that three point five", "set the amount to two grams", "charge four grams instead"]
VOCAB = set(CORRECTION_WORDS) | set(NUMBER_WORDS) | {"gram", "grams", "g"}


def _non_vocab_token(rng):
    while True:
        token = "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(2, 9)))
        if token not in VOCAB and token not in ("alex", "bob", "sam", "maria", "johaan"):
            return token


@pytest.mark.parametrize("seed", range(40))
def test_property_inserting_any_non_vocabulary_token_never_yields_an_amount_only_proposal(seed):
    rng = random.Random(seed)
    base = rng.choice(PURE).split()
    for _ in range(25):
        words = list(base)
        words.insert(rng.randint(0, len(words)), _non_vocab_token(rng))
        text = " ".join(words)
        assert not a.is_pure_correction(text)
        for ctx_kw in ({"client_customer": ALEX}, {"pending_customer": ALEX}):
            decision = a.decide(model(amount_decimal="5"), text, ROSTER, a.AssistantContext(**ctx_kw))
            assert not amount_only(decision), (text, decision)
            if decision.kind == "proposal":  # only a refusal (no amount) or a locally resolved customer
                assert decision.proposal["customer"] is not None or decision.proposal["amount_nano"] is None
