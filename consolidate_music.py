"""Create an auditable, deduplicated catalogue from verified YouTube/Deezer snapshots.

No input snapshot is modified. Matching is conservative: artist and recording
title must agree after safe normalization. Source playlist memberships survive.
"""
import argparse
import csv
import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from publish_backups import latest_snapshot, validate_snapshot
from genre_catalog import load_maps, enrich_songs, coverage, normalize

YOUTUBE_ROOT = Path(os.getenv("SNAPSHOT_DIR", "/home/ruan/backups/youtube-music-extractor"))
DEEZER_ROOT = Path(os.getenv("DEEZER_SNAPSHOT_DIR", str(Path.home() / "backups/youtube-music-extractor/deezer")))
OUTPUT_ROOT = Path(os.getenv("CONSOLIDATED_SNAPSHOT_DIR", str(Path.home() / "backups/youtube-music-extractor/consolidated")))
FIELDS = ("music_title", "artist", "album", "genres", "genre_status",
          "genre_source", "genre_level", "genre_reviewed_by", "primary_provider",
          "primary_url", "occurrence_count", "providers", "playlist_count", "sources")
VIDEO_SUFFIX = re.compile(
    r"\s*(?:\(|\[)(?:official\s+)?(?:music\s+)?video(?:\s+clip)?(?:\)|\])\s*$",
    re.I
)
TOPIC_SUFFIX = re.compile(r"\s*-\s*topic\s*$", re.I)
VEVO_SUFFIX = re.compile(r"vevo$", re.I)


def youtube_artist(value):
    value = TOPIC_SUFFIX.sub("", value.strip())
    return VEVO_SUFFIX.sub("", value).strip()


def canonical_song_title(row, provider):
    title = str(row.get("music_title") or "").strip()
    if provider == "youtube":
        title = VIDEO_SUFFIX.sub("", title).strip()
        channel = youtube_artist(str(row.get("artist") or ""))
        # Remove the artist prefix only when it agrees with the uploader.
        # Keep other hyphenated song titles and version tags intact.
        if " - " in title:
            prefix, suffix = title.split(" - ", 1)
            if normalize(prefix) == normalize(channel):
                title = suffix.strip()
                title = VIDEO_SUFFIX.sub("", title).strip()
    return title


def identity(row, provider):
    title = canonical_song_title(row, provider)
    artist = (youtube_artist(str(row.get("artist") or ""))
              if provider == "youtube" else str(row.get("artist") or ""))
    return (normalize(title), normalize(artist))


def record(provider, row):
    if provider == "youtube":
        return {
            "provider": provider, "playlist_id": str(row["playlist_id"]),
            "playlist_title": row.get("playlist_title", ""),
            "position": row["position"], "music_title": row.get("music_title", ""),
            "artist": row.get("artist", ""), "album": "",
            "url": row.get("video_url", ""), "video_id": row.get("video_id", ""),
            "playlist_item_id": row.get("playlist_item_id", ""),
            "availability": row.get("availability", ""),
        }
    return {
        "provider": provider, "playlist_id": str(row["playlist_id"]),
        "playlist_title": row.get("playlist_title", ""),
        "position": row["position"], "music_title": row.get("music_title", ""),
        "artist": row.get("artist", ""), "album": row.get("album", ""),
        "url": row.get("track_url", ""), "video_id": "", "playlist_item_id": "",
        "availability": "available",
    }


def priority(source):
    # Prefer the most complete entry; when equally complete, prefer Deezer.
    filled = sum(bool(str(source.get(key) or "").strip())
                 for key in ("music_title", "artist", "album", "url"))
    return (filled, source["provider"] == "deezer")


