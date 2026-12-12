import json
import tempfile
import unittest
from pathlib import Path

import app_support


class SettingsTests(unittest.TestCase):
    def test_missing_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(app_support.load_settings(Path(d) / "nope.json"), app_support.DEFAULT_SETTINGS)

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.json"
            app_support.save_settings({"last_speaker": "Kontor", "volume": 42, "manual_ips": ["10.0.0.9"]}, path)
            self.assertEqual(
                app_support.load_settings(path),
                {"last_speaker": "Kontor", "volume": 42, "manual_ips": ["10.0.0.9"]},
            )

    def test_corrupt_or_invalid_values_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.json"
            path.write_text("{ikke json", encoding="utf-8")
            self.assertEqual(app_support.load_settings(path), app_support.DEFAULT_SETTINGS)
            path.write_text(json.dumps({"volume": 500, "manual_ips": "x", "ukjent": 1}), encoding="utf-8")
            settings = app_support.load_settings(path)
            self.assertEqual(settings["volume"], 100)
            self.assertEqual(settings["manual_ips"], [])
            self.assertNotIn("ukjent", settings)


if __name__ == "__main__":
    unittest.main()
