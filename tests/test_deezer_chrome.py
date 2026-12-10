import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import ensure_deezer_chrome as launcher


class ChromeLauncherTests(unittest.TestCase):
    def test_reuses_existing_endpoint_without_starting_browser(self):
        with patch.object(launcher, "cdp_available", return_value=True), patch.object(
            launcher.subprocess, "Popen"
        ) as popen:
            self.assertEqual(launcher.main(), 0)
            popen.assert_not_called()

    def test_starts_chrome_with_isolated_loopback_profile(self):
        process = Mock()
        process.poll.return_value = None
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / "chrome-cdp"
            with patch.object(launcher, "PROFILE", profile), patch.object(
                launcher, "cdp_available", side_effect=[False, True]
            ), patch.object(
                launcher.shutil, "which", return_value="/usr/bin/google-chrome"
            ), patch.object(
                launcher.subprocess, "Popen", return_value=process
            ) as popen:
                self.assertEqual(launcher.main(), 0)
            args = popen.call_args.args[0]
            self.assertTrue(profile.is_dir())
            self.assertIn("--remote-debugging-address=127.0.0.1", args)
            self.assertIn("--remote-debugging-port=9222", args)
            self.assertIn(f"--user-data-dir={profile}", args)
            self.assertIn(launcher.START_URL, args)
            self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_no_chrome_does_not_attempt_to_start_browser(self):
        with patch.object(launcher, "cdp_available", return_value=False), patch.dict(
            "os.environ", {"DEEZER_CHROME_BIN": ""}), patch.object(
            launcher.shutil, "which", return_value=None
        ), patch.object(launcher.subprocess, "Popen") as popen:
            self.assertEqual(launcher.main(), 1)
            popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