def consolidate(deezer_rows, youtube_rows):
    groups = defaultdict(list)
    unmatched = []
    for provider, rows in (("deezer", deezer_rows), ("youtube", youtube_rows)):
        for row in rows:
            item = record(provider, row)
            key = identity(row, provider)
            # Deleted/private YouTube entries and rows without an artist or
            # a meaningful title are not safe to merge with any other row.
            if (not all(key) or item["availability"] == "unavailable"
                    or key[0] in ("private video", "deleted video")):
                unmatched.append(item)
                continue
            groups[key].append(item)

    songs = []
    for sources in groups.values():
        # Stable sort: best metadata first, then provider/playlist/position.
        sources.sort(key=lambda s: (-priority(s)[0], -int(priority(s)[1]),
                                    s["provider"], s["playlist_id"], s["position"]))
        primary = sources[0]
        playlists = sorted({(s["provider"], s["playlist_id"]) for s in sources})
        songs.append({
            "music_title": (canonical_song_title(primary, primary["provider"])
                            if primary["provider"] == "youtube" else primary["music_title"]),
            "artist": (youtube_artist(primary["artist"])
                       if primary["provider"] == "youtube" else primary["artist"]),
            "album": primary["album"] or next((x["album"] for x in sources if x["album"]), ""),
            "primary_provider": primary["provider"],
            "primary_url": primary["url"] or next((x["url"] for x in sources if x["url"]), ""),
            "occurrence_count": len(sources),
            "providers": sorted({s["provider"] for s in sources}),
            "playlist_count": len(playlists),
            "sources": sources,
        })
    # Unmatchable entries must still appear in the unified list as independent
    # records; never discard private/deleted items or tracks with sparse data.
    for item in unmatched:
        songs.append({
            "music_title": item["music_title"],
            "artist": item["artist"],
            "album": item["album"],
            "primary_provider": item["provider"],
            "primary_url": item["url"],
            "occurrence_count": 1,
            "providers": [item["provider"]],
            "playlist_count": 1,
            "sources": [item],
        })
    songs.sort(key=lambda r: (normalize(r["artist"]), normalize(r["music_title"]),
                              r["primary_provider"]))
    return songs, unmatched


def save_catalogue(root, songs, unmatched, sources, genre_maps=None):
    # Genre inference is a local, deterministic map lookup; never calls an AI.
    maps = genre_maps if genre_maps is not None else load_maps()
    songs = enrich_songs(songs, maps)
    genre_stats = coverage(songs)
    root.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = root / name
    target.mkdir(exist_ok=False)
    try:
        (target / "songs.json").write_text(
            json.dumps(songs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        with (target / "songs.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            for song in songs:
                writer.writerow({**song, "genres": "|".join(song["genres"]),
                                 "providers": ",".join(song["providers"]),
                                 "sources": json.dumps(song["sources"], ensure_ascii=False)})
        (target / "unmatched.json").write_text(
            json.dumps(unmatched, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        manifest = {
            "source": "consolidated", "status": "complete",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "playlist_count": sum(source["playlist_count"] for source in sources.values()),
            "playlists": [
                {"provider": provider, **p}
                for provider, source in sources.items() for p in source["playlists"]
            ],
            "item_count": len(songs),
            "input_occurrences": sum(source["item_count"] for source in sources.values()),
            "matched_occurrences": sum(x["occurrence_count"] for x in songs) - len(unmatched),
            "unmatched_occurrences": len(unmatched),
            "removed_duplicates": sum(x["occurrence_count"] - 1 for x in songs),
            "matching_policy": "normalized_title_and_artist_conservative_v1",
            "genre_coverage": genre_stats,
            "genre_mapping_sha256": maps["sha256"],
            "input_snapshots": {provider: {
                "timestamp": source["timestamp"], "sha256": source["sha256"]
            } for provider, source in sources.items()},
            "sha256": {
                file: hashlib.sha256((target / file).read_bytes()).hexdigest()
                for file in ("songs.json", "songs.csv", "unmatched.json")
            },
        }
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except BaseException:
        for file in target.iterdir():
            file.unlink()
        target.rmdir()
        raise
    return target


def load_source(provider, explicit=None):
    root = DEEZER_ROOT if provider == "deezer" else YOUTUBE_ROOT
    path = validate_snapshot(explicit) if explicit else latest_snapshot(root)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("source", "youtube") != provider:
        raise ValueError(f"Wrong provider snapshot: {path}")
    rows = json.loads((path / "songs.json").read_text(encoding="utf-8"))
    return rows, {
        "timestamp": path.name,
        "sha256": manifest["sha256"]["songs.json"],
        "playlist_count": manifest["playlist_count"], "playlists": manifest["playlists"],
        "item_count": manifest["item_count"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build unified Deezer + YouTube song catalogue")
    parser.add_argument("--deezer-snapshot", type=Path)
    parser.add_argument("--youtube-snapshot", type=Path)
    args = parser.parse_args(argv)
    deezer, d_meta = load_source("deezer", args.deezer_snapshot)
    youtube, y_meta = load_source("youtube", args.youtube_snapshot)
    songs, unmatched = consolidate(deezer, youtube)
    if len(deezer) + len(youtube) != sum(s["occurrence_count"] for s in songs):
        raise ValueError("Consolidation lost or duplicated an input occurrence")
    target = save_catalogue(OUTPUT_ROOT, songs, unmatched,
                            {"deezer": d_meta, "youtube": y_meta})
    print(f"Unified catalogue: {target}")
    print(f"Unified entries: {len(songs)}; duplicates collapsed: "
          f"{sum(s['occurrence_count'] - 1 for s in songs)}; "
          f"unmatched/incomplete: {len(unmatched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
