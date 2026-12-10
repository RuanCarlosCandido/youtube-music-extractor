"""Regression tests for the default Makefile orchestration."""
import re
import unittest
from pathlib import Path


MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"


def recipe(target):
    text = MAKEFILE.read_text(encoding="utf-8")
    match = re.search(rf"(?m)^{re.escape(target)}:(?:[^\n]*)\n((?:\t[^\n]*\n)+)", text)
    if not match:
        raise AssertionError(f"Missing Makefile recipe for {target}")
    return [line.strip() for line in match.group(1).splitlines()]


class DefaultWorkflowTests(unittest.TestCase):
    def test_run_is_full_sequential_pipeline(self):
        self.assertEqual(recipe("run"), [
            "$(MAKE) youtube-run",
            "$(MAKE) deezer-cdp",
            "$(MAKE) consolidate",
            "$(MAKE) publish",
            "$(MAKE) deezer-publish",
            "$(MAKE) consolidate-publish",
        ])

    def test_youtube_run_retains_old_extraction(self):
        self.assertTrue(any("export_youtube_music.py" in line
                            for line in recipe("youtube-run")))

    def test_deezer_cdp_starts_chrome_first(self):
        self.assertEqual(recipe("deezer-cdp")[:2], [
            "$(PY) ensure_deezer_chrome.py",
            "$(PY) export_deezer.py --cdp http://127.0.0.1:9222",
        ])

    def test_backup_alias_and_no_recursive_run_dependency(self):
        text = MAKEFILE.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^backup: run$")
        self.assertRegex(text, r"(?m)^youtube-backup: youtube-run publish$")
        self.assertNotRegex(text, r"(?m)^run:.*youtube-backup")


if __name__ == "__main__":
    unittest.main()
