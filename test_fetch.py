"""Offline: nothing here calls Datadog."""
import json
import os
from datetime import datetime, timezone

import pytest

import fetch
import replay


def test_json_round_trip(tmp_path):
    details = {"name": "T", "created_at": datetime(2024, 1, 2, tzinfo=timezone.utc)}
    fetch.process_to_json({"test_name": "T", "details": details}, "T.json", str(tmp_path))
    assert fetch.extract_json("T", str(tmp_path)) == {"name": "T", "created_at": "2024-01-02T00:00:00+00:00"}


def test_replay_finds_exact_name_before_prefix(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "TESTS", str(tmp_path))
    for name in ("Login", "Login Admin"):
        (tmp_path / f"{name}.json").write_text(json.dumps({"details": {"name": name}}))
    assert replay.find_test("Login")["name"] == "Login"
    assert replay.find_test("Login A")["name"] == "Login Admin"
    with pytest.raises(SystemExit):
        replay.find_test("L")


def test_replay_variables(monkeypatch):
    monkeypatch.setenv("SITE", "https://example.com")
    values = replay.global_values({"SITE"})
    assert replay.sub("{{ SITE }}/x/{{ OTHER }}", values) == "https://example.com/x/{{ OTHER }}"
    assert replay.local_value({"pattern": "{{ numeric(8) }}"}).isdigit()


def test_rum_rows_match_the_sql_table(monkeypatch):
    pytest.importorskip("pandas")
    monkeypatch.setenv("DD_API_KEY", "x")
    monkeypatch.setenv("DD_APP_KEY", "x")
    here = os.path.dirname(os.path.abspath(__file__))
    monkeypatch.syspath_prepend(os.path.join(here, "rum"))
    import rum
    row = rum.flatten_event_row({"id": "1", "attributes": {"tags": ["env:test"], "attributes": {}}})
    assert row["env"] == "test"
    schema = open(os.path.join(here, "rum", "schema.sql")).read()
    assert all(f" {col} " in schema for col in row)
    start, end = rum._last_week_window()
    assert (start.weekday(), end.weekday(), (end - start).days) == (0, 6, 6)
