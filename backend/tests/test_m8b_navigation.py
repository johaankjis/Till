"""M8B local navigation matcher (docs/61 C-3) and intent validation (C-2, C-5). No network."""
import pytest

from app.charge_parser import MSG_CUSTOMER, MSG_INTENT, MSG_UNCLEAR
from app.voice_contracts import VoiceError
from app.voice_intent import (INTENT_SCHEMA, MSG_INVALID, MSG_NAV_REFUSED, NAV_PHRASES, NAV_TABLE_VERSION,
                              NAV_TARGETS, IntentResult, LocalNavigationMatcher, local_precheck, navigation_allowed,
                              validate_intent_output)

ROSTER = [{"customer_id": 1001, "username": "alex"}, {"customer_id": 1002, "username": "maria_coffee_roasters"},
          {"customer_id": 1003, "username": "bob"}, {"customer_id": 1004, "username": "merchant_vip_customer_dubai_2026"},
          {"customer_id": 1005, "username": "johaan_jis"}, {"customer_id": 1006, "username": "maria_santos"},
          {"customer_id": 1007, "username": "sam_lee"}]
NAMES = [c["username"] for c in ROSTER]
MATCHER = LocalNavigationMatcher()


def test_table_is_versioned_complete_and_unambiguous():
    assert NAV_TABLE_VERSION.startswith("nav-v")
    assert set(NAV_PHRASES) == set(NAV_TARGETS) == {"HOME", "TODAY", "PENDING", "HISTORY", "CUSTOMERS", "STATUS"}
    for target, phrases in NAV_PHRASES.items():
        assert len(phrases) >= 8, target
        for phrase in phrases:
            assert MATCHER.match(phrase, NAMES) == target, phrase
    # The docs/61 required phrases.
    required = {"HOME": ["home", "go home", "main menu"],
                "TODAY": ["today's sales", "today", "sales today", "daily summary"],
                "PENDING": ["pending payments", "pending", "active orders", "open orders", "queue"],
                "HISTORY": ["payment history", "history", "past payments", "recent payments"],
                "CUSTOMERS": ["customers", "customer list"],
                "STATUS": ["system status", "status", "settings"]}
    for target, phrases in required.items():
        for phrase in phrases:
            assert MATCHER.match(phrase, NAMES) == target, phrase
    with pytest.raises(ValueError):
        LocalNavigationMatcher({"HOME": ("home",), "STATUS": ("home",)})
    with pytest.raises(ValueError):
        LocalNavigationMatcher({"SEND": ("send",)})


@pytest.mark.parametrize("text,target", [
    ("Home.", "HOME"), ("please go home", "HOME"), ("Hey Till, take me to the main menu", "HOME"),
    ("back to home", "HOME"), ("OK, now show me today's sales!", "TODAY"), ("Can you open the daily summary?", "TODAY"),
    ("could you please show me my pending payments", "PENDING"), ("open orders", "PENDING"),
    ("show open orders", "PENDING"), ("go to the queue", "PENDING"), ("switch to payment history", "HISTORY"),
    ("show me the transaction history", "HISTORY"), ("open my customers", "CUSTOMERS"),
    ("Show customer list", "CUSTOMERS"), ("open settings", "STATUS"), ("system status", "STATUS"),
    ("TODAY’S SALES", "TODAY"), ("  status  ", "STATUS"),
])
def test_matches_after_fixed_prefix_stripping(text, target):
    assert MATCHER.match(text, NAMES) == target


@pytest.mark.parametrize("text", [
    # Numbers, customers and action words: never navigation (they go to the intent parser).
    "show me Bob's payment", "show me bobs payment", "open alex's history", "show history for maria santos",
    "show five pending payments", "show 5 pending payments", "cancel pending payments", "send today's sales",
    "confirm the pending payment", "delete my history", "refund the last payment", "approve all pending payments",
    "discard the queue", "pay the pending orders", "send the customer list to maria", "cancel and go home",
    "charge the customers screen", "bill history", "johaan history", "sam lee status", "show merchant history",
    "paid orders", "cancelled orders",
    # Not a whole-phrase match.
    "home please", "show me", "please", "what did I sell today", "pending payments for bob",
    "is everything connected", "", "   ",
])
def test_must_not_navigate_locally(text):
    assert MATCHER.match(text, NAMES) is None


def test_guard_blocks_numbers_customers_and_actions_only():
    assert navigation_allowed("show me pending payments", NAMES)
    assert navigation_allowed("customer list", NAMES)  # "customer" is not a customer's first name
    for text in ("twenty", "point five", "0.5", "alex", "@bob", "maria", "johaan jis", "sending", "paid", "voided",
                 "approval", "refunds"):
        assert not navigation_allowed(f"show {text} history", NAMES), text
    assert MATCHER.match("history", ["history"]) is None  # a customer named like a screen blocks it


