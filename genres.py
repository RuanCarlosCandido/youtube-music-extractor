"""Create offline work queues for Codex without calling any AI/API.

Use another AI to fill version-controlled JSON maps; this tool only validates
and reports deterministic genre coverage and unresolved artists.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from genre_catalog import load_maps, coverage, enrich_songs, pending_artists, review_candidates
from publish_backups import latest_snapshot
from consolidate_music import OUTPUT_ROOT

REPORT_ROOT = Path.home() / "backups/youtube-music-extractor/genre-reports"


def run(argv=None):
    parser = argparse.ArgumentParser(description="Genre maps: validate, pending or review")
    parser.add_argument("action", choices=("validate", "pending", "review"))
    parser.add_argument("--snapshot", type=Path, default=None,
                        help="Consolidated snapshot; defaults to most recent")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0,
                        help="Maximum artists in queue (0=all)")
    args = parser.parse_args(argv)

    maps = load_maps()
    print(f"Genre maps valid: {len(maps['artists'])} artists, "
          f"{len(maps['tracks'])} song exceptions, "
          f"{len(maps['taxonomy'])} allowed genres.")
    if args.action == "validate":
        return 0

    snapshot = latest_snapshot(OUTPUT_ROOT) if args.snapshot is None else None
    if args.snapshot is not None:
        from publish_backups import validate_snapshot
        snapshot = validate_snapshot(args.snapshot)
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("source") != "consolidated":
        raise ValueError("Expected a consolidated snapshot")
    songs = json.loads((snapshot / "songs.json").read_text(encoding="utf-8"))
    annotated = enrich_songs(songs, maps)
    stats = coverage(annotated)
    if args.action == "pending":
        entries = pending_artists(annotated, maps)
        field = "artists_to_classify"
    else:
        entries = review_candidates(annotated, maps)
        field = "decisions_to_review"

    total_entries = len(entries)
    if args.limit < 0:
        parser.error("--limit must be >= 0")
    if args.limit:
        entries = entries[:args.limit]

    report = {
        "report_type": args.action,
        "source_snapshot": snapshot.name,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "coverage": stats,
        "allowed_genres": maps["taxonomy"],
        "total_decisions" if args.action == "review" else "total_artists": total_entries,
        "included_decisions" if args.action == "review" else "included_artists": len(entries),
        "notes": ("Do not use this report as a classification source. "
                  "Write genre decisions to metadata/*.json and validate the maps."),
        field: entries,
    }
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    output = args.output or REPORT_ROOT / f"{args.action}-{snapshot.name}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(f"Genre coverage: {stats['classified']}/{stats['total']} classified "
          f"({stats['inferred']} inferred; {stats['confirmed']} confirmed; "
          f"{stats['unknown']} unknown)")
    print(f"{args.action.title()} queue: {total_entries} entries; "
          f"report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
