from sqlalchemy.dialects import postgresql

from ingestion.us_eod_snapshot import latest_two_bars_query


def _sql(query):
    return str(query.compile(dialect=postgresql.dialect()))


def test_universe_query_probes_latest_two_per_code_without_window():
    sql = _sql(latest_two_bars_query())
    assert "LATERAL" in sql and "LIMIT" in sql and "row_number" not in sql
    assert "ORDER BY daily_bars.date DESC" in sql and "symbols.data_status" in sql


def test_explicit_codes_are_unnested_once_each():
    query = latest_two_bars_query(["SPY", "QQQ", "SPY"])
    params = query.compile(dialect=postgresql.dialect()).params
    assert ["SPY", "QQQ"] in params.values()
    assert "unnest" in _sql(query)
