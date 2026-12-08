import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from azurplan.local_settings import choose_display, load_settings, save_settings


class LocalSettingsTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.local.json"
            self.assertEqual(load_settings(path), {})
            data = {"adb_address": "127.0.0.1:16416",
                    "adb_displays": {"127.0.0.1:16416": {
                        "physical_id": "4619827820427265280", "name": "mumuscreen000",
                        "logical_id": 0}}}
            save_settings(data, path)
            self.assertEqual(load_settings(path), data)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_display_preference(self):
        displays = [
            SimpleNamespace(physical_id="a", logical_id=0, name="main"),
            SimpleNamespace(physical_id="b", logical_id=5, name="game"),
        ]
        self.assertEqual(choose_display(displays, {}), 0)
        self.assertEqual(choose_display(displays, {"physical_id": "b"}), 1)
        self.assertEqual(choose_display(displays, {"physical_id": "old", "name": "game"}), 1)
        self.assertEqual(choose_display(displays, {"physical_id": "old"}), 0)


if __name__ == "__main__":
    unittest.main()
