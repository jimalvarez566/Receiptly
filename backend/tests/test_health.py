"""Tests for the liveness (/health) and readiness (/health/db) endpoints."""
from httpx import ASGITransport, AsyncClient

import app.main as main_module
from app.main import app
from tests.conftest import test_engine


async def _get(path: str):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.get(path)


async def test_health_is_unchanged():
    resp = await _get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_health_db_ok_against_test_database(monkeypatch):
    # Use the NullPool test engine so no pooled connection outlives this
    # test's event loop.
    monkeypatch.setattr(main_module, "engine", test_engine)
    resp = await _get("/health/db")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


class _FailingEngine:
    def connect(self):
        raise OSError("could not connect to host secret-db.example.com:5432 password=hunter2")


async def test_health_db_unavailable_hides_details(monkeypatch):
    monkeypatch.setattr(main_module, "engine", _FailingEngine())
    resp = await _get("/health/db")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable"}
    body = resp.text
    assert "secret-db" not in body
    assert "hunter2" not in body
    assert "5432" not in body


class _HangingConnection:
    async def __aenter__(self):
        import asyncio

        await asyncio.sleep(3600)

    async def __aexit__(self, *exc):
        return False


class _HangingEngine:
    def connect(self):
        return _HangingConnection()


async def test_health_db_times_out_with_generic_503(monkeypatch):
    monkeypatch.setattr(main_module, "engine", _HangingEngine())
    monkeypatch.setattr(main_module, "DB_HEALTH_TIMEOUT_SECONDS", 0.05)
    resp = await _get("/health/db")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable"}
