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


def provision_testnet(engine, config, checkpoint):
    """Explicit initial boundary from an authorized testnet read; never reset it."""
    from .config import AppConfig, TESTNET_DEMO
    if not isinstance(config, AppConfig) or config.mode != TESTNET_DEMO:
        raise ValueError("Testnet provisioning requires a validated testnet-demo configuration")
    if not isinstance(checkpoint, Checkpoint):
        raise ValueError("Testnet provisioning requires an explicitly captured checkpoint")
    # Both steps commit together; a conflicting boundary rolls back provisioning.
    with engine.transaction():
        seller = engine.provision_seller("Till TESTNET DEMO", config.canonical_receiver)
        existing = engine.get_checkpoint(1)
        if existing is not None:
            raise ValueError("Receiver is already provisioned; preserve its checkpoint and use pair or serve")
        engine.initialize_checkpoint(1, checkpoint)
    return seller
