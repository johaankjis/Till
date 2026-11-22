"""Bounded, read-only toncenter testnet inspection."""
import argparse
import base64
import binascii
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit

ENDPOINT = "https://testnet.toncenter.com/api/v3/transactions"
PUBLIC_ACCOUNT = "0QD36XRy1ISfSB8zmlSQKBsa5bmeixAWwD6vUUhOXXur8ZLd"
CODE = re.compile(r"(?<![\w-])TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}(?![\w-])")


def canonical(address, *, test_flag=False):
    if not test_flag and re.fullmatch(r"(?:0|-1):[a-fA-F0-9]{64}", address):
        return address.lower()
    if re.fullmatch(r"[A-Za-z0-9_-]{48}", address):
        wire = base64.urlsafe_b64decode(address)
        tags = (0x91, 0xD1) if test_flag else (0x11, 0x51, 0x91, 0xD1)
        if wire[0] in tags and wire[1] in (0, 255):
            if binascii.crc_hqx(wire[:34], 0) == int.from_bytes(wire[34:], "big"):
                chain = int.from_bytes(wire[1:2], "big", signed=True)
                return f"{chain}:{wire[2:34].hex()}"
    raise ValueError("invalid or unsupported address")


def uint(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,40}", value):
        raise ValueError("expected a decimal string")
    return int(value)


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def payment_links(address, amount, code):
    canonical(address, test_flag=True)
    if len(amount) > 32 or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,9})?", amount):
        raise ValueError("invalid decimal amount")
    whole, _, fraction = amount.partition(".")
    nano = int(whole) * 10**9 + int(fraction.ljust(9, "0"))
    if not 0 < nano <= 20_000_000_000 or not CODE.fullmatch(code):
        raise ValueError("amount or full order code outside Till contract")
    suffix = f"/transfer/{address}?" + urlencode({"amount": str(nano), "text": code})
    return {"ton_uri": "ton:/" + suffix, "tonkeeper_https_candidate": "https://app.tonkeeper.com" + suffix}


def read_page(account, limit, end_lt=None, *, endpoint=ENDPOINT, start_lt=None):
    if endpoint != ENDPOINT:
        raise ValueError("endpoint is outside the testnet allowlist")
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    params = {"account": canonical(account), "limit": limit, "sort": "desc"}
    for key, bound in (("end_lt", end_lt), ("start_lt", start_lt)):
        if bound is not None:
            params[key] = str(uint(bound))
    target = urlsplit(endpoint)
    connection = http.client.HTTPSConnection(target.hostname, timeout=10)
    try:
        connection.request("GET", target.path + "?" + urlencode(params))
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ValueError("redirect rejected before following Location")
        if response.status in (401, 403):
            raise ValueError(f"HTTP {response.status}: public access unavailable; credential step blocked")
        if response.status != 200:
            raise ValueError(f"testnet HTTP {response.status}")
        body = response.read(8_000_001)
        if len(body) > 8_000_000:
            raise ValueError("response exceeds probe size bound")
        return json.loads(body)["transactions"]
    finally:
        connection.close()


def hash_hex(value):
    decoded = base64.b64decode(value, validate=True)
    if len(decoded) != 32:
        raise ValueError("expected 256-bit transaction hash")
    return decoded.hex()


def identity(tx):
    return hash_hex(tx["hash"]), str(uint(tx["lt"]))


def predecessor(tx):
    return hash_hex(tx["prev_trans_hash"]), str(uint(tx["prev_trans_lt"]))


def verify_window(rows, account):
    for row in rows:
        if canonical(row["account"]) != account:
            raise ValueError("unexpected account in response")
        identity(row)
        predecessor(row)
    for newer, older in zip(rows, rows[1:]):
        if predecessor(newer) != identity(older) or uint(newer["lt"]) <= uint(older["lt"]):
            raise ValueError("account history gap or duplicate")


