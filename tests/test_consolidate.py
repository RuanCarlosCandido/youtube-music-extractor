import json
import tempfile
import unittest
from pathlib import Path

from consolidate_music import (
    canonical_song_title, consolidate, identity, normalize, save_catalogue,
)
from publish_backups import validate_snapshot


def deezer(title, artist, album, playlist="d1", position=0):
    return {
        "playlist_id": playlist, "playlist_title": "Metal/Rock",
        "position": position, "music_title": title,
        "artist": artist, "album": album,
        "track_url": "https://www.deezer.com/track/123",
    }


def youtube(title, channel, playlist="y1", position=0, available=True):
    return {
        "playlist_id": playlist, "playlist_title": "Rock",
        "position": position, "music_title": title,
        "artist": channel, "video_id": "vid-123" if available else "",
        "video_url": "https://youtube.com/watch?v=vid-123" if available else "",
        "playlist_item_id": f"item-{playlist}-{position}",
        "availability": "available" if available else "unavailable",
    }


class CatalogueTests(unittest.TestCase):
    def test_cross_provider_dedup_prefers_deezer_and_preserves_every_membership(self):
        d = [deezer("Abigail", "King Diamond", "Abigail", "d1"),
             deezer("Abigail", "King Diamond", "Abigail", "d2"),
             deezer("Abigail", "King Diamond", "Abigail", "d3")]
        y = [youtube("King Diamond - Abigail (Official Video)", "King Diamond - Topic", "y1"),
             youtube("Abigail", "King Diamond", "y2")]
        result, unmatched = consolidate(d, y)
        self.assertEqual(len(result), 1)
        self.assertFalse(unmatched)
        self.assertEqual(result[0]["music_title"], "Abigail")
        self.assertEqual(result[0]["artist"], "King Diamond")
        self.assertEqual(result[0]["album"], "Abigail")
        self.assertEqual(result[0]["primary_provider"], "deezer")
        self.assertEqual(result[0]["occurrence_count"], 5)
        self.assertEqual(result[0]["playlist_count"], 5)
        self.assertEqual({(s["provider"], s["playlist_id"])
                          for s in result[0]["sources"]},
                         {("deezer", "d1"), ("deezer", "d2"), ("deezer", "d3"),
                          ("youtube", "y1"), ("youtube", "y2")})

    def test_more_complete_youtube_wins_over_sparse_deezer(self):
        d = deezer("Song", "Band", "", "d1")
        d["track_url"] = ""
        y = youtube("Song (Official Video)", "Band", "y1")
        songs, _ = consolidate([d], [y])
        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0]["primary_provider"], "youtube")
        self.assertEqual(songs[0]["occurrence_count"], 2)

    def test_live_remix_and_remaster_versions_do_not_merge(self):
        rows = [deezer("Song", "Artist", "Album"),
                deezer("Song (Live)", "Artist", "Live Album"),
                deezer("Song (Remastered 2011)", "Artist", "Reissue"),
                deezer("Song (Remix)", "Artist", "Remixes")]
        songs, _ = consolidate(rows, [])
        self.assertEqual(len(songs), 4)

    def test_songs_by_different_artists_do_not_merge(self):
        songs, _ = consolidate([deezer("Hallelujah", "Artist A", "Album")],
                               [youtube("Hallelujah", "Artist B")])
        self.assertEqual(len(songs), 2)

    def test_youtube_unrelated_uploader_does_not_cross_match(self):
        songs, _ = consolidate([deezer("Abigail", "King Diamond", "Abigail")],
                               [youtube("King Diamond - Abigail", "Fan Uploads")])
        self.assertEqual(len(songs), 2)

    def test_unavailable_entry_is_kept_separate_not_dropped(self):
        songs, unmatched = consolidate([], [
            youtube("Private video", "", "y1", available=False),
            youtube("Private video", "", "y2", available=False),
        ])
        self.assertEqual(len(songs), 2)
        self.assertEqual(len(unmatched), 2)
        self.assertEqual(sum(x["occurrence_count"] for x in songs), 2)

    def test_normalization_accents_and_official_video_suffix(self):
        self.assertEqual(normalize("Súplica Cearense"), "suplica cearense")
        self.assertEqual(canonical_song_title(
            youtube("Banda - Música (Official Music Video)", "Banda"), "youtube"),
            "Música")
        self.assertEqual(identity(deezer("Música", "Banda", "Album"), "deezer"),
                         identity(youtube("Banda - Música (Official Music Video)", "Banda"), "youtube"))

    def test_catalogue_is_verified_immutable_snapshot(self):
        songs, unmatched = consolidate([deezer("Song", "Band", "Album")],
                                       [youtube("Song", "Band")])
        sources = {
            p: {"timestamp": "20261210T111111Z", "path": "/tmp/source",
                "sha256": "a" * 64, "playlist_count": 1,
                "playlists": [{"id": p, "title": "Playlist"}],
                "item_count": 1}
            for p in ("deezer", "youtube")
        }
        with tempfile.TemporaryDirectory() as directory:
            snapshot = save_catalogue(Path(directory), songs, unmatched, sources)
            self.assertEqual(validate_snapshot(snapshot), snapshot.resolve())
            manifest = json.loads((snapshot / "manifest.json").read_text())
            self.assertEqual(manifest["item_count"], 1)
            self.assertEqual(manifest["input_occurrences"], 2)
            self.assertEqual(manifest["removed_duplicates"], 1)
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(len(json.loads((snapshot / "songs.json").read_text())), 1)
            self.assertTrue((snapshot / "unmatched.json").exists())


if __name__ == "__main__":
    unittest.main()
