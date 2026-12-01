"""Tests for the rate-limit client key (rightmost X-Forwarded-For entry)."""
from starlette.requests import Request

from app.api.v1.receipts import limiter
from app.ratelimit import client_ip


def _request(xff: str | None = None, client=("10.0.0.5", 12345)) -> Request:
    headers = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": client,
    }
    return Request(scope)


def test_no_header_uses_client_host():
    assert client_ip(_request()) == "10.0.0.5"


def test_single_entry():
    assert client_ip(_request("1.1.1.1")) == "1.1.1.1"


def test_rightmost_entry_wins_over_spoofed_left_entries():
    assert client_ip(_request("spoofed, 2.2.2.2")) == "2.2.2.2"
    assert client_ip(_request("9.9.9.9, 8.8.8.8, 3.3.3.3")) == "3.3.3.3"


def test_whitespace_and_empty_entries_are_ignored():
    assert client_ip(_request("  4.4.4.4  ")) == "4.4.4.4"
    assert client_ip(_request("5.5.5.5, , ")) == "5.5.5.5"
    assert client_ip(_request(" ,6.6.6.6,")) == "6.6.6.6"


def test_empty_header_falls_back_to_client_host():
    assert client_ip(_request("")) == "10.0.0.5"
    assert client_ip(_request(" , ")) == "10.0.0.5"


def test_limiter_uses_client_ip():
    assert limiter._key_func is client_ip
