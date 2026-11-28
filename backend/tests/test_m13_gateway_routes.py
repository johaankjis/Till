"""M13 B-11 (docs/91): the published gateway (deploy/m6c/nginx.conf) proxies every backend route the companion
uses, and nothing it must not publish.

The test parses the server block's ``location`` directives and selects one per request path the way nginx does
(exact ``=`` match; else the longest prefix, unless a regex location matches, regexes tried in file order).
A path is "proxied" when the selected location has ``proxy_pass`` to the backend. Offline; reads one file.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import merchant_contracts as mc

REPO = Path(__file__).resolve().parents[2]
CONF = REPO / "deploy" / "m6c" / "nginx.conf"
BACKEND = "http://127.0.0.1:18681"


def locations():
    text = CONF.read_text(encoding="utf-8")
    server = text[text.index("server {"):]
    out = []
    for m in re.finditer(r"location\s+(=|~\*|~|\^~)?\s*(\S+)\s*\{", server):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(server[i], 0)
            i += 1
        out.append((m.group(1) or "", m.group(2), server[m.end():i - 1]))
    return out


def select(path):
    locs = locations()
    for kind, pattern, body in locs:
        if kind == "=" and path == pattern:
            return body
    prefixes = [(p, b, k) for k, p, b in locs if k in ("", "^~") and path.startswith(p)]
    best = max(prefixes, key=lambda x: len(x[0]), default=None)
    if best is not None and best[2] == "^~":
        return best[1]
    for kind, pattern, body in locs:
        if kind in ("~", "~*") and re.search(pattern, path, re.I if kind == "~*" else 0):
            return body
    return None if best is None else best[1]


def proxied(path):
    body = select(path)
    return body is not None and f"proxy_pass {BACKEND};" in body


COMPANION_ROUTES = [
    "/health", "/pair", "/seller/readiness", "/seller/today", "/ws",
    mc.ROUTE_ME, mc.ROUTE_PAIRING_CODE, mc.ROUTE_PROFILE, mc.ROUTE_REVOKE_SESSIONS, mc.ROUTE_LOGOUT,
    "/orders/TILL-23456789ABCD", "/pay/TILL-23456789ABCD", "/telegram/webhook",
]
NOT_PUBLISHED = [mc.ROUTE_REGISTER, "/merchants", "/merchants/", "/demo/messages", "/demo/transactions", "/docs",
                 "/openapi.json", "/redoc", "/merchantsx", "/sessions", "/healthz", "/seller-x"]


def test_the_contract_routes_are_the_ones_the_manager_verified():
    assert (mc.ROUTE_ME, mc.ROUTE_PAIRING_CODE, mc.ROUTE_PROFILE, mc.ROUTE_REVOKE_SESSIONS, mc.ROUTE_LOGOUT,
            mc.ROUTE_REGISTER) == ("/merchant/me", "/merchant/pairing-code", "/merchant/profile",
                                   "/merchant/sessions/revoke", "/session/logout", "/merchants/register")


@pytest.mark.parametrize("path", COMPANION_ROUTES)
def test_every_backend_route_the_companion_uses_is_proxied(path):
    assert proxied(path), path


@pytest.mark.parametrize("path", NOT_PUBLISHED)
def test_registration_demo_and_schema_routes_are_not_published(path):
    assert not proxied(path), path


def test_demo_is_an_explicit_404_and_everything_else_is_the_static_companion():
    assert "return 404;" in select("/demo/transactions")
    assert "try_files" in select("/docs") and "try_files" in select(mc.ROUTE_REGISTER)
    assert "Upgrade $http_upgrade" in select("/ws")      # the WebSocket location keeps its upgrade headers
