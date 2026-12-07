import asyncio

from ingestion import us_tc_watch
from ingestion.us_tc_watch import WATCH_KEY, plan_lane, watch_codes


class FakeRedis:
    def __init__(self, rows):
        self.rows = dict(rows)

    async def zremrangebyscore(self, key, low, high):
        assert key == WATCH_KEY
        for code, score in list(self.rows.items()):
            if score <= high:
                del self.rows[code]

    async def zrevrangebyscore(self, key, high, low, start=0, num=None):
        ordered = sorted((c for c, s in self.rows.items() if s >= low), key=lambda c: -self.rows[c])
        return [c.encode() for c in ordered[start:start + num]]


def test_watch_codes_prunes_expired_orders_newest_and_caps(monkeypatch):
    monkeypatch.setenv("US_TC_WATCH_MAX", "2")
    redis = FakeRedis({"OLD": 50, "AAA": 200, "BBB": 300, "CCC": 250, "bad code": 400})
    assert asyncio.run(watch_codes(redis, now=100)) == ("BBB", "CCC")
    assert "OLD" not in redis.rows


def test_off_switch_empties_the_lane(monkeypatch):
    monkeypatch.setenv("US_TC_WATCH_ENABLED", "0")
    assert asyncio.run(watch_codes(FakeRedis({"AAA": 999}), now=1)) == ()


def test_plan_never_touches_base_and_drops_expired_lane_codes():
    add, drop = plan_lane(base=["SPY", "NVDA"], lane=["NVDA", "NEW"], subscribed=["SPY", "NVDA", "GONE"],
                          lane_subscribed=["GONE"], total_cap=10)
    assert add == ["NEW"] and drop == ["GONE"]


def test_plan_uses_only_spare_lines():
    base = [f"B{i}" for i in range(9)]
    add, drop = plan_lane(base=base, lane=["X1", "X2", "X3"], subscribed=base, lane_subscribed=[], total_cap=10)
    assert add == ["X1"] and drop == []
    # a code promoted to base is not dropped by the lane
    add, drop = plan_lane(base=base + ["X1"], lane=[], subscribed=base + ["X1"], lane_subscribed=["X1"],
                          total_cap=10)
    assert drop == []


def test_max_total_default_is_bounded(monkeypatch):
    monkeypatch.delenv("US_TC_WATCH_MAX_TOTAL", raising=False)
    assert us_tc_watch.max_total() == 100


# ---------------------------------------------------------------- ledger + cleanup
import datetime as dt

from ingestion.us_tc_watch import deletable, ledger_key, record_lane_codes


class LedgerRedis:
    def __init__(self, members=()):
        self.sets = {}
        self.deleted = []
        if members:
            self.sets[ledger_key(dt.date(2026, 11, 30))] = {m.encode() for m in members}

    async def sadd(self, key, *codes):
        self.sets.setdefault(key, set()).update(c.encode() for c in codes)

    async def expire(self, key, ttl):
        self.ttl = ttl

    async def smembers(self, key):
        return set(self.sets.get(key, set()))

    async def delete(self, key):
        self.deleted.append(key)
        self.sets.pop(key, None)


def test_ledger_records_valid_codes_per_day():
    redis = LedgerRedis()
    asyncio.run(record_lane_codes(redis, dt.date(2026, 11, 30), ["ABCD", "bad code"]))
    assert redis.sets == {"bulls:us:tc:watch:ledger:2026-11-30": {b"ABCD"}}


def test_deletable_keeps_permanent_and_non_stream_names():
    allowed, skipped = deletable(
        ["PENNY", "NVDA", "MIXED", "EMPTY"],
        permanent={"NVDA"},
        sources_by_code={"PENNY": {"ibkr_ws_stream"}, "NVDA": {"ibkr_ws_stream"},
                         "MIXED": {"ibkr_ws_stream", "ibkr_client_portal"}},
    )
    assert allowed == ["EMPTY", "PENNY"]
    assert skipped == {"NVDA": "permanent_universe", "MIXED": "has_non_stream_rows"}


class FakeResult:
    def __init__(self, rows=None, rowcount=0):
        self._rows, self.rowcount = rows or [], rowcount

    def all(self):
        return self._rows


class FakeSession:
    def __init__(self, log):
        self.log = log

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, statement, params):
        sql = str(statement)
        self.log.append((sql.split()[0], params))
        if sql.startswith("SELECT"):
            return FakeResult([("PENNY", "ibkr_ws_stream", 1, 300), ("NVDA", "ibkr_ws_stream", 1, 900)])
        return FakeResult(rowcount=300)

    async def commit(self):
        self.log.append(("COMMIT", None))


def _patch_db(monkeypatch, log):
    import bulls.core.db as db

    monkeypatch.setattr(db, "get_sessionmaker", lambda: (lambda: FakeSession(log)))

    async def permanent(now):
        return {"NVDA"}

    monkeypatch.setattr(us_tc_watch, "permanent_universe", permanent)


def test_cleanup_dry_run_counts_and_deletes_nothing(monkeypatch):
    log = []
    _patch_db(monkeypatch, log)
    redis = LedgerRedis(["PENNY", "NVDA"])
    report = asyncio.run(us_tc_watch.cleanup_day(redis, dt.date(2026, 11, 30), now=None, apply=False))
    assert report["codes"] == ["PENNY"] and report["would_delete_rows"] == 300 and report["deleted_rows"] == 0
    assert [kind for kind, _ in log] == ["SELECT"] and not redis.deleted


def test_cleanup_apply_deletes_only_lane_only_codes_and_stream_sources(monkeypatch):
    log = []
    _patch_db(monkeypatch, log)
    redis = LedgerRedis(["PENNY", "NVDA"])
    report = asyncio.run(us_tc_watch.cleanup_day(redis, dt.date(2026, 11, 30), now=None, apply=True))
    kind, params = log[1]
    assert kind == "DELETE" and params["codes"] == ["PENNY"]
    assert params["sources"] == ["ibkr_1m_derived", "ibkr_ws_stream"]
    assert report["deleted_rows"] == 300 and redis.deleted == ["bulls:us:tc:watch:ledger:2026-11-30"]


def test_lane_conid_accepts_non_optionable_us_listing_and_ignores_foreign():
    from ingestion.us_tc_watch import select_lane_conid
    rows = [{"conid": 803244521, "symbol": "CTW", "description": "NASDAQ", "sections": [{"secType": "STK"}]},
            {"conid": 765544241, "symbol": "CTW", "description": "NSE", "sections": [{"secType": "STK", "exchange": "NSE;"}]}]
    assert select_lane_conid(rows, "ctw") == "803244521"
    two_us = rows + [{"conid": 1, "symbol": "CTW", "description": "NYSE", "sections": [{"secType": "STK"}]}]
    assert select_lane_conid(two_us, "CTW") is None
    assert select_lane_conid([{"conid": 9, "symbol": "CTWX", "description": "NASDAQ",
                               "sections": [{"secType": "STK"}]}], "CTW") is None
    assert select_lane_conid({"error": "x"}, "CTW") is None
