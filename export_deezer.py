"""Export only explicitly selected Deezer playlists through Playwright.

No Deezer API credentials are used. The browser profile stays outside the repo.
This is DOM automation: a changed UI must fail validation, never silently
publish a truncated snapshot.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

LIBRARY_URL = "https://www.deezer.com/pt/library/playlists"
PROFILE_DIR = Path.home() / ".local/share/deezer-playlist-backup/browser"
ROOT = Path(os.getenv("DEEZER_SNAPSHOT_DIR", str(Path.home() / "backups/youtube-music-extractor/deezer")))
FIELDS = ["playlist_id", "playlist_title", "position", "music_title", "artist", "album", "track_url"]
CARD = '[data-testid="thumbnail-playlist-li"]'
ROW = '[role="row"][aria-rowindex]'

SELECTED_PLAYLIST_IDS = (
    "11994288381",
    "12336025671",
    "14051941961",
    "13059601643",
    "15470517361",
    "11994289941",
    "12183844171",
    "12185463571",
    "15550023483",
    "13580706381",
    "15101089843",
    "12100872491",
    "12189664351",
    "12221154911",
    "14168343601",
)



def parse_count(text):
    match = re.search(r"(\d[\d\s.,\u00a0]*)\s+(?:temas?|faixas?|m[uú]sicas?|tracks?|titres?|songs?)\b", text, re.I)
    return int(re.sub(r"\D", "", match.group(1))) if match else None


def validate_positions(indexed, expected, playlist_id):
    if expected is None or expected < 0:
        raise ValueError(f"Missing expected count for playlist {playlist_id}")
    if len(indexed) != expected:
        raise ValueError(f"Incomplete playlist {playlist_id}: expected {expected}, got {len(indexed)}")
    if not expected:
        return []
    indices = sorted(indexed)
    # Deezer rows are 1-based: reject missing first and last tracks too.
    if indices != list(range(1, expected + 1)):
        raise ValueError(f"Invalid ARIA row positions for playlist {playlist_id}: "
                         f"expected 1..{expected}, got {indices[0]}..{indices[-1]}")
    return [indexed[i] for i in indices]


def scroller_info(page, selector):
    return page.eval_on_selector(selector, """el => {
      let node = el.parentElement;
      while (node) {
        const css = getComputedStyle(node);
        if (/(auto|scroll)/.test(css.overflowY) && node.scrollHeight > node.clientHeight + 20) {
          return {found: true};
        }
        node = node.parentElement;
      }
      return {found: false};
    }""")


def collect_scrolling(page, selector, extractor, *, expected=None, max_rounds=3000):
    """Scan virtualized rows slowly; retry missing rows using full reverse passes.

    A viewport's DOM may be temporarily empty while Deezer re-renders it.
    Never overwrite a complete row with a loading placeholder.
    """
    script = """({selector, action, step}) => {
      const first = document.querySelector(selector);
      if (!first) return {missing: true};
      let scroller = first.parentElement;
      while (scroller) {
        const style = getComputedStyle(scroller);
        if (/(auto|scroll)/.test(style.overflowY) &&
            scroller.scrollHeight > scroller.clientHeight + 20) break;
        scroller = scroller.parentElement;
      }
      scroller = scroller || document.scrollingElement;
      const maximum = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      if (action === 'top') scroller.scrollTop = 0;
      if (action === 'bottom') scroller.scrollTop = maximum;
      if (action === 'forward') scroller.scrollTop = Math.min(maximum, scroller.scrollTop + step);
      if (action === 'backward') scroller.scrollTop = Math.max(0, scroller.scrollTop - step);
      return {missing: false, position: scroller.scrollTop,
              maximum, height: scroller.clientHeight};
    }"""

    def move(action, step=0):
        status = page.evaluate(script, {"selector": selector, "action": action, "step": step})
        if status["missing"]:
            raise ValueError("Scrollable content disappeared")
        return status

    collected = {}

    def collect():
        for item in page.eval_on_selector_all(selector, extractor):
            key = item.get("key")
            if key is None:
                continue
            if selector == ROW and (not item.get("music_title") or not item.get("artist")):
                continue
            collected[key] = item

    # Multiple passes address transient gaps in a virtualized Deezer list.
    # The reverse pass catches cells that were not yet populated while scrolling down.
    for attempt in range(3):
        direction = "forward" if attempt % 2 == 0 else "backward"
        status = move("top" if direction == "forward" else "bottom")
        time.sleep(0.8)  # Let Deezer finish rendering after jumping to an edge.
        collect()
        step = max(65, min(160 if attempt else 220, status["height"] / (5 if attempt else 4)))
        stable_edge = 0
        for _ in range(max_rounds):
            before = status["position"]
            status = move(direction, step)
            time.sleep(0.40 if attempt else 0.35)  # Allow virtualized rows to settle.
            collect()
            if expected is not None and len(collected) >= expected:
                return collected
            at_edge = (status["position"] >= status["maximum"] - 2
                       if direction == "forward" else status["position"] <= 2)
            if at_edge and abs(status["position"] - before) < 2:
                stable_edge += 1
            else:
                stable_edge = 0
            if stable_edge >= 9:
                break
        else:
            raise ValueError("Scrolling exceeded safety limit")
        if expected is not None and len(collected) >= expected:
            break
        print(f"Deezer scan pass {attempt + 1}/3: {len(collected)} rows collected")
    time.sleep(0.4)
    collect()
    return collected


CARD_EXTRACTOR = """nodes => nodes.map(node => {
  const link = node.querySelector('a[data-testid="thumbnail-title"][href*="/playlist/"]');
  const match = link?.getAttribute('href')?.match(/\\/playlist\\/(\\d+)/);
  if (!match) return {};
  const count = node.querySelector('p.chakra-text.css-p6fmz7')?.textContent || [...node.querySelectorAll('p')].map(x => x.textContent).find(x => /\\b(temas?|faixas?|tracks?|titres?)\\b/i.test(x)) || '';
  return {key: match[1], id: match[1], title: (link.textContent || '').trim(),
    url: new URL(link.getAttribute('href'), location.origin).href, count_text: count};
})"""

ROW_EXTRACTOR = """nodes => nodes.map(row => {
  const key = Number(row.getAttribute('aria-rowindex'));
  const titleNode = row.querySelector('[data-testid="title"]');
  const artistNode = row.querySelector('[data-testid="artist"]');
  const albumNode = row.querySelector('[data-testid="album"]');
  const link = titleNode?.closest('a[href]') || titleNode?.querySelector('a[href]');
  return {key: Number.isInteger(key) && key >= 0 ? key : null,
    music_title: titleNode?.textContent?.trim() || '',
    artist: artistNode?.textContent?.trim() || '',
    album: albumNode?.textContent?.trim() || '',
    track_url: link ? new URL(link.getAttribute('href'), location.origin).href : ''};
})"""


def selected_playlists():
    """Use the explicit playlist allowlist without visiting the library grid."""
    return [{"id": playlist_id,
             "url": f"https://www.deezer.com/pt/playlist/{playlist_id}"}
            for playlist_id in SELECTED_PLAYLIST_IDS]


def read_playlist_metadata(page, playlist_id):
    """Read title and authoritative count from the playlist masthead."""
    masthead = page.locator('[data-testid="masthead"]')
    masthead.wait_for(state="visible", timeout=30000)
    title = masthead.locator("h2").first.inner_text().strip()
    labels = masthead.locator("li p").all_inner_texts()
    counts = [count for count in (parse_count(label) for label in labels)
              if count is not None]
    if not title or len(counts) != 1:
        raise ValueError(
            f"Invalid Deezer playlist metadata {playlist_id}: "
            f"title={bool(title)}, matched_counts={len(counts)}"
        )
    return title, counts[0]


def validate_observed_rows(indexed, playlist_id):
    """Only prove internal continuity, not full playlist completeness."""
    if not indexed:
        raise ValueError(f"No song rows captured for playlist {playlist_id}")
    indices = sorted(indexed)
    missing = sorted(set(range(indices[0], indices[-1] + 1)) - set(indices))
    if missing:
        raise ValueError(f"Missing Deezer row positions in {playlist_id}: {missing[:30]}")
    return [indexed[i] for i in indices]


def extract_playlist(page, playlist):
    page.goto(playlist["url"], wait_until="domcontentloaded", timeout=60000)
    title, expected = read_playlist_metadata(page, playlist["id"])
    playlist["title"] = title
    playlist["expected_count"] = expected
    playlist["count_verified"] = True
    indexed = collect_scrolling(page, ROW, ROW_EXTRACTOR, expected=expected)
    indexed = {i: value for i, value in indexed.items()
               if value["music_title"] and value["artist"]}
    ordered = validate_positions(indexed, expected, playlist["id"])
    playlist["observed_count"] = len(ordered)
    print(f"Validated {title}: {len(ordered)}/{expected} tracks")
    return [{"playlist_id": playlist["id"], "playlist_title": playlist["title"],
             "position": position, "music_title": item["music_title"],
             "artist": item["artist"], "album": item["album"],
             "track_url": item["track_url"]}
            for position, item in enumerate(ordered)]


def previous_rows(root):
    prior = sorted(root.glob("*/songs.json"), reverse=True)
    if not prior:
        return None, []
    return prior[0], json.loads(prior[0].read_text(encoding="utf-8"))


def save_snapshot(rows, playlists, root):
    previous_path, old = previous_rows(root)
    def keys(data):
        return Counter((r["playlist_id"], r["music_title"], r["artist"], r["album"]) for r in data)
    added, removed = keys(rows) - keys(old), keys(old) - keys(rows)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    root.mkdir(parents=True, exist_ok=True)
    target = root / timestamp
    target.mkdir()
    try:
        (target / "songs.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        with (target / "songs.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        manifest = {"source": "deezer", "status": ("complete" if all(p.get("count_verified") for p in playlists) else "unverified"),
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "playlists": playlists, "playlist_count": len(playlists),
                    "item_count": len(rows), "previous_snapshot": str(previous_path) if previous_path else None,
                    "changes": {"added_count": sum(added.values()), "removed_count": sum(removed.values())},
                    "sha256": {name: hashlib.sha256((target / name).read_bytes()).hexdigest()
                               for name in ("songs.json", "songs.csv")}}
        (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    except BaseException:
        for child in target.iterdir():
            child.unlink()
        target.rmdir()
        raise
    return target


def main():
    parser = argparse.ArgumentParser(description="Back up 15 explicitly selected Deezer playlists")
    parser.add_argument("--login", action="store_true", help="Open persistent browser for interactive login")
    parser.add_argument("--headless", action="store_true", help="Run without browser window after login")
    parser.add_argument("--cdp", default=None, metavar="URL",
                        help="Connect to an already running Chrome debugging endpoint (e.g. http://127.0.0.1:9222)")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    if args.login and args.cdp:
        parser.error("--login and --cdp cannot be combined; authenticate in Chrome before connecting")
    with sync_playwright() as pw:
        if args.cdp:
            if not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):\d+", args.cdp):
                parser.error("--cdp must be a local endpoint such as http://127.0.0.1:9222")
            browser = pw.chromium.connect_over_cdp(args.cdp, timeout=10000)
            if not browser.contexts:
                raise RuntimeError("No Chrome context is available over CDP")
            context = browser.contexts[0]
            # Run in our own tab. Never close the user's Chrome process.
            page = context.new_page()
        else:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            context = pw.chromium.launch_persistent_context(
                str(PROFILE_DIR), headless=args.headless and not args.login,
                viewport={"width": 1440, "height": 900})
            page = context.pages[0] if context.pages else context.new_page()
        try:
            if args.login:
                page.goto(LIBRARY_URL)
                input("Log in to Deezer in the browser, then press Enter here...")
                return 0
            playlists = selected_playlists()
            rows = []
            for playlist in playlists:
                extracted = extract_playlist(page, playlist)
                rows.extend(extracted)
                print(f"Collected {playlist['title']}: {len(extracted)} tracks (unverified total)")
            # Do not write a successful snapshot until all 15 playlists validate.
            target = save_snapshot(rows, playlists, ROOT)
            print(f"Deezer local export: {target} ({len(playlists)} playlists, {len(rows)} tracks)")
            print("All playlist counts verified against Deezer mastheads; snapshot may be published.")
        finally:
            if args.cdp:
                page.close()
                browser.close()  # Detach Playwright; leave externally launched Chrome running.
            else:
                context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
