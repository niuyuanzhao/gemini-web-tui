"""Gemini cookie authentication order, persistence and the browser probe, fully offline.

GeminiClient is replaced by a stub that accepts only the cookie pairs a scenario marks valid;
browser extraction is a stub or a fake ``browser_cookie3`` module. No browser, keychain,
network or real ``~/.config/gemini-tui`` is touched.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import types
from pathlib import Path

import pytest
from gemini_webapi.constants import AccountStatus

from mpcore.process import run_argv
from gemini_tui import gemini_auth, gemini_cookie_probe

STALE, FRESH, OTHER = ("P", "old-ts"), ("P", "new-ts"), ("Q", "q-ts")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in ("GEMINI_1PSID", "GEMINI_1PSIDTS", "GEMINI_DEBUG", "HTTPS_PROXY", "HTTP_PROXY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GEMINI_COOKIE_FILE", str(tmp_path / "cfg" / "cookies.txt"))
    monkeypatch.setenv("GEMINI_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("GEMINI_COOKIE_PATH", str(tmp_path / "state" / "cache"))
    gemini_auth.pop_warnings()
    return tmp_path


class Scenario:
    def __init__(self, valid=(), browser=(None, None)):
        self.valid, self.browser, self.attempts, self.closed = set(valid), browser, [], []
        scenario = self

        class FakeClient:
            def __init__(self, psid, psidts=None, **kwargs):
                self.psid, self.psidts, self.kwargs = psid, psidts, kwargs
                self.account_status = AccountStatus.UNAUTHENTICATED
                self.cookies = {"__Secure-1PSID": psid, **({"__Secure-1PSIDTS": psidts + "-rotated"} if psidts else {})}

            async def init(self, **kwargs):
                scenario.attempts.append((self.psid, self.psidts))
                if (self.psid, self.psidts) in scenario.valid:
                    self.account_status = AccountStatus.AVAILABLE

            async def close(self):
                scenario.closed.append((self.psid, self.psidts))

        self.client_class = FakeClient

    async def browser_probe(self):
        return self.browser

    def run(self):
        try:
            return asyncio.run(gemini_auth.make_client(client_class=self.client_class, browser=self.browser_probe)), None
        except gemini_auth.GeminiAuthFailure as exc:
            return None, str(exc)


def _write_cookies(pair):
    path = gemini_auth.cookie_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"__Secure-1PSID={pair[0]}\n__Secure-1PSIDTS={pair[1]}\n")


def test_browser_is_tried_before_a_stale_file_and_rewrites_it():
    _write_cookies(STALE)
    sc = Scenario(valid={FRESH}, browser=FRESH)
    client, err = sc.run()
    assert sc.attempts == [FRESH] and client is not None, err
    assert gemini_auth.read_cookie_file() == ("P", "new-ts-rotated")
    assert (os.stat(gemini_auth.cookie_file()).st_mode & 0o777) == 0o600


def test_file_is_the_fallback_without_a_browser():
    _write_cookies(OTHER)
    sc = Scenario(valid={OTHER})
    client, err = sc.run()
    assert client is not None and sc.attempts == [OTHER], err


def test_unauthenticated_browser_session_falls_through_and_is_closed():
    _write_cookies(OTHER)
    sc = Scenario(valid={OTHER}, browser=STALE)
    client, _ = sc.run()
    assert client is not None and sc.attempts == [STALE, OTHER] and sc.closed == [STALE]


def test_same_cookie_is_never_tried_twice_and_each_source_is_reported():
    _write_cookies(STALE)
    sc = Scenario(browser=STALE)
    client, err = sc.run()
    assert client is None and sc.attempts == [STALE]
    assert "浏览器自动提取" in err and "本地文件 cookie" in err and "UNAUTHENTICATED" in err
    assert str(gemini_auth.cookie_file()) in err
    assert "old-ts" not in err


def test_env_cookie_is_first_and_a_dead_one_falls_through(monkeypatch):
    _write_cookies(STALE)
    monkeypatch.setenv("GEMINI_1PSID", OTHER[0])
    monkeypatch.setenv("GEMINI_1PSIDTS", OTHER[1])
    sc = Scenario(valid={OTHER, FRESH}, browser=FRESH)
    assert sc.run()[0] is not None and sc.attempts == [OTHER]
    sc = Scenario(valid={FRESH}, browser=FRESH)
    assert sc.run()[0] is not None and sc.attempts == [OTHER, FRESH]


def test_cookie_write_failure_is_reported_not_swallowed(monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    monkeypatch.setenv("GEMINI_COOKIE_FILE", str(blocker / "cookies.txt"))
    sc = Scenario(valid={FRESH}, browser=FRESH)
    assert sc.run()[0] is not None
    warnings = gemini_auth.pop_warnings()
    assert len(warnings) == 1 and "cookie" in warnings[0] and "new-ts" not in warnings[0]
    assert gemini_auth.pop_warnings() == []


@pytest.mark.parametrize(("content", "expected"), [
    ("__Secure-1PSID=a\n__Secure-1PSIDTS=b\n", ("a", "b")),
    ("1psid = \"a\"\n# comment\n1PSIDTS=b\n", ("a", "b")),
    (".google.com\tTRUE\t/\tTRUE\t0\t__Secure-1PSID\ta\n.google.com\tTRUE\t/\tTRUE\t0\t__Secure-1PSIDTS\tb\n", ("a", "b")),
    ("__Secure-1PSID=only\n", ("only", None)),
    ("garbage\n", (None, None)),
])
def test_cookie_file_formats(content, expected):
    path = gemini_auth.cookie_file()
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert gemini_auth.read_cookie_file() == expected


def test_library_cache_is_pinned_to_state_dir_unless_overridden(monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_COOKIE_PATH")
    cache = gemini_auth.configure_library()
    assert cache == tmp_path / "state" / "cache" and os.environ["GEMINI_COOKIE_PATH"] == str(cache)
    assert (cache.stat().st_mode & 0o777) == 0o700
    monkeypatch.setenv("GEMINI_COOKIE_PATH", str(tmp_path / "explicit"))
    assert gemini_auth.configure_library() == tmp_path / "explicit"


def test_browser_probe_parses_pipe_output_and_survives_a_hung_child(monkeypatch):
    def fake_run(argv, **kwargs):
        assert argv[1:] == ["-m", "gemini_tui.gemini_cookie_probe"]
        return run_argv([sys.executable, "-c", "import sys; sys.stdout.write('PSIDVALUE\\tTSVALUE')"], **kwargs)

    monkeypatch.setattr(gemini_auth, "run_argv", fake_run)
    assert asyncio.run(gemini_auth.cookies_from_browser()) == ("PSIDVALUE", "TSVALUE")

    def hung_run(argv, **kwargs):
        return run_argv([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)

    monkeypatch.setattr(gemini_auth, "run_argv", hung_run)
    monkeypatch.setenv("GEMINI_COOKIE_PROBE_TIMEOUT", "0.5")
    started = time.monotonic()
    assert asyncio.run(gemini_auth.cookies_from_browser()) == (None, None)
    assert time.monotonic() - started < 10


def _cookie(name, value):
    return types.SimpleNamespace(name=name, value=value)


def test_probe_prefers_keychain_free_browsers_and_prints_first_session(monkeypatch, capsys):
    calls = []

    def browser(name, jar=None, error=None):
        def load(domain_name):
            calls.append((name, domain_name))
            if error:
                raise error
            return jar or []
        return load

    fake = types.ModuleType("browser_cookie3")
    fake.firefox = browser("firefox", error=RuntimeError("no profile"))
    fake.safari = browser("safari", jar=[_cookie("__Secure-1PSID", "S1"), _cookie("__Secure-1PSIDTS", "S2")])
    fake.chrome = browser("chrome", jar=[_cookie("__Secure-1PSID", "C1")])
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake)
    assert gemini_cookie_probe.main() == 0
    assert capsys.readouterr().out == "S1\tS2"
    assert calls == [("firefox", "google.com"), ("safari", "google.com")]

    empty = types.ModuleType("browser_cookie3")
    empty.firefox = browser("firefox", jar=[_cookie("SID", "x")])
    monkeypatch.setitem(sys.modules, "browser_cookie3", empty)
    assert gemini_cookie_probe.main() == 0 and capsys.readouterr().out == ""
    assert gemini_cookie_probe.BROWSER_ORDER[:3] == ("firefox", "safari", "librewolf")


def test_debug_log_goes_to_state_file_only(monkeypatch, tmp_path, capsys):
    gemini_auth.debug_log("hidden")
    assert not (tmp_path / "state" / "debug.log").exists()
    monkeypatch.setenv("GEMINI_DEBUG", "1")
    gemini_auth.debug_log("visible")
    assert (tmp_path / "state" / "debug.log").read_text() == "[dbg] visible\n"
    assert capsys.readouterr() == ("", "")


def test_cookie_store_default_path_is_the_legacy_location(monkeypatch):
    monkeypatch.delenv("GEMINI_COOKIE_FILE")
    assert gemini_auth.cookie_file() == Path("~/.config/gemini-tui/cookies.txt").expanduser()
    monkeypatch.delenv("GEMINI_STATE_DIR")
    assert gemini_auth.state_dir() == Path.home() / "Library" / "Application Support" / "gemini-tui"
