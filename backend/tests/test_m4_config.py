"""M4 configuration and readiness diagnostics (offline; no network, files or credentials read).

Receiver addresses below are FABRICATED test vectors encoded locally; they are not
Till-owned wallets and must never be funded. Nothing here is live evidence.
"""
from __future__ import annotations

import base64
import binascii
import dataclasses
import json
import math
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from app import payments
from app.config import DEFAULT_ORIGINS, ENV_KEYS, AppConfig
from app.contracts import Checkpoint
from app.orders import OrderEngine
from app.readiness import EVIDENCE_SCOPE, check_database_alignment, readiness_report

RAW = "0:" + "ab" * 32  # fabricated, unowned


def friendly(raw: str, tag: int) -> str:
    workchain, _, account = raw.partition(":")
    payload = bytes([tag, int(workchain) & 0xFF]) + bytes.fromhex(account)
    return base64.urlsafe_b64encode(payload + binascii.crc_hqx(payload, 0).to_bytes(2, "big")).decode()


TEST_ONLY = friendly(RAW, 0x91)
TEST_ONLY_NB = friendly(RAW, 0xD1)
MAINNET = friendly(RAW, 0x11)
SYNTHETIC_TEST_ONLY = friendly(payments.SYNTHETIC_RECEIVER, 0x91)
BAD_CHECKSUM = TEST_ONLY[:-2] + ("AA" if TEST_ONLY[-2:] != "AA" else "BB")

LIVE = dict(mode="testnet-demo", database_path="/srv/till/testnet-demo.db",
            public_base_url="https://till.example.org", allowed_origins=("https://app.example.org",),
            receiver_address=TEST_ONLY, receiver_owned=True, poll_interval=2.0)


def live(**overrides) -> AppConfig:
    return AppConfig(**{**LIVE, **overrides})


