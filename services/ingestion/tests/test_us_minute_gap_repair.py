import datetime as dt

from ingestion.us_minute_gap_repair import (
    MAX_EMPTY_RESULTS,
    ProviderWindowShort,
    missing_minute_error,
    retry_after,
)

T = dt.datetime(2026, 11, 30, 15, 38, tzinfo=dt.UTC)
M = dt.timedelta(minutes=1)


def test_minute_between_returned_bars_is_real_silence():
    assert missing_minute_error(T, [T - M, T + M], None) is None


def test_empty_reply_is_retried_not_given_up():
    err = missing_minute_error(T, [], None)
    assert isinstance(err, ProviderWindowShort)
    retry = retry_after(T, failures=0, empty_results=MAX_EMPTY_RESULTS - 1, error=err)
    assert retry.next_attempt_at is not None and retry.empty_results == MAX_EMPTY_RESULTS - 1
    assert retry.last_result == "ProviderWindowShort"


def test_reply_ending_before_the_minute_is_retried():
    assert isinstance(missing_minute_error(T, [T - 5 * M, T - M], None), ProviderWindowShort)
    assert isinstance(missing_minute_error(T, [T, T + M], None), ProviderWindowShort)   # edge = not bracketed


def test_broker_error_passes_through():
    boom = RuntimeError("x")
    assert missing_minute_error(T, [T - M, T + M], boom) is boom


def test_silence_still_gives_up_after_max_empty_results():
    retry = retry_after(T, failures=0, empty_results=MAX_EMPTY_RESULTS - 1, error=None)
    assert retry.next_attempt_at is None and retry.last_result == "provider_returned_no_bar"


def test_stream_conid_cache_roundtrip_and_bad_file(tmp_path):
    from ingestion.us_intraday_1m_stream import load_conid_cache, save_conid_cache
    path = tmp_path / "c.json"
    assert load_conid_cache(path) == {}
    save_conid_cache({"spy": "756733", "BAD": "x"}, path)
    assert load_conid_cache(path) == {"SPY": "756733"}
    path.write_text("{not json")
    assert load_conid_cache(path) == {}



def test_off_hours_failures_back_off_to_15_minutes_rth_stays_fast():
    err = RuntimeError("IntradayDataUnavailable")
    rth = [retry_after(T, failures=f, empty_results=0, error=err).next_attempt_at - T for f in range(0, 9)]
    off = [retry_after(T, failures=f, empty_results=0, error=err, in_rth=False).next_attempt_at - T for f in range(0, 9)]
    assert max(rth).total_seconds() == 120                       # unchanged fast cycle in RTH
    assert off[0].total_seconds() == 15 and max(off).total_seconds() == 900


def test_due_query_puts_any_rth_minute_of_today_before_premarket():
    from ingestion.us_minute_gap_repair import _DUE
    sql = str(_DUE)
    assert sql.index(":priority_start") < sql.index(":rth_start") < sql.index("session_date = :day DESC")
