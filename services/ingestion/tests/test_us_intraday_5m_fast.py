"""Realtime step 2 (2026-11-29): fast five-minute pass + md:bars_5m push."""
import asyncio
import datetime as dt
import json
from types import SimpleNamespace

from ingestion import us_worker
from ingestion.us_intraday_5m_derived import window

ET = dt.timezone(dt.timedelta(hours=-5))


def test_window_opens_after_the_requested_settle():
    first_close = dt.datetime(2026, 12, 1, 9, 35, tzinfo=ET)
    assert window(first_close + dt.timedelta(seconds=4), dt.timedelta(seconds=3)) is not None
    assert window(first_close + dt.timedelta(seconds=4)) is None            # default 70 s settle


class Redis:
    def __init__(self): self.sent = []
    async def publish(self, channel, data): self.sent.append((channel, json.loads(data)))


def run(monkeypatch, stats, env="3"):
    seen = {}
    async def derive(codes, *, now, settle=None):
        seen["settle"] = settle; return stats
    async def universe(now): return ("SPY",)
    monkeypatch.setattr(us_worker, "derive_us_intraday_5m_once", derive)
    monkeypatch.setattr(us_worker, "minute_universe", universe)
    monkeypatch.setattr(us_worker, "get_settings", lambda: SimpleNamespace(us_intraday_5m_mode="derived"))
    monkeypatch.setenv("US_INTRADAY_5M_FAST_SETTLE_SECONDS", env)
    redis = Redis()
    out = asyncio.run(us_worker.derive_us_intraday_5m_fast({"redis": redis}))
    return out, redis.sent, seen


def test_fast_pass_uses_short_settle_and_pushes(monkeypatch):
    out, sent, seen = run(monkeypatch, {"buckets": 3, "provisional": 3, "codes": 3})
    assert seen["settle"] == dt.timedelta(seconds=3)
    assert sent and sent[0][0] == "md:bars_5m" and sent[0][1]["kind"] == "fast" and sent[0][1]["buckets"] == 3


def test_no_push_without_new_buckets_and_off_switch(monkeypatch):
    assert run(monkeypatch, {"buckets": 0, "provisional": 0, "codes": 0})[1] == []
    out, sent, seen = run(monkeypatch, {"buckets": 1}, env="off")
    assert out == "us_intraday_5m_fast=off" and sent == [] and seen == {}
