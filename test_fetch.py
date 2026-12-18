"""Offline: nothing here calls Datadog."""
import json
import os
import re
from datetime import datetime, timezone

import pytest
from datadog_api_client.exceptions import ApiException, NotFoundException

import fetch
import replay


def test_json_round_trip(tmp_path):
    details = {"name": "T", "created_at": datetime(2024, 1, 2, tzinfo=timezone.utc)}
    fetch.process_to_json({"test_name": "T", "details": details}, "T.json", str(tmp_path))
    assert fetch.extract_json("T", str(tmp_path)) == {"name": "T", "created_at": "2024-01-02T00:00:00+00:00"}


class Reply(dict):
    def to_dict(self):
        return json.loads(json.dumps(self))


@pytest.fixture
def datadog(monkeypatch):
    """A stand-in for Datadog: `online` holds its tests by id, `fail` makes every update raise."""
    class Datadog:
        online, fail = {}, None

        def __init__(self, _client=None):
            pass

        def list_tests(self):
            return Reply(tests=[{"public_id": i, "name": t["name"], "type": t["type"]} for i, t in self.online.items()])

        def get_browser_test(self, public_id):
            return Reply(self.online[public_id], public_id=public_id)

        def update_browser_test(self, public_id, body):
            if Datadog.fail:
                raise Datadog.fail
            if public_id not in self.online:
                raise NotFoundException(404)
            self.online[public_id] = body

        def create_synthetics_browser_test(self, body):
            public_id = f"new-{len(self.online)}"
            self.online[public_id] = body
            return Reply(body, public_id=public_id)

    monkeypatch.setattr(fetch, "SyntheticsApi", Datadog)
    return Datadog


def browser_test(name, message="", subtest=None):
    steps = [{"type": "playSubTest", "name": "Sub", "params": {"subtestPublicId": subtest}}] if subtest else []
    return {"name": name, "type": "browser", "message": message, "config": {}, "options": {}, "locations": [],
            "steps": steps, "tags": []}


def save(folder, public_id, details):
    data = {"test_name": details["name"], "details": {**details, "public_id": public_id}}
    (folder / f"{details['name']}.json").write_text(json.dumps(data))


def test_fetch_skips_api_tests_and_survives_a_slash(datadog, tmp_path):
    datadog.online = {"a": browser_test("In / Out"), "b": {"name": "Api", "type": "api"}, "c": browser_test("C")}
    assert fetch.fetch("full", dir=str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == ["C.json", "In _ Out.json"]
    assert not fetch.fetch("single", "Missing", str(tmp_path))


def test_failed_throw_makes_no_duplicate_and_keeps_the_edit(datadog, tmp_path):
    datadog.online = {"a": browser_test("A", "online")}
    save(tmp_path, "a", browser_test("A", "my edit"))
    datadog.fail = ApiException(429, "Too Many Requests")
    with pytest.raises(ApiException):
        fetch.throw("A", str(tmp_path))
    assert list(datadog.online) == ["a"]
    assert fetch.extract_json("A", str(tmp_path))["message"] == "my edit"
    datadog.fail = None
    fetch.throw("A", str(tmp_path))
    assert datadog.online["a"]["message"] == "my edit"


def test_traversal_edit_throws_only_what_changed(datadog, tmp_path, monkeypatch):
    datadog.online = {"a": browser_test("A", "newer"), "b": browser_test("B", "newer")}
    save(tmp_path, "a", browser_test("A", "old"))
    save(tmp_path, "b", browser_test("B", "old"))
    fetch.traversal_edit("xpath", str(tmp_path))
    assert [t["message"] for t in datadog.online.values()] == ["newer", "newer"]

    def edit_a(data, _type):
        if data["test_name"] == "A":
            data["details"]["message"] = "edited"
    monkeypatch.setattr(fetch, "edit", edit_a)
    datadog.fail = ApiException(429, "Too Many Requests")
    with pytest.raises(ApiException):
        fetch.traversal_edit("", str(tmp_path))
    datadog.fail = None
    fetch.traversal_edit("", str(tmp_path))         # the failed edit is tried again, not skipped
    assert [t["message"] for t in datadog.online.values()] == ["edited", "newer"]


@pytest.mark.parametrize("wrap", [True, False])     # fetch() files, backup_all.py files
def test_full_restore_relinks_subtests_at_any_depth(datadog, tmp_path, wrap):
    datadog.online = {}
    tests = {"p": browser_test("A parent", subtest="c"), "c": browser_test("Child", subtest="g"),
             "g": browser_test("Grandchild")}
    for public_id, details in tests.items():
        details = {**details, "public_id": public_id}
        (tmp_path / f"{public_id}.json").write_text(json.dumps({"details": details} if wrap else details))
    (tmp_path / "index.json").write_text(json.dumps({"count": 3, "tests": []}))
    for _ in range(2):                              # a second run must not create them again
        assert fetch.full_restore(str(tmp_path))
        ids = {t["name"]: i for i, t in datadog.online.items()}
        assert len(datadog.online) == 3
        for parent, child in (("A parent", "Child"), ("Child", "Grandchild")):
            assert datadog.online[ids[parent]]["steps"][0]["params"]["subtestPublicId"] == ids[child]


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
    assert re.fullmatch(r"qa\+\d{4}@x\.com", replay.local_value({"pattern": "qa+{{ numeric(4) }}@x.com"}))
    assert replay.local_value({"pattern": "{{ date(0d, YYYY) }}", "example": "2024"}) == "2024"


def test_replay_finds_subtests_by_id(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "TESTS", str(tmp_path))
    save(tmp_path, "admin", browser_test("Login Admin"))
    step = {"name": "Login", "params": {"subtestPublicId": "login"}}
    with pytest.raises(SystemExit):
        replay.find_subtest(step)
    save(tmp_path, "login", browser_test("Renamed"))
    assert replay.find_subtest(step)["name"] == "Renamed"


def test_replay_click_reaches_a_covered_button_past_hidden_copies():
    from playwright.sync_api import Error, sync_playwright
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=[replay.NO_RUM])
        except Error:
            pytest.skip("Chromium is not installed")
        page = browser.new_page()
        page.set_content("""<button style="display:none">Save</button><button onclick="window.hit='button'">Save</button>
            <div style="position:fixed; inset:0" onclick="window.hit='overlay'"></div>""")
        forced = []
        step = {"type": "click", "params": {"element": {"userLocator": {"values": [{"type": "xpath", "value": "//button"}]}}}}
        replay.run_step(page, step, {}, 20, forced)
        assert page.evaluate("window.hit") == "button" and forced
        browser.close()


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
    assert (start.weekday(), end.weekday(), (end - start).days) == (6, 6, 7)


