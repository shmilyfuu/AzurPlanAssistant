import json
from pathlib import Path
import tempfile
import unittest

from azurplan.input_diagnostics import collect_input_state


class InputDiagnosticsTests(unittest.TestCase):
    def test_partial_failure_preserves_other_dumps(self):
        calls = []

        def runner(adb, *args, timeout):
            calls.append(args)
            if args[-1] == "windows":
                raise RuntimeError("test timeout")
            return b"diagnostic output"

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            result = collect_input_state(folder, "adb.exe", "127.0.0.1:16416",
                                         {"result": "失败", "input_mode": "ipc"}, runner)
            self.assertEqual(result, (2, 3))
            self.assertEqual(calls[0], ("-s", "127.0.0.1:16416", "shell", "dumpsys", "input"))
            self.assertTrue((folder / "input.txt").exists())
            self.assertTrue((folder / "activity.txt").exists())
            self.assertFalse((folder / "window.txt").exists())
            report = json.loads((folder / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(report["input_mode"], "ipc")
            self.assertFalse(report["commands"]["window"]["ok"])
            self.assertEqual(report["commands"]["window"]["error"], "test timeout")


if __name__ == "__main__":
    unittest.main()
