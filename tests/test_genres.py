import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from genre_catalog import (
    classify_song, coverage, enrich_songs, load_maps, normalize,
    pending_artists, review_candidates, track_key,
)
from consolidate_music import save_catalogue
from publish_backups import validate_snapshot


def maps(artists=None, tracks=None):
    return {"artists": artists or {}, "tracks": tracks or {},
            "taxonomy": ["Metal", "Rock", "Pop", "Forró", "Other"],
            "sha256": {"artist_genres.json": "a", "track_genres.json": "b",
                       "genre_taxonomy.json": "c"}}


def decision(genre, source="ai", status="inferred", reviewed_by=None):
    return {"genres": [genre], "source": source, "status": status,
            "reviewed_by": reviewed_by}


def song(title, artist):
    return {"music_title": title, "artist": artist, "album": "Album",
            "primary_provider": "deezer", "primary_url": "",
            "occurrence_count": 1, "providers": ["deezer"],
            "playlist_count": 1, "sources": []}


class GenreClassificationTests(unittest.TestCase):
    def test_artist_mapping_is_reused_for_unseen_songs(self):
        data = maps(artists={"king diamond": decision("Metal")})
        rows = [song("Abigail", "King Diamond"), song("New song", "King Diamond")]
        annotated = enrich_songs(rows, data)
        self.assertEqual([r["genres"] for r in annotated], [["Metal"], ["Metal"]])
        self.assertTrue(all(r["genre_level"] == "artist" for r in annotated))
        self.assertTrue(all(r["genre_status"] == "inferred" for r in annotated))

    def test_specific_track_overrides_artist_without_affecting_other_songs(self):
        data = maps(
            artists={"band": decision("Rock")},
            tracks={track_key("Band", "Song"): decision("Metal", "manual", "confirmed")},
        )
        annotated = enrich_songs([song("Song", "Band"), song("Other", "Band")], data)
        self.assertEqual(annotated[0]["genres"], ["Metal"])
        self.assertEqual(annotated[0]["genre_status"], "confirmed")
        self.assertEqual(annotated[0]["genre_level"], "track")
        self.assertEqual(annotated[1]["genres"], ["Rock"])

    def test_unknown_has_no_fake_confidence_or_genre(self):
        unknown = classify_song(song("New Song", "New Artist"), maps())
        self.assertEqual(unknown["genres"], [])
        self.assertEqual(unknown["genre_status"], "unknown")
        self.assertIsNone(unknown["genre_source"])

    def test_reviewed_by_second_ai_is_still_inferred(self):
        data = maps(artists={
            "metallica": decision("Metal", reviewed_by="second_ai")
        })
        annotated = enrich_songs([song("One", "Metallica")], data)
        self.assertEqual(annotated[0]["genre_status"], "inferred")
        self.assertEqual(annotated[0]["genre_reviewed_by"], "second_ai")

    def test_pending_artists_only_includes_new_artists(self):
        data = maps(artists={"metallica": decision("Metal")})
        rows = [song("One", "Metallica"), song("Track 1", "New Artist"),
                song("Track 2", "New Artist"), song("Track 3", "Other Band")]
        pending = pending_artists(rows, data)
        self.assertEqual({p["artist_key"] for p in pending}, {"new artist", "other band"})
        self.assertEqual(pending[0]["artist_key"], "new artist")
        self.assertEqual(pending[0]["song_count"], 2)

    def test_review_queue_only_inferred_not_yet_reviewed(self):
        data = maps(artists={
            "metallica": decision("Metal"),
            "a ha": decision("Pop", reviewed_by="second_ai"),
            "queen": decision("Rock", "manual", "confirmed"),
        })
        reviews = review_candidates([song("One", "Metallica")], data)
        self.assertEqual([r["key"] for r in reviews], ["metallica"])

    def test_review_queue_includes_track_exceptions(self):
        data = maps(tracks={
            track_key("Band", "Song"): decision("Metal")
        })
        reviews = review_candidates([song("Song", "Band")], data)
        self.assertEqual(reviews[0]["level"], "track")
        self.assertEqual(reviews[0]["key"], "band::song")

    def test_maps_are_validated_and_invalid_confirmed_ai_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, t, g = (root / n for n in (
                "artist_genres.json", "track_genres.json", "genre_taxonomy.json"))
            g.write_text(json.dumps({"schema_version": 1, "genres": ["Metal", "Rock"]}))
            t.write_text(json.dumps({"schema_version": 1, "tracks": {}}))
            a.write_text(json.dumps({"schema_version": 1, "artists": {
                "king diamond": decision("Metal")}}))
            self.assertEqual(load_maps(a, t, g)["artists"]["king diamond"]["genres"], ["Metal"])
            a.write_text(json.dumps({"schema_version": 1, "artists": {
                "king diamond": decision("Metal", "ai", "confirmed")}}))
            with self.assertRaisesRegex(ValueError, "only human/manual"):
                load_maps(a, t, g)

    def test_duplicate_map_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = root / "artist_genres.json"
            t = root / "track_genres.json"
            g = root / "genre_taxonomy.json"
            a.write_text('{"schema_version":1,"artists":{"metallica":{"genres":["Metal"],'
                         '"status":"inferred","source":"ai"},'
                         '"metallica":{"genres":["Rock"],"status":"inferred","source":"ai"}}}')
            t.write_text('{"schema_version":1,"tracks":{}}')
            g.write_text('{"schema_version":1,"genres":["Metal","Rock"]}')
            with self.assertRaisesRegex(ValueError, "Duplicate JSON key"):
                load_maps(a, t, g)

    def test_invalid_genre_and_non_normalized_artist_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, t, g = (root / n for n in (
                "artist_genres.json", "track_genres.json", "genre_taxonomy.json"))
            g.write_text(json.dumps({"schema_version": 1, "genres": ["Metal"]}))
            t.write_text(json.dumps({"schema_version": 1, "tracks": {}}))
            a.write_text(json.dumps({"schema_version": 1, "artists": {
                "metallica": decision("Samba")}}))
            with self.assertRaisesRegex(ValueError, "outside taxonomy"):
                load_maps(a, t, g)
            a.write_text(json.dumps({"schema_version": 1, "artists": {
                "Metallica": decision("Metal")}}))
            with self.assertRaisesRegex(ValueError, "normalized"):
                load_maps(a, t, g)

    def test_snapshot_contains_genre_columns_and_provenance_hash(self):
        artists = {"king diamond": decision("Metal")}
        sample = [song("Abigail", "King Diamond"), song("Unknown", "New Artist")]
        source = {"deezer": {"playlist_count": 0, "playlists": [],
                             "item_count": 2, "timestamp": "20261210",
                             "sha256": "x" * 64}}
        with tempfile.TemporaryDirectory() as directory:
            snapshot = save_catalogue(Path(directory), sample, [], source,
                                      genre_maps=maps(artists=artists))
            validate_snapshot(snapshot)
            rows = json.loads((snapshot / "songs.json").read_text())
            self.assertEqual(rows[0]["genres"], ["Metal"])
            self.assertEqual(rows[1]["genres"], [])
            manifest = json.loads((snapshot / "manifest.json").read_text())
            self.assertEqual(manifest["genre_coverage"]["classified"], 1)
            self.assertEqual(manifest["genre_coverage"]["unknown"], 1)
            self.assertIn("genre_mapping_sha256", manifest)
            csv_text = (snapshot / "songs.csv").read_text(encoding="utf-8-sig")
            self.assertIn("genre_status", csv_text)
            self.assertIn("Metal", csv_text)

    def test_existing_maps_remain_unchanged_when_generating_pending(self):
        data = maps(artists={"metallica": decision("Metal")})
        pending_artists([song("New", "New Band")], data)
        self.assertEqual(data["artists"], {"metallica": decision("Metal")})

    def test_normalize_is_shared_with_consolidated(self):
        self.assertEqual(normalize("a-ha"), "a ha")
        self.assertEqual(track_key("King Diamond", "Abigail"),
                         "king diamond::abigail")


if __name__ == "__main__":
    unittest.main()
