"""Build an authenticated ``gemini_webapi.GeminiClient`` from browser cookies with layered fallbacks.

Source order (each bounded, none can hang the TUI):
  1. ``GEMINI_1PSID`` / ``GEMINI_1PSIDTS`` environment variables (explicit user override).
  2. Live browser extraction in a short-lived subprocess with a hard timeout
     (``python -m gemini_tui.gemini_cookie_probe``); non-Chromium browsers first because
     their sessions stay valid for external clients, Chromium last because its keychain
     prompt can block headless sessions. A successful browser login rewrites the cookie file.
  3. The cookie file (``$GEMINI_COOKIE_FILE``, default ``~/.config/gemini-tui/cookies.txt``,
     0600, ``KEY=VALUE`` or Netscape format): the escape hatch when no browser is readable.

A login succeeds only when ``init()`` returns AND ``account_status`` is AVAILABLE: an expired
cookie completes the handshake but marks the account UNAUTHENTICATED, after which every RPC
is refused. The same cookie pair is never tried twice. Cookie values are never logged.

The library caches rotated ``__Secure-1PSIDTS`` values under ``$GEMINI_COOKIE_PATH``; it is
pinned to the TUI state directory because the default temp directory is purged by macOS.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mpcore.fs import write_file_locked
from mpcore.process import run_argv

from .gemini_strings import text

COOKIE_FILE_ENV = "GEMINI_COOKIE_FILE"
STATE_DIR_ENV = "GEMINI_STATE_DIR"
LIBRARY_CACHE_ENV = "GEMINI_COOKIE_PATH"
DEBUG_ENV = "GEMINI_DEBUG"
PSID = "__Secure-1PSID"
PSIDTS = "__Secure-1PSIDTS"
INIT_KWARGS: dict[str, Any] = {"timeout": 60, "auto_close": False, "auto_refresh": True}

_WARNINGS: list[str] = []


class GeminiAuthFailure(RuntimeError):
    """Every cookie source failed; the message is user guidance plus redacted per-source diagnostics."""


def cookie_file() -> Path:
    """Return the cookie store path: ``$GEMINI_COOKIE_FILE`` or ``~/.config/gemini-tui/cookies.txt``."""
    return Path(os.environ.get(COOKIE_FILE_ENV) or "~/.config/gemini-tui/cookies.txt").expanduser()


def state_dir() -> Path:
    """Return the mutable state directory: ``$GEMINI_STATE_DIR`` or ``~/Library/Application Support/gemini-tui``."""
    override = os.environ.get(STATE_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "gemini-tui"


def debug_log(message: str) -> None:
    """Append a diagnostic line to ``<state>/debug.log`` when ``GEMINI_DEBUG=1``; never touches the terminal."""
    if os.environ.get(DEBUG_ENV) != "1":
        return
    path = state_dir() / "debug.log"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"[dbg] {message}\n")
    except OSError as exc:
        sys.stderr.write(f"gemini debug log unavailable: {exc}\n")


def configure_library() -> Path:
    """Silence library logging on the terminal and pin the library cookie cache to the state directory."""
    cache = Path(os.environ.setdefault(LIBRARY_CACHE_ENV, str(state_dir() / "cache"))).expanduser()
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        from loguru import logger
    except ImportError:
        return cache
    if os.environ.get(DEBUG_ENV) == "1":
        log = state_dir() / "debug.log"
        log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        logger.remove()
        logger.enable("gemini_webapi")
        logger.add(str(log), level="DEBUG", filter=lambda record: record["name"].startswith("gemini_webapi"))
    else:
        logger.disable("gemini_webapi")
    return cache


def read_cookie_file(path: Path | None = None) -> tuple[str | None, str | None]:
    """Read ``(1PSID, 1PSIDTS)`` from ``KEY=VALUE`` lines or Netscape cookies.txt rows; missing -> ``(None, None)``."""
    target = path or cookie_file()
    if not target.is_file():
        return None, None
    found: dict[str, str] = {}
    for raw in target.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            cols = line.split("\t")
            name, value = (cols[5], cols[6]) if len(cols) >= 7 else ("", "")
        elif "=" in line:
            name, _, value = line.partition("=")
        else:
            continue
        key = name.strip().lstrip("_").lower().removeprefix("secure-")
        value = value.strip().strip('"')
        if value and key in ("1psid", "1psidts"):
            found[key] = value
    return found.get("1psid"), found.get("1psidts")


def cookies_from_env() -> tuple[str | None, str | None]:
    """Return the explicit ``GEMINI_1PSID`` / ``GEMINI_1PSIDTS`` override, if any."""
    return os.environ.get("GEMINI_1PSID") or None, os.environ.get("GEMINI_1PSIDTS") or None


def _probe_browser() -> tuple[str | None, str | None]:
    timeout = float(os.environ.get("GEMINI_COOKIE_PROBE_TIMEOUT", "8"))
    result = run_argv([sys.executable, "-m", "gemini_tui.gemini_cookie_probe"], timeout=timeout, max_output_bytes=65536)
    if result.timed_out or result.returncode != 0:
        debug_log(f"cookie probe ended without cookies (timed_out={result.timed_out}, rc={result.returncode})")
        return None, None
    parts = result.stdout.decode("utf-8", "ignore").strip().split("\t")
    psid = parts[0].strip() or None
    psidts = (parts[1].strip() if len(parts) > 1 else "") or None
    return psid, psidts


async def cookies_from_browser() -> tuple[str | None, str | None]:
    """Extract browser cookies in a killable subprocess with a hard timeout; failure -> ``(None, None)``."""
    return await asyncio.to_thread(_probe_browser)


def pop_warnings() -> list[str]:
    """Return and clear the redacted notices recorded by the last successful login."""
    out = list(_WARNINGS)
    _WARNINGS.clear()
    return out


def _proxy() -> dict[str, str]:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    return {"proxy": proxy} if proxy else {}


def dump_cookies(client: Any, path: Path | None = None) -> None:
    """Persist the client's current (rotated) cookies to the 0600 cookie file; failures become warnings."""
    target = path or cookie_file()
    try:
        jar = dict(client.cookies) if client.cookies else {}
    except (TypeError, ValueError, AttributeError) as exc:
        _WARNINGS.append(text("auth.cookies_unreadable", kind=type(exc).__name__, path=target))
        return
    psid, psidts = jar.get(PSID), jar.get(PSIDTS)
    if not psid:
        return
    content = f"{PSID}={psid}\n" + (f"{PSIDTS}={psidts}\n" if psidts else "")
    try:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_file_locked(target, content.encode("utf-8"), mode="atomic", file_mode=0o600)
    except OSError as exc:
        _WARNINGS.append(text("auth.cookie_write_failed", path=target, kind=type(exc).__name__,
                              error=exc.strerror or exc))


