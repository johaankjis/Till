"""Explicit synthetic demo provisioning; no wallets, credentials or service calls."""
from .contracts import Checkpoint, DomainError
from .orders import SYNTHETIC_RECEIVER


def provision_mock(engine):
    seller = engine.provision_seller("Sam's Coffee (SIMULATION)", SYNTHETIC_RECEIVER)
    engine.upsert_customer(1, 1001, 1001, "alex")
    if engine.get_checkpoint(1) is None:
        engine.initialize_checkpoint(1, Checkpoint(None, None))
    return seller


def require_mock_seller(engine):
    try:
        seller = engine.get_seller(1)
    except DomainError as exc:
        raise RuntimeError("Provision first: python -m app.cli provision") from exc
    if seller["wallet_address"] != SYNTHETIC_RECEIVER or engine.get_checkpoint(1) is None:
        raise RuntimeError("Mock mode requires its explicitly provisioned synthetic receiver/checkpoint")
