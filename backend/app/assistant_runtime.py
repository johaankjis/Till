"""M8C per-connection Ask Till runtime (docs/67 §2, §4): context, aliases, intent source, answers.

One instance per WebSocket (``VoiceConnection``). It never holds a draft id and has no path to
``prepare_charge``, ``confirm``, ``cancel`` or ``discard_draft``.
"""
from __future__ import annotations

from .assistant import AssistantContext, check_assistant_shape, empty_output
from .assistant_grammar import OfflineAssistantGrammar
from .assistant_queries import AssistantQueries
from .charge_parser import MSG_CUSTOMER, MSG_UNCLEAR, nano_to_decimal


class AssistantRuntime:
    def __init__(self, queries: AssistantQueries, *, alias_store=None, seller_id: int = 1, clock=None):
        self.queries = queries
        self.alias_store = alias_store
        self.seller_id = seller_id
        self.context = AssistantContext() if clock is None else AssistantContext(clock=clock)
        self.grammar = OfflineAssistantGrammar()

    def __repr__(self) -> str:
        return "AssistantRuntime()"

    def reset(self) -> None:
        self.context.clear()

    def aliases(self, customers: list[dict]) -> dict[int, list[str]]:
        if self.alias_store is None:
            return {}
        return self.alias_store.for_seller(self.seller_id, customers)

    async def intent(self, parser, text: str, customers: list, aliases: dict) -> tuple[dict, int, bool]:
        """The v3 intent: ``parse_assistant`` (OpenRouter A/B), else the offline grammar; for the M8
        direct stack (D) the grammar first and the M8 charge parser for what it does not know."""
        parse_assistant = getattr(parser, "parse_assistant", None)
        if callable(parse_assistant):
            output, cost, sent = await parse_assistant(text, customers, aliases, self.context.model_data())
            return check_assistant_shape(output), cost, sent
        output = self.grammar.output(text)
        if getattr(parser, "simulation", False) is True or output["intent"] != "unclear":
            return output, 0, False
        parse_metered = getattr(parser, "parse_metered", None)
        if callable(parse_metered):
            proposal, cost, sent = await parse_metered(text, customers)
        else:
            proposal, cost, sent = await parser.parse(text, customers), 0, True
        return self._from_m8(proposal), cost, sent

    @staticmethod
    def _from_m8(proposal: dict) -> dict:
        """An M8 proposal as a v3 charge (its customer is re-resolved locally by ``decide``)."""
        customer, amount, candidates = proposal["customer"], proposal["amount_nano"], proposal["candidates"]
        if customer is None and amount is None and not candidates:
            unclear = proposal.get("message") in (MSG_CUSTOMER, MSG_UNCLEAR)
            return empty_output(intent="unclear" if unclear else "refuse")
        return empty_output(intent="charge", spoken_customer=customer["username"] if customer else None,
                            amount_decimal=nano_to_decimal(amount) if amount is not None else None,
                            customer_candidates=[c["username"] for c in candidates])

    async def answer(self, kind: str, customer: dict | None) -> dict:
        return self.queries.answer(kind, customer)