async def _close_quietly(client: Any) -> None:
    try:
        await client.close()
    except Exception as exc:
        debug_log(f"discarding client close failed: {type(exc).__name__}")


async def make_client(
    *, client_class: Callable[..., Any] | None = None,
    browser: Callable[[], Any] | None = None,
) -> Any:
    """Return an initialized GeminiClient whose account is AVAILABLE, or raise ``GeminiAuthFailure``."""
    from gemini_webapi.constants import AccountStatus
    from gemini_webapi.exceptions import AuthError

    if client_class is None:
        from gemini_webapi import GeminiClient as client_class
    configure_library()
    errors: list[str] = []
    tried: list[tuple[str, str | None, str | None]] = []
    try:
        file_cookies = read_cookie_file()
    except OSError as exc:
        errors.append(text("auth.exception", label=text("auth.source_file"), kind=type(exc).__name__, error=exc))
        file_cookies = (None, None)

    async def attempt(label: str, psid: str | None, psidts: str | None) -> Any:
        if not psid:
            return None
        for previous, prev_psid, prev_psidts in tried:
            if (prev_psid, prev_psidts) == (psid, psidts):
                errors.append(text("auth.duplicate", label=label, previous=previous))
                return None
        tried.append((label, psid, psidts))
        client = client_class(psid, psidts, **_proxy())
        try:
            await client.init(verbose=False, **INIT_KWARGS)
        except AuthError as exc:
            errors.append(text("auth.rejected", label=label, error=exc))
            return None
        except Exception as exc:
            errors.append(text("auth.exception", label=label, kind=type(exc).__name__, error=exc))
            return None
        status = getattr(client, "account_status", None)
        if status != AccountStatus.AVAILABLE:
            errors.append(text("auth.unauthenticated", label=label, name=getattr(status, "name", status),
                               description=getattr(status, "description", "")))
            await _close_quietly(client)
            return None
        return client

    client = await attempt(text("auth.source_env"), *cookies_from_env())
    if client:
        return client
    b_psid, b_psidts = await (browser or cookies_from_browser)()
    if not b_psid:
        errors.append(text("auth.browser_empty"))
    else:
        client = await attempt(text("auth.source_browser"), b_psid, b_psidts)
        if client:
            dump_cookies(client)
            return client
    client = await attempt(text("auth.source_file"), *file_cookies)
    if client:
        return client
    raise GeminiAuthFailure(text("auth.guidance", cookie_file=cookie_file()) + text("auth.diagnostics") + "\n  ".join(errors))
