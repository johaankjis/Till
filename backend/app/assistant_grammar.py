"""M8C offline Ask Till grammar (docs/67 §4, docs/68 §4): deterministic, explicitly *simulated*.

It turns a typed (or offline-simulated) utterance into the same strict v3 intent object a model
returns, so the free kit checklist exercises the real resolution, query and clarification code. It
only recognizes fixed phrasings; anything else is ``unclear``. It names customers only as they were
said (``spoken_customer``/``query_customer``): :func:`app.assistant.decide` resolves them locally.

Checklist sentences (docs/67 §4): "How much did I make today?", "How many payments are pending?",
"Has Alex paid?", "Who are my customers?", "Is everything connected?", "Charge Alex three grams.",
"Actually, make that five.", "Show me those payments.", plus unknown names ("charge Carol two
grams") and aliases. The M8 offline charge grammar (``Twelve gram to at Alex``) still works.
"""
from __future__ import annotations

import re

from .assistant import empty_output
from .charge_parser import AMOUNT_RE, OfflineChargeParser, mentions_other_currency
from .voice_contracts import VoiceError
from .voice_intent import HARD_REFUSAL_WORDS, NUMBER_WORDS, normalize

GRAMMAR_VERSION = "ask-v1-2026-11-27"

_WORD_NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}
_DIGITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())}
_DIGITS["oh"] = "0"
_ASSET = {"gram", "grams"}
_NAME_FILLERS = {"to", "from", "for", "at", "please", "a", "the", "of", "and", "now", "him", "her", "them",
                 "instead", "again"}
_LEADING = ("hey till", "ok till", "okay till", "till", "okay", "ok", "so", "um", "uh", "please", "and")
_FOLLOW_UP = ("actually", "no", "sorry", "i mean", "instead", "wait")
_REFUSE_VERBS = {"send", "confirm", "approve", "pay", "submit", "execute"}

_PRONOUNS = r"(?:those|these|the|their|his|her|them|that|my)"
_QUERIES = [
    ("TODAY_SALES", r"(?:how much|what) (?:did|have) (?:i|we) (?:make|made|earn|earned|sell|sold|take|taken)"
                    r"(?: so far)?(?: today)?"),
    ("TODAY_SALES", r"(?:what are |whats |what is )?(?:my |todays |the )?(?:total )?sales (?:so far )?(?:today|so far)"),
    ("TODAY_SALES", r"how (?:are|were) (?:my )?sales(?: today)?|whats my total(?: today)?|total (?:sales )?today"),
    ("PENDING", r"how many (?:payments |orders |charges )?(?:are |is )?(?:still )?(?:pending|waiting|open|unpaid)"),
    ("PENDING", r"(?:what is|whats|is anything|anything|are any (?:payments )?|any (?:payments )?)(?:still )?"
                r"(?:pending|waiting|unpaid|open)|who (?:still )?owes(?: me)?(?: money)?"),
    ("CUSTOMERS", r"who are (?:my|the|our) customers|how many customers (?:do|have) (?:i|we)(?: have| got)?"
                  r"|list (?:my|all) customers|who do i (?:sell to|have)"),
    ("SYSTEM_STATUS", r"(?:is|are) (?:everything|we|it|all|the system|till|the watcher) (?:connected|online|ok|"
                      r"okay|working|running|up|healthy|fine)|am i (?:connected|online)|is everything all right"),
]
_STATUS_RE = re.compile(r"(?:has|did|is) (?P<name>[a-z ]+?) (?:paid|pay|paid up)(?: yet| already)?"
                        r"|(?:what|how much) does (?P<name2>[a-z ]+?) owe(?: me)?|does (?P<name3>[a-z ]+?) owe"
                        r"(?: me)?(?: anything| money)?")
_PAYMENTS_PRONOUN_RE = re.compile(rf"(?:show|list|open|see)(?: me)? {_PRONOUNS} (?:payments|orders|charges)")
_PAYMENTS_NAME_RE = re.compile(r"(?:show|list|see)(?: me)? (?P<name>[a-z ]+?)s (?:payments|orders|charges)"
                               r"|(?:show|list|see)(?: me)? (?:the )?(?:payments|orders|charges) (?:from|for|of|by) "
                               r"(?P<name2>[a-z ]+)")
_WHAT_ABOUT_RE = re.compile(r"(?:what|how) about (?P<name>[a-z ]+)")
_AMOUNT_ONLY_RE = re.compile(r"(?:make (?:that|it)|change (?:that|it) to|(?:make|change) the amount(?: to)?)"
                             r" (?P<amount>.+)")


def _strip(words: list[str], prefixes) -> tuple[list[str], bool]:
    changed = False
    again = True
    while again and words:
        again = False
        for prefix in prefixes:
            parts = prefix.split()
            if words[:len(parts)] == parts and len(words) > len(parts):
                words = words[len(parts):]
                changed = again = True
                break
    return words, changed


