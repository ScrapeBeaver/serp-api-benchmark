"""Corrections: recorded failures that were our own problem, read as void."""

from __future__ import annotations

import datetime as dt

import yaml
from conftest import BENCH, ROOT
from test_config import base, error, write
from test_report import record

from serp_bench.config import config_hash, load_config
from serp_bench.models import OUTCOME_DELIVERED, OUTCOME_VOID, VOID_AUTH_OR_CREDITS
from serp_bench.summary import corrected, measure

RULE = {
    "provider": "serper",
    "since": "2026-12-18T00:25:30Z",
    "until": "2026-12-20T11:00:00Z",
    "http_status": 400,
    "reason": "Our prepaid credits ran out; every search came back with HTTP 400.",
}


def rules(tmp_path, *entries: dict) -> list:
    data = base()
    data["corrections"] = list(entries)
    return load_config(write(tmp_path, data)).corrections


def failed(at: str, status: int = 400, provider: str = "serper", outcome: str = "http_4xx"):
    return record(outcome, provider=provider, started_at=at, http_status=status)


def test_the_shipped_file_names_its_corrections():
    """Each one says what happened, in words, and stands for a provider that is measured."""
    config = load_config(BENCH)
    assert [c.provider for c in config.corrections] == ["serper", "oxylabs"]
    first = config.corrections[0]
    assert first.since == dt.datetime(2026, 12, 18, 0, 25, 30, tzinfo=dt.UTC)
    assert first.void == VOID_AUTH_OR_CREDITS
    assert "credits ran out" in first.reason


def test_a_named_failure_is_read_as_void(tmp_path):
    inside = failed("2026-12-19T09:30:00.000Z")
    out = corrected([inside], rules(tmp_path, RULE))
    assert (out[0].outcome, out[0].void_reason) == (OUTCOME_VOID, VOID_AUTH_OR_CREDITS)
    # The stored record is left as it was.
    assert (inside.outcome, inside.void_reason) == ("http_4xx", None)


def test_only_what_the_correction_names_is_touched(tmp_path):
    kept = [
        failed("2026-12-18T00:25:26.000Z"),  # before the stretch
        failed("2026-12-20T18:30:00.000Z"),  # after it
        failed("2026-12-19T09:30:00.000Z", status=500, outcome="http_5xx"),  # another answer
        failed("2026-12-19T09:30:00.000Z", provider="serpapi"),  # another provider
        record(OUTCOME_DELIVERED, provider="serper", started_at="2026-12-19T09:30:00.000Z"),
    ]
    out = corrected(kept, rules(tmp_path, RULE))
    assert [r.outcome for r in out] == [r.outcome for r in kept]


def test_a_corrected_stretch_leaves_the_success_share(tmp_path):
    day = [
        record(OUTCOME_DELIVERED, provider="serper", started_at="2026-12-19T09:00:00.000Z"),
        failed("2026-12-19T09:30:00.000Z"),
        failed("2026-12-19T09:31:00.000Z"),
    ]
    before, after = measure(day), measure(corrected(day, rules(tmp_path, RULE)))
    assert (before["tasks"], before["void"]) == (3, 0)
    assert (after["tasks"], after["void"]) == (1, 2)
    assert after["success"][0] == 100.0 > before["success"][0]


def test_without_corrections_the_records_are_returned_as_they_are():
    records = [failed("2026-12-19T09:30:00.000Z")]
    assert corrected(records, []) is records


def test_a_correction_needs_utc_a_real_stretch_and_a_measured_provider(tmp_path):
    data = base()
    data["corrections"] = [RULE | {"since": "2026-12-18T00:25:30"}]
    assert "time zone" in error(tmp_path, data)
    data["corrections"] = [RULE | {"until": "2026-12-17T00:00:00Z"}]
    assert "`since` must be before `until`" in error(tmp_path, data)
    data["corrections"] = [RULE | {"provider": "nobody"}]
    assert "not in `providers`" in error(tmp_path, data)
    data["corrections"] = [RULE | {"reason": "ours"}]
    assert "reason" in error(tmp_path, data)


def test_a_correction_does_not_change_the_configuration_hash(tmp_path):
    """Runs before and after a correction measured the same thing, and stay comparable."""
    data = yaml.safe_load(BENCH.read_text(encoding="utf-8"))
    del data["starts"], data["previous"]
    for source in {pool["source"] for pool in data["pools"].values() if pool.get("source")}:
        target = tmp_path / source
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / source).read_bytes())
    with_them = config_hash(load_config(write(tmp_path, data)), tmp_path)
    data["corrections"] = []
    assert config_hash(load_config(write(tmp_path, data)), tmp_path) == with_them
