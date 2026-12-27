"""Offline checks for persistent storage and the one-file launcher."""
from io import BytesIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jnu_auth
import launcher
from runtime_paths import data_dir


class RuntimePaths(unittest.TestCase):
    def test_source_keeps_existing_workspace(self):
        with patch.object(sys, "frozen", False, create=True):
            self.assertEqual(data_dir(launcher.__file__), Path(launcher.__file__).resolve().parent)

    def test_two_unpack_locations_one_user_profile(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder}), \
                patch.object(sys, "frozen", True, create=True):
            root = Path(folder)
            expected = root / "JNU-CourseKit"
            for location in ("_MEI001", "_MEI002"):
                self.assertEqual(data_dir(str(root / location / "launcher.py")), expected)
            self.assertEqual(jnu_auth._profile_for("msedge.exe"), expected / ".browser_profile_edge")
            self.assertEqual(jnu_auth._profile_for("chrome.exe"), expected / ".browser_profile")
            self.assertFalse(expected.exists())

    def test_duplicate_waits_for_ready_port(self):
        stream = BytesIO()
        def ready(_):
            stream.seek(0)
            stream.write(b" 12345")
        with patch.object(launcher.time, "sleep", side_effect=ready):
            self.assertEqual(launcher.existing_url(stream), "http://127.0.0.1:12345/")

    def test_bad_port_is_not_opened(self):
        with patch.object(launcher.time, "sleep"), self.assertRaises(RuntimeError):
            launcher.existing_url(BytesIO(b" 65536"))