class DefaultsTests(unittest.TestCase):
    def test_exact_defaults(self):
        config = AppConfig()
        self.assertEqual((config.mode, config.network, config.database_path, config.public_base_url,
                          config.allowed_origins, config.receiver_address, config.receiver_owned,
                          config.poll_interval),
                         ("mock", "testnet", "./till.db", "http://127.0.0.1:8000", DEFAULT_ORIGINS, None,
                          False, 0.5))
        self.assertEqual(DEFAULT_ORIGINS, ("http://127.0.0.1:5173", "http://localhost:5173"))
        self.assertIsNone(config.canonical_receiver)
        self.assertTrue(config.simulation)

    def test_frozen(self):
        config = AppConfig()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            config.mode = "testnet-demo"  # type: ignore[misc]

    def test_mock_accepts_only_synthetic_receiver_and_never_ownership(self):
        config = AppConfig(receiver_address=payments.SYNTHETIC_RECEIVER)
        self.assertEqual(config.canonical_receiver, payments.SYNTHETIC_RECEIVER)
        for kwargs in ({"receiver_address": TEST_ONLY}, {"receiver_address": RAW},
                       {"receiver_address": payments.SYNTHETIC_RECEIVER, "receiver_owned": True},
                       {"receiver_owned": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                AppConfig(**kwargs)


class TestnetDemoTests(unittest.TestCase):
    def test_valid_live_config(self):
        config = live()
        self.assertEqual(config.canonical_receiver, RAW)
        self.assertFalse(config.simulation)
        self.assertEqual(live(receiver_address=TEST_ONLY_NB).canonical_receiver, RAW)

    def test_receiver_rules(self):
        cases = {
            "missing": None,
            "raw form lacks test-only flag": RAW,
            "mainnet flag": MAINNET,
            "synthetic": SYNTHETIC_TEST_ONLY,
            "synthetic raw": payments.SYNTHETIC_RECEIVER,
            "bad checksum": BAD_CHECKSUM,
            "garbage": "not-an-address",
            "non-string": 12345,
        }
        for label, address in cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                live(receiver_address=address)

    def test_ownership_never_inferred(self):
        for owned in (False, None, 1, "true", "yes"):
            with self.subTest(owned=owned), self.assertRaises(ValueError):
                live(receiver_owned=owned)

    def test_https_public_base_and_origins(self):
        bad_bases = ["http://till.example.org", "https://localhost", "https://127.0.0.1",
                     "https://10.0.0.5", "https://192.168.1.2:8443", "https://[::1]", "https://intranet",
                     "https://box.local", "https://user:pw@till.example.org", "https://till.example.org/?x=1",
                     "https://till.example.org/#frag", "https://*.example.org", "ftp://till.example.org",
                     "https://till.example.org/a b", "", None, "https://till.example.org:0"]
        for base in bad_bases:
            with self.subTest(base=base), self.assertRaises(ValueError):
                live(public_base_url=base)
        self.assertEqual(live(public_base_url="https://till.example.org/").public_base_url,
                         "https://till.example.org")
        self.assertEqual(live(public_base_url="https://till.example.org/demo/").public_base_url,
                         "https://till.example.org/demo")
        bad_origins = [("http://app.example.org",), ("https://app.example.org/path",), ("*",), ("null",),
                       ("https://*.example.org",), ("https://u@app.example.org",), (),
                       ("https://a.example.org", "https://a.example.org"), "https://app.example.org",
                       ("https://app.example.org?x",), tuple(f"https://a{i}.example.org" for i in range(17))]
        for origins in bad_origins:
            with self.subTest(origins=origins), self.assertRaises(ValueError):
                live(allowed_origins=origins)
        self.assertEqual(live(allowed_origins=["https://App.Example.org:8443"]).allowed_origins,
                         ("https://app.example.org:8443",))

    def test_network_mode_database_and_polling(self):
        for kwargs in ({"network": "mainnet"}, {"network": "Testnet"}, {"mode": "live"}, {"mode": None},
                       {"database_path": "./till.db"}, {"database_path": "till.db"}, {"database_path": ":memory:"},
                       {"database_path": "file:x?mode=memory"}, {"database_path": ""},
                       {"database_path": " x.db"}, {"database_path": "a\x00b"},
                       {"poll_interval": 0.5}, {"poll_interval": math.nan}, {"poll_interval": math.inf},
                       {"poll_interval": True}, {"poll_interval": "2"}, {"poll_interval": 3601}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                live(**kwargs)
        self.assertEqual(live(database_path=Path("/srv/till/x.db")).database_path, "/srv/till/x.db")
        self.assertEqual(AppConfig(poll_interval=3600).poll_interval, 3600.0)  # existing tests rely on 3600

    def test_mock_local_http_still_allowed(self):
        config = AppConfig(public_base_url="http://localhost:8000", allowed_origins=("http://[::1]:5173",))
        self.assertEqual(config.allowed_origins, ("http://[::1]:5173",))


class SafeErrorTests(unittest.TestCase):
    SECRETISH = "zz-SECRET-VALUE-zz"

    def assert_no_echo(self, **kwargs):
        with self.assertRaises(ValueError) as caught:
            AppConfig(**kwargs)
        message = str(caught.exception)
        self.assertNotIn(self.SECRETISH, message)
        self.assertIsNone(caught.exception.__cause__)
        self.assertLess(len(message), 220)
        return message

    def test_errors_never_echo_input(self):
        s = self.SECRETISH
        messages = [
            self.assert_no_echo(mode=s),
            self.assert_no_echo(network=s),
            self.assert_no_echo(public_base_url=f"https://{s}:pw@example.org"),
            self.assert_no_echo(public_base_url=f"https://example.org/?token={s}"),
            self.assert_no_echo(allowed_origins=(f"https://{s}.example.org/p",)),
            self.assert_no_echo(receiver_address=s),
            self.assert_no_echo(**{**LIVE, "receiver_address": s + "x" * 30}),
            self.assert_no_echo(database_path="\x00" + s),
        ]
        for message in messages:  # actionable: names the setting to change
            self.assertRegex(message, r"\((TILL_MODE|TON_NETWORK|PUBLIC_BASE_URL|ALLOWED_ORIGINS|"
                                      r"TILL_RECEIVER_ADDRESS|DATABASE_PATH)\)")
        self.assertNotIn(TEST_ONLY, str(self._err(receiver_owned=False)))

    def _err(self, **overrides):
        try:
            live(**overrides)
        except ValueError as exc:
            return exc
        self.fail("expected ValueError")


class FromEnvTests(unittest.TestCase):
    def test_reads_only_documented_keys_from_explicit_mapping(self):
        env = {"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet", "DATABASE_PATH": "/srv/till/live.db",
               "PUBLIC_BASE_URL": "https://till.example.org", "ALLOWED_ORIGINS": " https://app.example.org , ",
               "TILL_RECEIVER_ADDRESS": TEST_ONLY, "TILL_RECEIVER_OWNED": "TRUE", "TILL_POLL_INTERVAL": "1.5",
               "TELEGRAM_BOT_TOKEN": "must-not-matter", "UNRELATED": "x"}
        with self.assertRaises(ValueError):  # trailing empty origin is rejected, not silently dropped
            AppConfig.from_env(env)
        env["ALLOWED_ORIGINS"] = " https://app.example.org "
        config = AppConfig.from_env(env)
        self.assertEqual((config.mode, config.allowed_origins, config.canonical_receiver, config.receiver_owned,
                          config.poll_interval),
                         ("testnet-demo", ("https://app.example.org",), RAW, True, 1.5))
        self.assertTrue(set(ENV_KEYS).isdisjoint({"TELEGRAM_BOT_TOKEN", "DEEPGRAM_API_KEY", "ANTHROPIC_API_KEY"}))

    def test_access_is_limited_to_documented_keys(self):
        class Recording(dict):
            seen: list = []

            def get(self, key, default=None):
                self.seen.append(key)
                return super().get(key, default)

            def __getitem__(self, key):
                self.seen.append(key)
                return super().__getitem__(key)

            def __iter__(self):
                raise AssertionError("must not enumerate the mapping")

            def keys(self):
                raise AssertionError("must not enumerate the mapping")

        source = Recording(SECRET_TOKEN="x")
        self.assertEqual(AppConfig.from_env(source), AppConfig())
        self.assertEqual(set(source.seen), set(ENV_KEYS))

    def test_blank_values_and_defaults(self):
        self.assertEqual(AppConfig.from_env({}), AppConfig())
        self.assertEqual(AppConfig.from_env({key: "  " for key in ENV_KEYS}), AppConfig())

    def test_invalid_values(self):
        for env in ({"TILL_RECEIVER_OWNED": "yes"}, {"TILL_POLL_INTERVAL": "nan"}, {"TILL_POLL_INTERVAL": "1e3"},
                    {"TILL_POLL_INTERVAL": "-1"}, {"TON_NETWORK": "mainnet"}, {"TILL_MODE": "live"},
                    {"ALLOWED_ORIGINS": "*"}, {"TILL_MODE": 1}):
            with self.subTest(env=env), self.assertRaises(ValueError):
                AppConfig.from_env(env)
        for source in (None, "TILL_MODE=mock", [("TILL_MODE", "mock")]):
            with self.subTest(source=source), self.assertRaises(ValueError):
                AppConfig.from_env(source)  # type: ignore[arg-type]

    def test_does_not_consult_process_environment(self):
        previous = os.environ.get("TILL_MODE")
        os.environ["TILL_MODE"] = "testnet-demo"
        try:
            self.assertEqual(AppConfig.from_env({}).mode, "mock")
        finally:
            if previous is None:
                os.environ.pop("TILL_MODE", None)
            else:
                os.environ["TILL_MODE"] = previous


class SummaryAndReadinessTests(unittest.TestCase):
    def assert_safe(self, data, config):
        text = json.dumps(data)
        for forbidden in (TEST_ONLY, RAW, RAW[2:], config.database_path, "example.org", "1001", "alex",
                          "token", "secret"):
            self.assertNotIn(forbidden, text)

    def test_public_summary_is_safe(self):
        config = live()
        summary = config.public_summary()
        self.assertEqual((summary["mode"], summary["simulation"], summary["receiver_configured"],
                          summary["receiver_synthetic"], summary["receiver_owned_acknowledged"]),
                         ("testnet-demo", False, True, False, True))
        self.assert_safe(summary, config)
        self.assertTrue(AppConfig().public_summary()["database_default"])

    def test_mock_default_report(self):
        report = readiness_report(AppConfig())
        self.assertEqual((report["mode"], report["network"], report["simulation"], report["ready"],
                          report["live_verified"], report["evidence_scope"]),
                         ("mock", "testnet", True, False, False, EVIDENCE_SCOPE))
        ids = {r["id"]: r["blocking"] for r in report["requirements"]}
        self.assertEqual(ids, {"payments_simulated": False, "watcher_uninitialized": True, "voice_offline": False})
        self.assertEqual(report["providers"]["payments"]["provider"], "mock-chain")
        self.assertTrue(report["providers"]["payments"]["receiver"]["synthetic"])
        self.assertTrue(readiness_report(AppConfig(), watcher_status="healthy")["ready"])
        self.assert_safe(report, AppConfig())

    def test_live_report_requires_telegram_and_healthy_watcher_but_never_claims_verification(self):
        config = live()
        report = readiness_report(config)
        blocking = {r["id"] for r in report["requirements"] if r["blocking"]}
        self.assertEqual(blocking, {"telegram_not_configured", "watcher_uninitialized"})
        ok = readiness_report(config, telegram_configured=True, watcher_status="healthy")
        self.assertTrue(ok["ready"])
        self.assertFalse(ok["simulation"])
        self.assertFalse(ok["live_verified"])
        providers = ok["providers"]
        self.assertEqual(providers["payments"]["provider"], "toncenter-testnet")
        self.assertFalse(providers["payments"]["receiver"]["synthetic"])
        self.assertFalse(providers["payments"]["receiver"]["ownership_verified"])
        for name in ("payments", "telegram"):
            self.assertIs(providers[name]["live_verified"], False)
        self.assertIn("receiver_ownership_unverified", {r["id"] for r in ok["requirements"]})
        for status in ("catching_up", "error", "bogus", None):
            with self.subTest(status=status):
                result = readiness_report(config, telegram_configured=True, watcher_status=status)
                self.assertFalse(result["ready"])
                self.assertNotIn("bogus", json.dumps(result))
        self.assert_safe(ok, config)

    def test_voice_independent_of_payment_mode(self):
        for config in (AppConfig(), live()):
            offline = readiness_report(config, deepgram_configured=True, parser_configured=True)
            self.assertFalse(offline["providers"]["voice"]["live_configured"])
            self.assertIn("verified audio format gate", json.dumps(offline["requirements"]))
            voice = readiness_report(config, deepgram_configured=True, parser_configured=True,
                                     verified_audio=True, watcher_status="healthy",
                                     telegram_configured=True)
            entry = voice["providers"]["voice"]
            self.assertEqual((entry["mode"], entry["live_configured"], entry["live_verified"]), ("live", True, False))
            self.assertEqual(voice["simulation"], config.mode == "mock")  # payment provenance unchanged
            self.assertTrue(voice["ready"])  # voice never blocks payments; offline fallback remains

    def test_mock_ignores_live_telegram(self):
        report = readiness_report(AppConfig(), telegram_configured=True, watcher_status="healthy")
        self.assertEqual(report["providers"]["telegram"]["provider"], "mock-telegram")
        self.assertIn("telegram_ignored_in_mock", {r["id"] for r in report["requirements"]})

    def test_rejects_untyped_inputs(self):
        with self.assertRaises(ValueError):
            readiness_report({"mode": "mock"})  # type: ignore[arg-type]
        for flag in ("telegram_configured", "deepgram_configured", "parser_configured", "verified_audio"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                readiness_report(AppConfig(), **{flag: 1})


class DatabaseAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="till-m4-config-"))
        self.engines = []

    def tearDown(self):
        for engine in self.engines:
            engine.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def engine(self, name, receiver=None, checkpoint=True):
        engine = OrderEngine(self.tmp / name)
        self.engines.append(engine)
        if receiver is not None:
            engine.provision_seller("Test seller", receiver)
            if checkpoint:
                engine.initialize_checkpoint(1, Checkpoint(None, None))
        return engine

    def message(self, config, engine):
        with self.assertRaises(ValueError) as caught:
            check_database_alignment(config, engine)
        self.assertNotIn(RAW[2:], str(caught.exception))
        self.assertNotIn(str(self.tmp), str(caught.exception))
        return str(caught.exception)

    def test_alignment(self):
        config = live(database_path=str(self.tmp / "live.db"))
        mock_db = self.engine("mock.db", payments.SYNTHETIC_RECEIVER)
        live_db = self.engine("live.db", RAW)
        other = self.engine("other.db", "0:" + "cd" * 32)
        empty = self.engine("empty.db")
        no_cp = self.engine("nocp.db", RAW, checkpoint=False)

        check_database_alignment(config, live_db)
        check_database_alignment(AppConfig(), mock_db)
        self.assertIn("mock mode", self.message(config, mock_db))
        self.assertIn("mock mode must use its own database", self.message(AppConfig(), live_db))
        self.assertIn("does not match", self.message(config, other))
        self.assertIn("provision", self.message(config, empty))
        self.assertIn("checkpoint", self.message(config, no_cp))


if __name__ == "__main__":
    unittest.main()