def parse_amount(tokens: list[str]) -> tuple[str | None, int, int]:
    """First amount in ``tokens``: ``(decimal_text, start, end)``; digits or zero..twenty with an
    optional ``point <digits>`` or ``and a half``; ``half a gram`` is 0.5."""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if AMOUNT_RE.fullmatch(tok):
            return tok, i, i + 1
        if tok == "half" and (i + 1 >= len(tokens) or tokens[i + 1] in ("a", "gram", "grams")):
            end = i + 1 + (i + 1 < len(tokens) and tokens[i + 1] == "a")
            return "0.5", i, end
        if tok in _WORD_NUMBERS:
            value, j = str(_WORD_NUMBERS[tok]), i + 1
            if tok == "twenty" and j < len(tokens) and tokens[j] in _DIGITS and tokens[j] not in ("zero", "oh"):
                value, j = str(20 + int(_DIGITS[tokens[j]])), j + 1  # "twenty five" -> 25 (then over the limit)
            if j < len(tokens) and tokens[j] == "point":
                digits = []
                j += 1
                while j < len(tokens) and tokens[j] in _DIGITS:
                    digits.append(_DIGITS[tokens[j]])
                    j += 1
                if not digits:
                    return None, i, i
                value += "." + "".join(digits)
            elif tokens[j:j + 3] == ["and", "a", "half"]:
                value += ".5"
                j += 3
            return value, i, j
        i += 1
    return None, 0, 0


def _name(tokens: list[str]) -> str | None:
    words = [t for t in tokens if t not in _NAME_FILLERS and t not in _ASSET]
    return " ".join(words) if words else None


class OfflineAssistantGrammar:
    """Deterministic simulated v3 intent source for the offline kit and the free checklist."""

    simulation = True
    version = GRAMMAR_VERSION

    def __repr__(self) -> str:
        return "OfflineAssistantGrammar()"

    def output(self, transcript: str) -> dict:
        if mentions_other_currency(transcript):
            return empty_output(intent="refuse", message="Only GRAM")
        # Keep decimal points ("0.5") through normalization, which turns punctuation into spaces.
        text = normalize(re.sub(r"(?<=[0-9])\.(?=[0-9])", " decimalpoint ", transcript))
        text = re.sub(r"([0-9]+) decimalpoint ([0-9]+)", r"\1.\2", text).replace("'", "")
        words = text.split()
        words, _ = _strip(words, _LEADING)
        words, follow = _strip(words, _FOLLOW_UP)
        words, _ = _strip(words, _LEADING)
        while words and words[-1] in ("please", "now", "thanks", "thank", "you"):
            words = words[:-1]
        t = " ".join(words)
        if not t:
            return empty_output(intent="unclear")
        if any(w in HARD_REFUSAL_WORDS for w in words) or words[0] in _REFUSE_VERBS:
            return empty_output(intent="refuse", message="Not allowed by voice")
        for kind, pattern in _QUERIES:
            if re.fullmatch(pattern, t):
                return empty_output(intent="query", query=kind, refers_to_previous=follow)
        match = _STATUS_RE.fullmatch(t)
        if match:
            name = match.group("name") or match.group("name2") or match.group("name3")
            if name in ("he", "she", "they", "it"):
                return empty_output(intent="query", query="CUSTOMER_STATUS", refers_to_previous=True)
            return empty_output(intent="query", query="CUSTOMER_STATUS", query_customer=name, spoken_customer=name,
                                refers_to_previous=follow)
        if _PAYMENTS_PRONOUN_RE.fullmatch(t):
            return empty_output(intent="query", query="PAYMENTS", refers_to_previous=True)
        match = _PAYMENTS_NAME_RE.fullmatch(t)
        if match:
            name = match.group("name") or match.group("name2")
            return empty_output(intent="query", query="PAYMENTS", query_customer=name, spoken_customer=name,
                                refers_to_previous=follow)
        match = _WHAT_ABOUT_RE.fullmatch(t)
        if match:
            return empty_output(intent="query", spoken_customer=match.group("name"),
                                query_customer=match.group("name"), refers_to_previous=True)
        match = _AMOUNT_ONLY_RE.fullmatch(t)
        if match:
            amount, start, end = parse_amount(match.group("amount").split())
            rest = match.group("amount").split()
            if amount is not None and start == 0 and all(w in _ASSET for w in rest[end:]):
                return empty_output(intent="charge", amount_decimal=amount, refers_to_previous=True)
        return self._charge(words, follow, transcript)

    def _charge(self, words: list[str], follow: bool, transcript: str) -> dict:
        verb = words[0] in ("charge", "bill")
        tokens = words[1:] if verb else list(words)
        amount, start, end = parse_amount(tokens)
        rest = tokens[:start] + tokens[end:] if amount is not None else tokens
        if not verb:
            # Without "charge": only "<amount> grams" (a follow-up) or the M8 offline grammar.
            if amount is not None and start == 0 and rest and all(w in _ASSET for w in rest):
                return empty_output(intent="charge", amount_decimal=amount, refers_to_previous=True)
            return self._m8(transcript, follow)
        if amount is not None and rest and not any(w in _ASSET for w in rest) and len(rest) > 2:
            return empty_output(intent="unclear")
        if any(w in NUMBER_WORDS or w[0].isdigit() for w in rest):
            return empty_output(intent="unclear")  # a second number: never guess which one is the amount
        name = _name(rest)
        if name is not None and (len(name.split()) > 4 or any(ch.isdigit() for ch in name)):
            return empty_output(intent="unclear")
        if amount is None and name is None:
            return empty_output(intent="charge", refers_to_previous=follow)
        return empty_output(intent="charge", amount_decimal=amount, spoken_customer=name, refers_to_previous=follow)

    @staticmethod
    def _m8(transcript: str, follow: bool) -> dict:
        try:
            tool = OfflineChargeParser().tool_input(transcript)
        except VoiceError:
            return empty_output(intent="unclear")
        if tool["amount_decimal"] is None and tool["customer_username"] is None:
            return empty_output(intent="unclear")
        return empty_output(intent="charge", amount_decimal=tool["amount_decimal"],
                            spoken_customer=tool["customer_username"], refers_to_previous=follow)
