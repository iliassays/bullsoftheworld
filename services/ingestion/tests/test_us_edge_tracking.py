from __future__ import annotations

import pytest

from ingestion import us_edge_tracking as tracking


class FakeRedis:
    def __init__(self):
        self.requests = {b"SHOP": 0.0}
        self.jobs = []
        self.errors = {}

    async def zrangebyscore(self, key, lower, upper, *, start, num):
        assert key == tracking.REQUESTS_KEY
        return list(self.requests)[:num]

    async def zadd(self, key, rows):
        self.requests.update(rows)

    async def zrem(self, key, code):
        self.requests.pop(code, None)

    async def hset(self, key, code, message):
        self.errors[code] = message

    async def hdel(self, key, code):
        self.errors.pop(code, None)

    async def enqueue_job(self, *args, **kwargs):
        self.jobs.append((args, kwargs))


@pytest.mark.asyncio
async def test_discovery_registers_backfills_and_removes_durable_request(monkeypatch) -> None:
    redis = FakeRedis()
    calls = []

    async def register(code, provider, *, now):
        calls.append(("register", code))

    async def coverage(code):
        return False, False

    async def daily(provider, code, *, now, period):
        calls.append(("daily", code, period))

    async def intraday(provider, code, *, now):
        calls.append(("intraday", code))

    monkeypatch.setattr(tracking, "register_code", register)
    monkeypatch.setattr(tracking, "_coverage", coverage)
    monkeypatch.setattr(tracking, "collect_missing_daily", daily)
    monkeypatch.setattr(tracking, "collect_recent_intraday", intraday)

    result = await tracking.process_requests({"redis": redis, "us_intraday_provider": object()})
    assert result == "edge_tracking=1/1"
    assert calls == [
        ("register", "SHOP"), ("daily", "SHOP", "1y"), ("intraday", "SHOP")
    ]
    assert redis.requests == {}
    assert redis.errors == {}
    assert redis.jobs[0][0] == ("backfill_edge_intraday", "SHOP")


@pytest.mark.asyncio
async def test_failed_backfill_remains_queued_for_retry(monkeypatch) -> None:
    redis = FakeRedis()

    async def fail(code, provider, *, now):
        raise RuntimeError("gateway unavailable")

    monkeypatch.setattr(tracking, "register_code", fail)
    result = await tracking.process_requests({"redis": redis, "us_intraday_provider": object()})
    assert result == "edge_tracking=0/1"
    assert redis.requests[b"SHOP"] > 0
    assert redis.jobs == []
    assert redis.errors["SHOP"] == "Market data is temporarily unavailable; retrying."