def test_rum_writer_skips_known_events_and_cuts_long_text(monkeypatch):
    pd = pytest.importorskip("pandas")
    sa = pytest.importorskip("sqlalchemy")
    monkeypatch.syspath_prepend(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rum"))
    import sql_writer
    engine = sa.create_engine("sqlite://", poolclass=sa.pool.StaticPool)
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE rum_errors (rum_event_id NVARCHAR(64), timestamp_utc DATETIME, view_url NVARCHAR(5))"))
    monkeypatch.setattr(sql_writer, "_engine", lambda: engine)

    def week(*ids):
        return pd.DataFrame([{"rum_event_id": i, "timestamp_utc": pd.Timestamp(f"2026-12-0{i}T01:02:03Z"),
                              "view_url": "abcd\U0001F600" if i == "1" else None} for i in ids])
    assert sql_writer.write_rum_errors(week("1", "2")) == 2
    assert sql_writer.write_rum_errors(week("1", "2", "3")) == 1
    assert sql_writer.write_rum_errors(week("1", "2", "3")) == 0
    with engine.begin() as conn:
        rows = conn.execute(sa.text("SELECT rum_event_id, view_url FROM rum_errors ORDER BY 1")).all()
    assert rows == [("1", "abcd"), ("2", None), ("3", None)]


def test_rum_cap_keeps_the_newest_and_says_so(monkeypatch, capsys):
    pytest.importorskip("pandas")
    monkeypatch.setenv("DD_API_KEY", "x")
    monkeypatch.setenv("DD_APP_KEY", "x")
    monkeypatch.syspath_prepend(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rum"))
    import rum

    class Api:
        def __init__(self, _client):
            pass

        def list_rum_events_with_pagination(self, **_kwargs):
            return (Reply(id=str(i), attributes={"timestamp": "2026-12-14T01:02:03Z"}) for i in range(3))
    monkeypatch.setattr(rum, "RUMApi", Api)
    monkeypatch.setenv("DD_RUM_MAX_EVENTS", "2")
    assert len(rum.fetch_rum_errors_dataframe()) == 2 and "WARNING" in capsys.readouterr().out
    monkeypatch.setenv("DD_RUM_MAX_EVENTS", "")
    assert len(rum.fetch_rum_errors_dataframe()) == 3 and "WARNING" not in capsys.readouterr().out
