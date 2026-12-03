"""KYO-714: `kyo statusline` saves Claude Code's usage limits, and manages its own entry.

Every test runs under the suite's autouse ``store_home`` fixture, which points
``$KYOSEI_HOME`` and ``$CLAUDE_CONFIG_DIR`` at the test's own temporary directory, so
neither the real store home nor the real ``~/.claude/settings.json`` is read or written.
The payloads follow the field table of https://code.claude.com/docs/en/statusline.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from kyosei import cmd_statusline

from .conftest import invoke

RESETS = 1_999_999_999  # 2033: in the future for as long as this suite is run

DOCUMENTED = {
    "session_id": "abc123",
    "model": {"id": "claude-opus-5-5", "display_name": "Opus"},
    "workspace": {"current_dir": "/work"},
    "rate_limits": {
        "five_hour": {"used_percentage": 23.5, "resets_at": RESETS},
        "seven_day": {"used_percentage": 41.2, "resets_at": RESETS + 3600},
    },
}


def statusline(payload: object, *flags: str):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return invoke(["statusline", *flags], stdin=text)


def limits_file(store_home: Path) -> Path:
    return store_home / cmd_statusline.LIMITS_FILE


def settings_file() -> Path:
    return Path(os.environ["CLAUDE_CONFIG_DIR"]) / "settings.json"


# ------------------------------------------------------------------ c1: saving


def test_both_windows_are_saved_with_the_read_time_and_printed(store_home: Path) -> None:
    before = datetime.now(UTC)
    run = statusline(DOCUMENTED)
    assert run.code == 0, run
    assert run.out == "5-hour 24% · weekly 41%\n"
    saved = json.loads(limits_file(store_home).read_text(encoding="utf-8"))
    assert saved["five_hour"] == {"used_percentage": 23.5, "resets_at": RESETS}
    assert saved["seven_day"] == {"used_percentage": 41.2, "resets_at": RESETS + 3600}
    read_at = datetime.fromisoformat(saved["read_at"].replace("Z", "+00:00"))
    assert before - timedelta(seconds=1) <= read_at <= datetime.now(UTC)


def test_the_store_home_is_the_one_holding_device_tokens(store_home: Path) -> None:
    from kyosei import device_tokens

    assert cmd_statusline.limits_path().parent == device_tokens.tokens_path().parent


@pytest.mark.parametrize(
    ("window", "row"), [("five_hour", "5-hour 24%"), ("seven_day", "weekly 41%")]
)
def test_one_window_is_saved_and_printed_alone(store_home: Path, window: str, row: str) -> None:
    payload = {"rate_limits": {window: DOCUMENTED["rate_limits"][window]}}
    run = statusline(payload)
    assert run.code == 0 and run.out == f"{row}\n"
    saved = json.loads(limits_file(store_home).read_text(encoding="utf-8"))
    assert set(saved) == {"read_at", window}


def test_a_new_reading_replaces_the_last_whole(store_home: Path) -> None:
    statusline(DOCUMENTED)
    statusline({"rate_limits": {"seven_day": {"used_percentage": 50, "resets_at": RESETS}}})
    saved = json.loads(limits_file(store_home).read_text(encoding="utf-8"))
    assert "five_hour" not in saved and saved["seven_day"]["used_percentage"] == 50
    # No temporary file is left; the session's weekly figure (KYO-717) is the other file.
    assert sorted(p.name for p in store_home.iterdir() if not p.name.startswith(".")) == [
        cmd_statusline.CACHE_FILE,
        cmd_statusline.LIMITS_FILE,
    ]
    assert not [p for p in store_home.iterdir() if p.name.endswith(".tmp")]


# ------------------------------------------------- c2: silent on everything else


def _save_first(store_home: Path) -> str:
    assert statusline(DOCUMENTED).code == 0
    return limits_file(store_home).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "abc123", "model": {"id": "claude-opus-5-5"}},
        {"rate_limits": {}},
        {"rate_limits": {"five_hour": {"used_percentage": "high", "resets_at": RESETS}}},
        {"rate_limits": {"five_hour": {"used_percentage": True, "resets_at": RESETS}}},
        "{not json",
        "",
        "[1, 2]",
        "\x00\x01",
    ],
)
def test_input_with_no_usable_window_prints_nothing_and_leaves_the_file(
    store_home: Path, payload: object
) -> None:
    before = _save_first(store_home)
    run = statusline(payload)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert limits_file(store_home).read_text(encoding="utf-8") == before


def test_no_input_and_no_file_writes_nothing(store_home: Path) -> None:
    run = statusline({"session_id": "abc123"})
    assert (run.code, run.out, run.err) == (0, "", "")
    assert not limits_file(store_home).exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes through a read-only directory")
def test_an_unwritable_store_home_prints_nothing_and_leaves_the_file(store_home: Path) -> None:
    before = _save_first(store_home)
    store_home.chmod(0o500)
    try:
        run = statusline({"rate_limits": {"five_hour": {"used_percentage": 99, "resets_at": 1}}})
    finally:
        store_home.chmod(0o700)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert limits_file(store_home).read_text(encoding="utf-8") == before


def test_a_store_home_that_is_a_file_prints_nothing(tmp_path: Path, monkeypatch) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("KYOSEI_HOME", str(blocker))
    run = statusline(DOCUMENTED)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert blocker.read_text(encoding="utf-8") == "x"


# -------------------------------------------------------- c3: the settings entry


def test_install_sets_the_status_line_and_keeps_every_other_key() -> None:
    path = settings_file()
    path.parent.mkdir(parents=True)
    others = {"model": "opus", "hooks": {"Stop": [{"hooks": []}]}, "effortLevel": "high"}
    path.write_text(json.dumps(others), encoding="utf-8")
    run = invoke(["statusline", "--install"])
    assert run.code == 0, run
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after == {**others, "statusLine": {"type": "command", "command": "kyo statusline"}}
    again = invoke(["statusline", "--install", "--json"])
    assert again.code == 0 and again.json["change"] == "already set"
    assert json.loads(path.read_text(encoding="utf-8")) == after


def test_install_creates_a_missing_settings_file() -> None:
    assert invoke(["statusline", "--install"]).code == 0
    assert json.loads(settings_file().read_text(encoding="utf-8")) == {
        "statusLine": cmd_statusline.STATUS_LINE
    }


def test_a_different_status_line_is_refused_and_named_and_the_remedy_clears_it() -> None:
    path = settings_file()
    path.parent.mkdir(parents=True)
    theirs = {"type": "command", "command": "~/.claude/statusline.sh", "padding": 0}
    path.write_text(json.dumps({"model": "opus", "statusLine": theirs}), encoding="utf-8")
    refused = invoke(["statusline", "--install"])
    assert refused.code != 0
    assert "~/.claude/statusline.sh" in refused.err and str(path) in refused.err
    assert "remove that `statusLine` entry" in refused.err
    assert json.loads(path.read_text(encoding="utf-8"))["statusLine"] == theirs
    # The remedy the refusal names: remove that entry, then run the install again.
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["statusLine"]
    path.write_text(json.dumps(document), encoding="utf-8")
    assert "`kyo statusline --install`" in refused.err
    cleared = invoke(["statusline", "--install"])
    assert cleared.code == 0, cleared
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "model": "opus",
        "statusLine": cmd_statusline.STATUS_LINE,
    }


def test_uninstall_removes_only_its_own_entry() -> None:
    path = settings_file()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"model": "opus"}), encoding="utf-8")
    assert invoke(["statusline", "--install"]).code == 0
    removed = invoke(["statusline", "--uninstall"])
    assert removed.code == 0, removed
    assert json.loads(path.read_text(encoding="utf-8")) == {"model": "opus"}

    theirs = {"model": "opus", "statusLine": {"type": "command", "command": "other"}}
    path.write_text(json.dumps(theirs), encoding="utf-8")
    left = invoke(["statusline", "--uninstall", "--json"])
    assert left.code == 0 and left.json["change"] == "left alone"
    assert json.loads(path.read_text(encoding="utf-8")) == theirs


@pytest.mark.parametrize("action", ["--install", "--uninstall"])
def test_print_shows_the_change_and_writes_nothing(action: str) -> None:
    path = settings_file()
    path.parent.mkdir(parents=True)
    start = {"model": "opus"}
    if action == "--uninstall":
        start["statusLine"] = dict(cmd_statusline.STATUS_LINE)
    text = json.dumps(start)
    path.write_text(text, encoding="utf-8")
    run = invoke(["statusline", action, "--print", "--json"])
    assert run.code == 0, run
    assert run.json["written"] is False
    assert run.json["change"] == ("set" if action == "--install" else "removed")
    assert path.read_text(encoding="utf-8") == text


def test_print_alone_lists_saved_names_and_says_when_there_are_none() -> None:
    empty = invoke(["statusline", "--print"])
    assert empty.code == 0 and "no unrecognised" in empty.out
    statusline(WITH_NEW)
    listed = invoke(["statusline", "--print"])
    assert listed.code == 0, listed
    assert "opus_weekly" in listed.out and "used_percentage" in listed.out
    assert "no unrecognised" not in listed.out


@pytest.mark.parametrize("text", ["{not json", "[1]"])
def test_unreadable_settings_are_refused_and_correcting_them_clears_it(text: str) -> None:
    path = settings_file()
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    refused = invoke(["statusline", "--install"])
    assert refused.code != 0 and "Correct the file and run the command again" in refused.err
    assert path.read_text(encoding="utf-8") == text
    path.write_text("{}", encoding="utf-8")
    assert invoke(["statusline", "--install"]).code == 0


# ------------------------------------------------------------- the reading half


def test_read_limits_states_iso_reset_times(store_home: Path) -> None:
    statusline(DOCUMENTED)
    limits = cmd_statusline.read_limits()
    assert limits is not None
    assert limits["five_hour"] == {
        "used_percentage": 23.5,
        "resets_at": "2033-05-18T03:33:19.000Z",
    }
    assert limits["seven_day"]["resets_at"] == "2033-05-18T04:33:19.000Z"
    assert isinstance(limits["read_at"], str) and limits["read_at"].endswith("Z")


def test_read_limits_leaves_out_a_window_that_has_reset(store_home: Path) -> None:
    statusline(DOCUMENTED)
    between = datetime.fromtimestamp(RESETS + 60, UTC)
    limits = cmd_statusline.read_limits(now=between)
    assert limits is not None and "five_hour" not in limits and "seven_day" in limits
    after = datetime.fromtimestamp(RESETS + 7200, UTC)
    assert cmd_statusline.read_limits(now=after) is None


def test_read_limits_is_none_with_no_file_or_an_unreadable_one(store_home: Path) -> None:
    assert cmd_statusline.read_limits() is None
    store_home.mkdir(parents=True, exist_ok=True)
    limits_file(store_home).write_text("{oops", encoding="utf-8")
    assert cmd_statusline.read_limits() is None


# ------------------------------------------------ KYO-715: a session's prompt cache

EXPIRES = 1_999_999_000

CACHED = {
    **DOCUMENTED,
    "prompt_cache": {
        "warm": True,
        "caching_observed": True,
        "ttl": "5m",
        "expires_at": EXPIRES,
        "hit_ratio": 0.92,
        "recache_tokens_if_cold": 45000,
    },
}


def cache_file(store_home: Path) -> Path:
    return store_home / cmd_statusline.CACHE_FILE


def saved_sessions(store_home: Path) -> dict:
    return json.loads(cache_file(store_home).read_text(encoding="utf-8"))["sessions"]


def test_the_prompt_cache_is_saved_for_its_session_beside_the_limits(store_home: Path) -> None:
    before = datetime.now(UTC)
    run = statusline(CACHED)
    assert run.code == 0, run
    assert run.out == "5-hour 24% · weekly 41%\n"
    entry = saved_sessions(store_home)["abc123"]
    assert {key: entry[key] for key in ("warm", "expires_at", "recache_tokens_if_cold")} == {
        "warm": True,
        "expires_at": EXPIRES,
        "recache_tokens_if_cold": 45000,
    }
    assert set(entry) == {
        "warm",
        "expires_at",
        "recache_tokens_if_cold",
        "read_at",
        "weekly_at_start",
    }
    read_at = datetime.fromisoformat(entry["read_at"].replace("Z", "+00:00"))
    assert before - timedelta(seconds=1) <= read_at <= datetime.now(UTC)
    # The limits it already saved are saved as before.
    saved = json.loads(limits_file(store_home).read_text(encoding="utf-8"))
    assert saved["five_hour"] == {"used_percentage": 23.5, "resets_at": RESETS}


def test_a_cache_without_limits_is_saved_and_the_limits_file_is_left(store_home: Path) -> None:
    payload = {"session_id": "s1", "prompt_cache": {**CACHED["prompt_cache"], "warm": False}}
    run = statusline(payload)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert saved_sessions(store_home)["s1"]["warm"] is False
    assert not limits_file(store_home).exists()


def test_null_cache_fields_are_saved_as_null(store_home: Path) -> None:
    cache = {"warm": False, "expires_at": None, "recache_tokens_if_cold": None}
    assert statusline({"session_id": "s1", "prompt_cache": cache}).code == 0
    entry = saved_sessions(store_home)["s1"]
    assert entry["expires_at"] is None and entry["recache_tokens_if_cold"] is None


def test_each_session_keeps_its_own_entry_and_only_recent_ones_are_kept(
    store_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cmd_statusline, "CACHE_SESSIONS_KEPT", 2)
    moments = iter(datetime(2026, 11, 9, 12, minute, tzinfo=UTC) for minute in range(10))
    monkeypatch.setattr(cmd_statusline, "_now", lambda: next(moments))
    for session in ("one", "two", "three"):
        cmd_statusline.record(json.dumps({**CACHED, "session_id": session}))
    assert set(saved_sessions(store_home)) == {"two", "three"}
    cmd_statusline.record(json.dumps({**CACHED, "session_id": "two"}))
    cmd_statusline.record(json.dumps({**CACHED, "session_id": "four"}))
    assert set(saved_sessions(store_home)) == {"two", "four"}


@pytest.mark.parametrize(
    "payload",
    [
        {"prompt_cache": CACHED["prompt_cache"]},
        {"session_id": "", "prompt_cache": CACHED["prompt_cache"]},
        {"session_id": 7, "prompt_cache": CACHED["prompt_cache"]},
        {"session_id": "abc123", "prompt_cache": "warm"},
        {"session_id": "abc123", "prompt_cache": {"warm": "yes"}},
        {"session_id": "abc123", "prompt_cache": {"warm": True, "expires_at": "soon"}},
        {"session_id": "abc123", "prompt_cache": {"warm": True, "recache_tokens_if_cold": True}},
    ],
)
def test_a_malformed_cache_prints_nothing_and_leaves_the_cache_file(
    store_home: Path, payload: dict
) -> None:
    assert statusline({"session_id": "abc123", "prompt_cache": CACHED["prompt_cache"]}).code == 0
    before = cache_file(store_home).read_text(encoding="utf-8")
    run = statusline(payload)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert cache_file(store_home).read_text(encoding="utf-8") == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes through a read-only directory")
def test_an_unwritable_home_with_a_cache_prints_nothing(store_home: Path) -> None:
    assert statusline(CACHED).code == 0
    before = cache_file(store_home).read_text(encoding="utf-8")
    store_home.chmod(0o500)
    try:
        payload = {**CACHED, "rate_limits": {}, "session_id": "other"}
        run = statusline(payload)
    finally:
        store_home.chmod(0o700)
    assert (run.code, run.out, run.err) == (0, "", "")
    assert cache_file(store_home).read_text(encoding="utf-8") == before


def test_read_cache_states_an_iso_expiry_and_none_for_an_unknown_session(
    store_home: Path,
) -> None:
    assert cmd_statusline.read_cache("abc123") is None
    assert statusline(CACHED).code == 0
    cache = cmd_statusline.read_cache("abc123")
    assert cache is not None
    assert cache["expires_at"] == "2033-05-18T03:16:40.000Z"
    assert cache["warm"] is True and cache["recache_tokens_if_cold"] == 45000
    assert isinstance(cache["read_at"], str) and cache["read_at"].endswith("Z")
    assert cmd_statusline.read_cache("someone-else") is None
    cache_file(store_home).write_text("{oops", encoding="utf-8")
    assert cmd_statusline.read_cache("abc123") is None


# ------------------------------------------- KYO-717: the weekly figure first read for a session


def test_the_first_weekly_figure_is_kept_through_every_later_write(store_home: Path) -> None:
    assert statusline(CACHED).code == 0
    first = saved_sessions(store_home)["abc123"]["weekly_at_start"]
    assert first == {"used_percentage": 41.2, "resets_at": RESETS + 3600}
    later = json.loads(json.dumps(CACHED))
    later["rate_limits"]["seven_day"] = {"used_percentage": 47.9, "resets_at": RESETS + 7200}
    assert statusline(later).code == 0
    entry = saved_sessions(store_home)["abc123"]
    assert entry["weekly_at_start"] == first
    # A write with no weekly window, and one with no cache, still carry it.
    assert statusline({"session_id": "abc123", "prompt_cache": CACHED["prompt_cache"]}).code == 0
    assert saved_sessions(store_home)["abc123"]["weekly_at_start"] == first
    assert statusline({"session_id": "abc123", "rate_limits": later["rate_limits"]}).code == 0
    entry = saved_sessions(store_home)["abc123"]
    assert entry["weekly_at_start"] == first and entry["warm"] is True


def test_a_weekly_figure_without_a_cache_is_kept_for_its_session(store_home: Path) -> None:
    payload = {"session_id": "s2", "rate_limits": DOCUMENTED["rate_limits"]}
    assert statusline(payload).code == 0
    assert saved_sessions(store_home)["s2"]["weekly_at_start"]["used_percentage"] == 41.2


# ------------------------------------------- KYO-1010: unrecognised rate_limits keys

WITH_NEW = {
    **DOCUMENTED,
    "rate_limits": {
        **DOCUMENTED["rate_limits"],
        "opus_weekly": {"used_percentage": 77.7, "resets_at": RESETS, "secret": "SENTINEL-VALUE"},
        "scalar_thing": 91234,
        "listed": [{"model": "SENTINEL-LIST", "pct": 3}, {"other": 1}],
    },
}


def saved(store_home: Path) -> dict:
    return json.loads(limits_file(store_home).read_text(encoding="utf-8"))


def test_unrecognised_names_are_saved_with_inner_names_and_no_value(store_home: Path) -> None:
    run = statusline(WITH_NEW)
    assert run.code == 0 and run.out == "5-hour 24% · weekly 41%\n"
    text = limits_file(store_home).read_text(encoding="utf-8")
    document = json.loads(text)
    names = document["unrecognised"]
    assert set(names) == {"opus_weekly", "scalar_thing", "listed"}
    assert names["opus_weekly"]["keys"] == ["used_percentage", "resets_at", "secret"]
    assert names["listed"]["keys"] == ["model", "pct", "other"]
    assert names["scalar_thing"]["keys"] == []
    assert names["opus_weekly"]["last_seen"].endswith("Z")
    for value in ("SENTINEL-VALUE", "SENTINEL-LIST", "77.7", "91234"):
        assert value not in text
    assert cmd_statusline.read_limits()["five_hour"]["used_percentage"] == 23.5


def test_names_survive_a_later_reply_without_them_and_input_without_limits(
    store_home: Path,
) -> None:
    statusline(WITH_NEW)
    statusline(DOCUMENTED)
    assert set(saved(store_home)["unrecognised"]) == {"opus_weekly", "scalar_thing", "listed"}
    statusline({"session_id": "x"})
    assert set(saved(store_home)["unrecognised"]) == {"opus_weekly", "scalar_thing", "listed"}


def test_names_alone_keep_the_saved_windows(store_home: Path) -> None:
    statusline(DOCUMENTED)
    before = saved(store_home)
    run = statusline({"rate_limits": {"brand_new": {"x": 1}}})
    assert run.code == 0 and run.out == ""
    after = saved(store_home)
    assert after["five_hour"] == before["five_hour"] and after["read_at"] == before["read_at"]
    assert "brand_new" in after["unrecognised"]


def test_the_names_kept_are_capped(store_home: Path) -> None:
    many = {f"k{i}": {f"i{j}": 1 for j in range(50)} for i in range(200)}
    statusline({"rate_limits": many})
    names = saved(store_home)["unrecognised"]
    assert len(names) == cmd_statusline.UNRECOGNISED_KEPT
    assert all(len(e["keys"]) <= cmd_statusline.INNER_KEYS_KEPT for e in names.values())


def test_plain_form_exits_zero_on_odd_rate_limits(store_home: Path) -> None:
    for payload in ({"rate_limits": []}, {"rate_limits": {"a": None, "b": [1, "x"]}}):
        run = statusline(payload)
        assert run.code == 0 and run.out == ""


# ------------------------------------------- the per-model windows file (KYO-1012)


def _models(store_home: Path, windows: list, read_at: datetime) -> None:
    store_home.mkdir(parents=True, exist_ok=True)
    (store_home / "usage-models.json").write_text(
        json.dumps({"read_at": read_at.isoformat(), "windows": windows}), encoding="utf-8"
    )


def _window(**fields) -> dict:
    return {
        "kind": "weekly_scoped",
        "model": "Fable",
        "used_percentage": 30,
        "resets_at": 4_000_000_000,
        **fields,
    }


def test_read_model_windows_returns_the_well_formed_windows(store_home: Path) -> None:
    now = datetime.now(UTC)
    _models(
        store_home,
        [
            _window(),
            _window(model="Opus", resets_at=None),
            _window(used_percentage="x"),
            _window(model=""),
            _window(used_percentage=101),
            _window(kind="other"),
        ],
        now,
    )
    shown = cmd_statusline.read_model_windows(now=now)
    assert [w["model"] for w in shown] == ["Fable", "Opus"]
    assert shown[1]["resets_at"] is None


def test_read_model_windows_is_none_without_a_usable_file(store_home: Path) -> None:
    assert cmd_statusline.read_model_windows() is None
    store_home.mkdir(parents=True, exist_ok=True)
    (store_home / "usage-models.json").write_text('{"read_at": ', encoding="utf-8")
    assert cmd_statusline.read_model_windows() is None
    _models(store_home, [], datetime.now(UTC))
    assert cmd_statusline.read_model_windows() is None


def test_a_window_whose_reset_has_passed_is_left_out(store_home: Path) -> None:
    now = datetime.now(UTC)
    _models(store_home, [_window(resets_at=1_000_000_000), _window(model="Opus")], now)
    assert [w["model"] for w in cmd_statusline.read_model_windows(now=now)] == ["Opus"]


def test_a_file_read_more_than_a_day_ago_gives_no_window(store_home: Path) -> None:
    now = datetime.now(UTC)
    _models(store_home, [_window()], now - timedelta(hours=25))
    assert cmd_statusline.read_model_windows(now=now) is None
    _models(store_home, [_window()], now - timedelta(hours=23))
    assert cmd_statusline.read_model_windows(now=now) is not None


def test_a_session_keeps_the_first_figure_of_each_model_window(store_home: Path) -> None:
    now = datetime.now(UTC)
    _models(store_home, [_window(used_percentage=62), _window(model="Opus")], now)
    assert statusline({"session_id": "m1"}).code == 0
    later = [_window(used_percentage=70), _window(model="Opus", used_percentage=5)]
    _models(store_home, later, now)
    assert statusline({"session_id": "m1"}).code == 0
    saved = saved_sessions(store_home)["m1"]["model_windows_at_start"]
    assert saved["Fable"] == {"used_percentage": 62.0, "resets_at": 4_000_000_000}
    read = cmd_statusline.read_model_windows_at_start("m1")
    assert read["Fable"]["resets_at"] == "2096-10-02T07:06:40.000Z"
    assert cmd_statusline.read_model_windows_at_start("other") is None


def test_no_model_window_figure_is_saved_without_the_file(store_home: Path) -> None:
    assert statusline({"session_id": "m2"}).code == 0
    assert not cache_file(store_home).exists()
