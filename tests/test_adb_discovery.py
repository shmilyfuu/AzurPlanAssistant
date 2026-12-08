import unittest

from azurplan.adb_discovery import parse_mumu_instances, game_display_ids


class DiscoveryTests(unittest.TestCase):
    def test_instances(self):
        payload = {"0": {"adb_port": 16384, "is_android_started": False},
                   "1": {"adb_port": 16416, "name": "MuMu 1", "is_android_started": True},
                   "2": {"adb_port": 16448, "adb_host_ip": "192.168.1.5"},
                   "3": {"adb_port": "16480", "is_process_started": False}}
        self.assertEqual(parse_mumu_instances(payload), {"127.0.0.1:16416": "MuMu 1"})

    def test_game_display(self):
        dump = """Display #0 (activities from top to bottom):
    topResumedActivity=ActivityRecord{abc u0 com.android.launcher3/.Launcher t1}
Display #7 (activities from top to bottom):
    mResumedActivity: ActivityRecord{def u0 com.manjuu.promilia/.MainActivity t2}
Display #8 (activities from top to bottom):
    topResumedActivity=ActivityRecord{xyz u0 com.android.settings/.Settings t3}"""
        self.assertEqual(game_display_ids(dump), {7})

    def test_mumu_global_summary(self):
        dump = """Display #7 (activities from top to bottom):
    topResumedActivity=ActivityRecord{102680375 u0 com.manjuu.promilia/com.unity3d.player.UnityPlayerActivity t31}
Display #0 (activities from top to bottom):
      topResumedActivity=ActivityRecord{88096082 u0 app.lawnchair/.LawnchairLauncher t2}
Display #6 (activities from top to bottom):
Display #8 (activities from top to bottom):
  ResumedActivity: ActivityRecord{102680375 u0 com.manjuu.promilia/com.unity3d.player.UnityPlayerActivity t31}"""
        self.assertEqual(game_display_ids(dump), {7})

    def test_top_activity_precedes_resumed(self):
        dump = """Display #7 (activities from top to bottom):
    topResumedActivity=ActivityRecord{abc u0 com.android.settings/.Settings t3}
    mResumedActivity: ActivityRecord{def u0 com.manjuu.promilia/.MainActivity t2}"""
        self.assertEqual(game_display_ids(dump), set())

    def test_game_not_resumed(self):
        dump = """Display #7 (activities from top to bottom):
    Hist #0: ActivityRecord{def u0 com.manjuu.promilia/.MainActivity t2}
    topResumedActivity=ActivityRecord{abc u0 com.android.settings/.Settings t3}"""
        self.assertEqual(game_display_ids(dump), set())


if __name__ == "__main__":
    unittest.main()