def normalize(tx, account, observed_at):
    account = canonical(account)
    if canonical(tx["account"]) != account:
        raise ValueError("unexpected account")
    tx_hash, tx_lt = identity(tx)
    previous_hash, previous_lt = predecessor(tx)
    msg = tx.get("in_msg") or {}
    destination = canonical(msg["destination"]) if msg.get("destination") else None
    source = canonical(msg["source"]) if msg.get("source") else None
    value = msg.get("value")
    amount = uint(value) if value is not None else None
    decoded = (msg.get("message_content") or {}).get("decoded") or {}
    text = decoded.get("comment")
    comment = text if decoded.get("@type") == "text_comment" and isinstance(text, str) else None
    codes = CODE.findall(comment.strip().upper()) if comment is not None else []
    desc = tx.get("description") or {}
    credit = (desc.get("credit_ph") or {}).get("credit")
    compute = desc.get("compute_ph") or {}
    action = desc.get("action") or {}
    evidence = {
        "internal_to_account": source is not None and destination == account,
        "positive_incoming_value": amount is not None and amount > 0,
        "empty_extra_currencies": msg.get("value_extra_currencies") == {},
        "finalized_non_emulated": tx.get("finality") == "finalized" and tx.get("emulated") is False,
        "ordinary_non_destroyed": desc.get("type") == "ord" and desc.get("destroyed") is False,
        "non_aborted": desc.get("aborted") is False,
        "not_bounced": msg.get("bounced") is False,
        "no_bounce_phase": desc.get("bounce") is None,
        "full_credit": credit is not None and uint(credit) == amount,
        "compute_success": compute.get("skipped") is False and compute.get("success") is True,
        "action_success": action.get("success") is True and action.get("valid") is True
        and action.get("no_funds") is False,
        "plain_payload_recognized": (
            decoded.get("@type") == "empty_cell" and "opcode" in msg and msg["opcode"] is None
        ) or (msg.get("opcode") == "0x00000000" and comment is not None),
    }
    return {
        "network": "testnet",
        "receiving_account": account,
        "in_msg_destination": destination,
        "tx_hash": tx_hash,
        "tx_lt": tx_lt,
        "prev_tx_hash": previous_hash,
        "prev_tx_lt": previous_lt,
        "chain_time": utc(tx["now"]),
        "observed_at": observed_at,
        "amount_nano": str(amount) if amount is not None else None,
        "comment": comment,
        "single_till_code": codes[0] if len(codes) == 1 else None,
        "acceptance_evidence": evidence,
        "acceptance": "supported_incoming" if all(evidence.values()) else "outside_supported_case",
    }


def inspect_window(account, limit, pages):
    if pages not in (1, 2):
        raise ValueError("probe permits one or two pages")
    account = canonical(account)
    rows = read_page(account, limit)
    verify_window(rows, account)
    for _ in range(1, pages):
        if not rows or predecessor(rows[-1]) == ("0" * 64, "0"):
            break
        next_rows = read_page(account, limit, predecessor(rows[-1])[1])
        if not next_rows:
            raise ValueError("expected predecessor page is empty")
        verify_window([rows[-1], *next_rows], account)
        rows.extend(next_rows)
    observed_at = utc(datetime.now(timezone.utc).timestamp())
    return {
        "status": "live-tested",
        "source_url": ENDPOINT,
        "retrieval_date": observed_at[:10],
        "api_version": "v3",
        "deployment_commit": None,
        "evidence_method": "anonymous HTTPS GET, bounded account window",
        "observations": [normalize(tx, account, observed_at) for tx in rows],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    live = sub.add_parser("live")
    live.add_argument("--account", default=PUBLIC_ACCOUNT)
    live.add_argument("--limit", type=int, choices=range(1, 21), default=20, metavar="1..20")
    live.add_argument("--pages", type=int, choices=(1, 2), default=1)
    fixture = sub.add_parser("fixture")
    fixture.add_argument("file", type=Path)
    link = sub.add_parser("link")
    link.add_argument("address")
    link.add_argument("amount")
    link.add_argument("code")
    args = parser.parse_args()
    try:
        if args.command == "live":
            result = inspect_window(args.account, args.limit, args.pages)
        elif args.command == "fixture":
            data = json.loads(args.file.read_text())
            result = dict(data["provenance"])
            result["replay_status"] = "offline/mock-tested"
            result["observation"] = normalize(data["transaction"], data["account"], data["observed_at"])
        else:
            result = payment_links(args.address, args.amount, args.code)
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as exc:
        parser.exit(1, f"Probe error: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
