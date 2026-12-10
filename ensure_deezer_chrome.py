"""Start or reuse an isolated, loopback-only Chrome CDP session for Deezer."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "http://127.0.0.1:9222/json/version"
PROFILE = Path.home() / ".local/share/deezer-playlist-backup/chrome-cdp"
START_URL = "https://www.deezer.com/br/playlist/15470517361"


def cdp_available():
    try:
        with urllib.request.urlopen(ENDPOINT, timeout=1) as response:
            data = json.load(response)
        return bool(data.get("Browser") and data.get("webSocketDebuggerUrl"))
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return False


def main():
    if cdp_available():
        print("Chrome CDP is already available on 127.0.0.1:9222.", flush=True)
        return 0

    # Do not expose a remote debugging endpoint on public interfaces.
    chrome = os.getenv("DEEZER_CHROME_BIN") or next(
        (exe for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
         if (exe := shutil.which(name))), None
    )
    if not chrome:
        print("Chrome not found. Set DEEZER_CHROME_BIN to its executable.", file=sys.stderr)
        return 1

    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [
        chrome, "--remote-debugging-address=127.0.0.1",
        "--remote-debugging-port=9222",
        f"--user-data-dir={PROFILE}", "--no-first-run",
        START_URL,
    ]
    print("Starting isolated Chrome CDP profile...", flush=True)
    process = subprocess.Popen(
        args, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(60):
        if cdp_available():
            print("Chrome CDP ready on 127.0.0.1:9222.", flush=True)
            return 0
        if process.poll() is not None:
            break
        time.sleep(0.25)

    print(
        "Chrome CDP did not start. Check that port 9222 is free and that "
        "the separate chrome-cdp profile is not already open without debugging. "
        "Close that profile's Chrome window and retry.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
