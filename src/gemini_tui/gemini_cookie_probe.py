"""Short-lived browser cookie probe for gemini.google.com, run as ``python -m gemini_tui.gemini_cookie_probe``.

Runs in its own process because Chromium-family extraction decrypts the login-keychain
"Safe Storage" key, which can raise an unanswerable GUI prompt in a headless SSH session
and block forever; the parent kills this process on timeout. Browsers that never touch the
keychain (Firefox, Safari, LibreWolf) are tried first. The first jar holding
``__Secure-1PSID`` wins and is written to stdout as ``<1PSID>\\t<1PSIDTS>`` (pipe only,
never logged); nothing is printed when no browser yields a session.
"""

from __future__ import annotations

import sys

BROWSER_ORDER = ("firefox", "safari", "librewolf", "brave", "chrome", "chromium", "edge", "vivaldi", "opera",
                 "opera_gx", "arc")


def main() -> int:
    """Print the first browser session found and exit 0; exit 0 silently when none is readable."""
    try:
        import browser_cookie3 as bc3
    except ImportError:
        return 0
    for name in BROWSER_ORDER:
        loader = getattr(bc3, name, None)
        if not callable(loader):
            continue
        try:
            jar = loader(domain_name="google.com")
        except Exception:
            continue  # this browser is absent, locked or unreadable; try the next one
        psid = psidts = ""
        for cookie in jar:
            if cookie.name == "__Secure-1PSID" and cookie.value:
                psid = cookie.value
            elif cookie.name == "__Secure-1PSIDTS" and cookie.value:
                psidts = cookie.value
        if psid:
            sys.stdout.write(psid + "\t" + psidts)
            sys.stdout.flush()
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