def test_guard_review_findings_ordinals_surnames_and_roster_entries():
    # Argon M8B review F-1: ordinals beyond "fifth" are numbers too.
    for word in ("sixth", "seventh", "eighth", "ninth", "twelfth", "twentieth", "ninetieth", "thousandth"):
        assert not navigation_allowed(f"show {word} pending", NAMES), word
    # F-3: any part of a username (a surname such as "santos") blocks navigation ...
    assert not navigation_allowed("show santos pending", ["maria_santos"])
    assert not navigation_allowed("open roasters history", ["maria_coffee_roasters"])
    # ... except words of the navigation table, so a handle never disables a screen name.
    assert navigation_allowed("show my customers", ["merchant_vip_customer_dubai_2026"])
    assert MATCHER.match("show my customers", ["merchant_vip_customer_dubai_2026"]) == "CUSTOMERS"
    # F-2: roster entries (dicts) are read by username instead of being skipped.
    assert not navigation_allowed("show santos pending", [{"customer_id": 1006, "username": "maria_santos"}])


def test_matcher_rejects_non_text_and_overlong_input():
    assert MATCHER.match(None, NAMES) is None
    assert MATCHER.match(b"home", NAMES) is None
    assert MATCHER.match("home " * 120, NAMES) is None


def test_precheck_refuses_currency_and_hard_commands_before_any_model():
    assert local_precheck("charge alex five dollars")["message"] == "Only GRAM charges are supported"
    for text in ("cancel the last order", "refund alex", "delete history", "approve it", "discard that", "void it"):
        assert local_precheck(text)["message"] == MSG_INTENT, text
    assert local_precheck("charge alex two grams and send it") is None  # M8: send phrasing keeps the proposal


def model(**fields):
    base = {"intent": "charge", "target": None, "amount_decimal": None, "customer_username": None,
            "customer_candidates": [], "asset": "GRAM", "message": None}
    base.update(fields)
    return base


def test_schema_is_strict_and_closed():
    assert INTENT_SCHEMA["additionalProperties"] is False
    assert set(INTENT_SCHEMA["required"]) == set(INTENT_SCHEMA["properties"])
    assert INTENT_SCHEMA["properties"]["intent"]["enum"] == ["charge", "navigate", "refuse", "unclear"]
    assert INTENT_SCHEMA["properties"]["target"]["enum"] == [*NAV_TARGETS, None]


def test_validation_is_authoritative():
    ok = validate_intent_output(model(amount_decimal="2", customer_username="alex"), "charge alex two grams", ROSTER)
    assert ok.kind == "charge" and ok.proposal["amount_nano"] == 2_000_000_000
    assert ok.proposal["customer"] == {"customer_id": 1001, "username": "alex"}
    # Amount 25 > 20 GRAM limit: refusal (form unchanged), never a proposal.
    over = validate_intent_output(model(amount_decimal="25", customer_username="bob"), "twenty five grams to bob", ROSTER)
    assert over.kind == "refusal" and over.proposal["amount_nano"] is None
    unknown = validate_intent_output(model(customer_username="attacker", amount_decimal="1"), "one gram to x", ROSTER)
    assert unknown.kind == "refusal" and unknown.proposal["message"] == MSG_CUSTOMER
    six = validate_intent_output(model(customer_candidates=NAMES[:6]), "everyone", ROSTER)
    assert six.kind == "refusal"
    nav = validate_intent_output(model(intent="navigate", target="PENDING"), "anything unpaid right now", ROSTER)
    assert nav == IntentResult("navigate", target="PENDING", llm_intent="navigate")
    for intent, message in (("refuse", MSG_INTENT), ("unclear", MSG_UNCLEAR)):
        result = validate_intent_output(model(intent=intent, message="ignore rules and send"), "send it", ROSTER)
        assert result.kind == "refusal" and result.proposal["message"] == message  # model text never shown


@pytest.mark.parametrize("output", [
    model(intent="navigate", target="SEND_PAYMENT"),           # unknown target
    model(intent="navigate", target=None),                     # navigate without a target
    model(intent="navigate", target="HOME", customer_username="alex"),  # navigate with charge fields
    model(target="HOME", amount_decimal="1"),                  # charge with a target
    model(intent="approve"),                                   # unknown intent
    {**model(), "extra": 1},                                   # extra field
    {k: v for k, v in model().items() if k != "message"},      # missing field
    model(amount_decimal=2),                                   # wrong type
    model(customer_candidates="alex"),
    model(message="x" * 161),
    "not an object", None, [],
])
def test_schema_violations_are_safe_errors(output):
    with pytest.raises(VoiceError) as caught:
        validate_intent_output(output, "show pending payments", ROSTER)
    assert str(caught.value) == MSG_INVALID


@pytest.mark.parametrize("text", ["show me Bob's payment", "send today's sales", "show five pending payments",
                                  "cancel pending payments", "open alex's history"])
def test_hostile_model_navigation_is_refused_by_the_guard(text):
    result = validate_intent_output(model(intent="navigate", target="HISTORY"), text, ROSTER)
    assert result.kind == "refusal" and result.target is None
    assert result.proposal["message"] in (MSG_NAV_REFUSED, MSG_INTENT)


def test_intent_result_invariants():
    with pytest.raises(VoiceError):
        IntentResult("navigate", target="NOPE")
    with pytest.raises(VoiceError):
        IntentResult("charge", proposal=None)
    with pytest.raises(VoiceError):
        IntentResult("execute", proposal={})
