"""Versioned, offline genre classification. No model or remote API is called.

The artist map is the default; the track map overrides specific recordings.
AI-created values remain inferred even after a second-AI review. Only explicit
human confirmation should use status=confirmed.
"""
import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "metadata"
ARTISTS = ROOT / "artist_genres.json"
TRACKS = ROOT / "track_genres.json"
TAXONOMY = ROOT / "genre_taxonomy.json"
VALID_STATUSES = {"inferred", "confirmed"}
VALID_SOURCES = {"ai", "manual"}


def normalize(value):
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.casefold().replace("&", " and ")
    return " ".join(re.findall(r"[a-z0-9]+", value))


def track_key(artist, title):
    return normalize(artist) + "::" + normalize(title)


def read_json(path):
    def reject_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r} in {path}")
            result[key] = value
        return result

    return json.loads(Path(path).read_text(encoding="utf-8"),
                      object_pairs_hook=reject_duplicate_keys)


def validate_entry(key, entry, taxonomy):
    if not isinstance(entry, dict):
        raise ValueError(f"Genre entry {key}: expected object")
    if set(entry) - {"genres", "status", "source", "reviewed_by"}:
        raise ValueError(f"Genre entry {key}: unknown fields")
    genres = entry.get("genres")
    if not isinstance(genres, list) or not genres or len(set(genres)) != len(genres):
        raise ValueError(f"Genre entry {key}: invalid genres list")
    if any(not isinstance(g, str) or g not in taxonomy for g in genres):
        raise ValueError(f"Genre entry {key}: genre outside taxonomy")
    if entry.get("status") not in VALID_STATUSES or entry.get("source") not in VALID_SOURCES:
        raise ValueError(f"Genre entry {key}: missing/invalid status or source")
    if entry["status"] == "confirmed" and entry["source"] != "manual":
        raise ValueError(f"Genre entry {key}: only human/manual labels may be confirmed")
    if "reviewed_by" in entry and entry["reviewed_by"] not in (None, "second_ai", "manual"):
        raise ValueError(f"Genre entry {key}: invalid reviewed_by")
    if entry["status"] == "confirmed" and entry.get("reviewed_by") == "second_ai":
        raise ValueError(f"Genre entry {key}: AI review does not confirm a genre")


def load_maps(artists_path=ARTISTS, tracks_path=TRACKS, taxonomy_path=TAXONOMY):
    paths = (Path(artists_path), Path(tracks_path), Path(taxonomy_path))
    artists_doc, tracks_doc, taxonomy_doc = (read_json(p) for p in paths)
    for doc in (artists_doc, tracks_doc, taxonomy_doc):
        if doc.get("schema_version") != 1:
            raise ValueError("Unsupported genre mapping schema_version")
    taxonomy = taxonomy_doc.get("genres")
    if (not isinstance(taxonomy, list) or not taxonomy
            or any(not isinstance(g, str) or not g.strip() for g in taxonomy)
            or len(set(taxonomy)) != len(taxonomy)):
        raise ValueError("Invalid taxonomy")
    artists, tracks = artists_doc.get("artists"), tracks_doc.get("tracks")
    if not isinstance(artists, dict) or not isinstance(tracks, dict):
        raise ValueError("Genre mappings must contain artists/tracks objects")
    for collection, kind in ((artists, "artist"), (tracks, "track")):
        for key, entry in collection.items():
            if (not isinstance(key, str) or not key
                    or (kind == "artist" and key != normalize(key))
                    or (kind == "track" and (
                        "::" not in key or
                        key != track_key(*key.split("::", 1))
                    ))):
                raise ValueError(f"Genre {kind} key must be normalized: {key!r}")
            validate_entry(key, entry, taxonomy)
    digest = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
    }
    return {"artists": artists, "tracks": tracks, "taxonomy": taxonomy,
            "sha256": digest}


def classify_song(song, maps):
    artist = normalize(song.get("artist"))
    key = track_key(song.get("artist"), song.get("music_title"))
    entry = maps["tracks"].get(key)
    level = "track" if entry is not None else "artist"
    if entry is None:
        entry = maps["artists"].get(artist)
    if entry is None:
        return {
            "genres": [], "genre_status": "unknown",
            "genre_source": None, "genre_level": None,
            "genre_reviewed_by": None,
        }
    return {
        "genres": list(entry["genres"]), "genre_status": entry["status"],
        "genre_source": entry["source"], "genre_level": level,
        "genre_reviewed_by": entry.get("reviewed_by"),
    }


def enrich_songs(songs, maps):
    enriched = []
    for song in songs:
        enriched.append({**song, **classify_song(song, maps)})
    return enriched


def coverage(songs):
    counts = Counter(row.get("genre_status", "unknown") for row in songs)
    return {
        "total": len(songs),
        "classified": counts["inferred"] + counts["confirmed"],
        "unknown": counts["unknown"],
        "inferred": counts["inferred"],
        "confirmed": counts["confirmed"],
    }


def pending_artists(songs, maps, limit_samples=5):
    pending = {}
    for song in songs:
        artist, title = song.get("artist", ""), song.get("music_title", "")
        key = normalize(artist)
        if not key or not normalize(title):
            continue
        if key in maps["artists"] or track_key(artist, title) in maps["tracks"]:
            continue
        entry = pending.setdefault(key, {"artist": artist, "artist_key": key,
                                         "songs": [], "albums": [], "song_count": 0})
        entry["song_count"] += 1
        if len(entry["songs"]) < limit_samples and title not in entry["songs"]:
            entry["songs"].append(title)
        album = song.get("album")
        if album and len(entry["albums"]) < limit_samples and album not in entry["albums"]:
            entry["albums"].append(album)
    return sorted(pending.values(), key=lambda p: (-p["song_count"], p["artist_key"]))


def review_candidates(songs, maps):
    """Review inferred decisions not yet audited by a second AI, both levels."""
    counts = Counter(normalize(s.get("artist")) for s in songs)
    examples = {}
    for song in songs:
        key = normalize(song.get("artist"))
        examples.setdefault(key, [])
        title = song.get("music_title")
        if title and title not in examples[key] and len(examples[key]) < 5:
            examples[key].append(title)
    items = [{"level": "artist", "key": key, "genres": value["genres"],
              "status": value["status"], "source": value["source"],
              "reviewed_by": value.get("reviewed_by"),
              "song_count": counts.get(key, 0),
              "example_songs": examples.get(key, [])}
             for key, value in sorted(maps["artists"].items())
             if value["status"] == "inferred" and not value.get("reviewed_by")]
    items += [{"level": "track", "key": key, "genres": value["genres"],
               "status": value["status"], "source": value["source"],
               "reviewed_by": value.get("reviewed_by"),
               "song_count": sum(track_key(s.get("artist"), s.get("music_title")) == key
                                 for s in songs)}
              for key, value in sorted(maps["tracks"].items())
              if value["status"] == "inferred" and not value.get("reviewed_by")]
    return items
