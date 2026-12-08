import unittest

from azurplan.nemu_ipc import instance_indices


class InstanceTests(unittest.TestCase):
    def test_explicit_index(self):
        payload = {"0": {"adb_port": 16384, "index": "0"},
                   "1": {"adb_port": 16416, "index": "1"}}
        self.assertEqual(instance_indices(payload, "127.0.0.1:16416"), {1})

    def test_key_index(self):
        self.assertEqual(instance_indices({"3": {"adb_port": 16416}}, "127.0.0.1:16416"), {3})

    def test_missing_index(self):
        self.assertEqual(instance_indices({"adb_port": 16416}, "127.0.0.1:16416"), set())

    def test_offline_and_nonlocal(self):
        self.assertEqual(instance_indices([
            {"index": 1, "adb_port": 16416, "is_android_started": False},
            {"index": 2, "adb_port": 16416, "adb_host_ip": "192.168.0.1"},
        ], "127.0.0.1:16416"), set())


if __name__ == "__main__":
    unittest.main()
