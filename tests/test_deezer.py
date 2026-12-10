import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from export_deezer import (parse_count, validate_positions, validate_observed_rows, save_snapshot,
                           selected_playlists, SELECTED_PLAYLIST_IDS, read_playlist_metadata)
from publish_backups import validate_snapshot


class DeezerExtractionTests(unittest.TestCase):
    def test_only_explicit_urls_and_no_library_page(self):
        selected = selected_playlists()
        self.assertEqual([p["id"] for p in selected], list(SELECTED_PLAYLIST_IDS))
        self.assertEqual(len(selected), 15)
        self.assertTrue(all(p["url"] == f"https://www.deezer.com/pt/playlist/{p['id']}"
                            for p in selected))
        self.assertFalse(any("/library/" in p["url"] for p in selected))

    def test_contiguous_observed_rows_not_claimed_complete(self):
        rows = {i: {"music_title": f"Track {i}"} for i in range(1, 500)}
        self.assertEqual(len(validate_observed_rows(rows, "metal")), 499)
        del rows[125]
        with self.assertRaisesRegex(ValueError, "Missing Deezer row positions"):
            validate_observed_rows(rows, "metal")

    def test_masthead_metadata_forro_and_metal(self):
        for title, count_label, expected in [
            ("Forró", "19 faixas", 19),
            ("Metal/Rock", "1.590 faixas", 1590),
        ]:
            with self.subTest(title=title):
                page = Mock()
                masthead = page.locator.return_value
                masthead.locator.return_value.first.inner_text.return_value = title
                masthead.locator.return_value.all_inner_texts.return_value = [
                    count_label, "1 h 06 minutos", "Atualizado: 6 dias atrás"
                ]
                self.assertEqual(read_playlist_metadata(page, "15470517361"), (title, expected))
                page.locator.assert_called_once_with('[data-testid="masthead"]')
                masthead.wait_for.assert_called_once_with(state="visible", timeout=30000)

    def test_missing_masthead_count_fails_closed(self):
        page = Mock()
        masthead = page.locator.return_value
        masthead.locator.return_value.first.inner_text.return_value = "Forró"
        masthead.locator.return_value.all_inner_texts.return_value = [
            "1 h 06 minutos"
        ]
        with self.assertRaisesRegex(ValueError, "Invalid Deezer playlist metadata"):
            read_playlist_metadata(page, "15470517361")

    def test_missing_leading_index_fails(self):
        rows = {i: {"music_title": f"Track {i}"} for i in range(2, 21)}
        with self.assertRaisesRegex(ValueError, "Invalid ARIA row positions"):
            validate_positions(rows, 19, "forro")

    def test_portuguese_counts(self):
        self.assertEqual(parse_count("509 temas - fã 1"), 509)
        self.assertEqual(parse_count("15 464 temas"), 15464)
        self.assertEqual(parse_count("1 tema"), 1)
        self.assertIsNone(parse_count("sem contagem"))

    def test_indices_complete(self):
        records = {i: {"music_title": f"Song {i}"} for i in range(1, 510)}
        self.assertEqual(len(validate_positions(records, 509, "metal")), 509)
        del records[250]
        with self.assertRaises(ValueError):
            validate_positions(records, 509, "metal")

    def test_incomplete_trailing_songs_fail(self):
        records = {i: {"music_title": "song"} for i in range(1, 471)}
        with self.assertRaises(ValueError):
            validate_positions(records, 509, "metal")

    def test_deezer_snapshot_compatible_with_publisher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            playlists = [{"id": "12", "title": "Metal", "url": "https://www.deezer.com/pt/playlist/12", "expected_count": 1, "count_verified": True}]
            rows = [{"playlist_id": "12", "playlist_title": "Metal", "position": 0,
                     "music_title": "Song", "artist": "Artist", "album": "Album", "track_url": ""}]
            snapshot = save_snapshot(rows, playlists, root)
            self.assertEqual(validate_snapshot(snapshot), snapshot.resolve())
            self.assertEqual(json.loads((snapshot / "manifest.json").read_text())["status"], "complete")
            playlists[0]["count_verified"] = False
            unverified = save_snapshot(rows, playlists, root)
            with self.assertRaisesRegex(ValueError, "not complete"):
                validate_snapshot(unverified)


if __name__ == "__main__":
    unittest.main()
