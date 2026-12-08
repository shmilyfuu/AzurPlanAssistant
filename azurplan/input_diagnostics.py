"""Collect Android input state for a manually classified click test."""
from datetime import datetime
import json
from pathlib import Path
import time

from .adb_input import run_adb


COMMANDS = (
    ("input", ("dumpsys", "input")),
    ("window", ("dumpsys", "window", "windows")),
    ("activity", ("dumpsys", "activity", "activities")),
)


def collect_input_state(folder, adb, serial, metadata, runner=run_adb):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    report = dict(metadata)
    report["started_at"] = datetime.now().isoformat(timespec="milliseconds")
    report["commands"] = {}
    for name, args in COMMANDS:
        start = time.monotonic()
        entry = {"started_at": datetime.now().isoformat(timespec="milliseconds"),
                 "command": ["-s", serial, "shell", *args]}
        try:
            output = runner(adb, "-s", serial, "shell", *args, timeout=8)
            if not output.strip():
                raise RuntimeError("ADB 返回空内容")
            (folder / f"{name}.txt").write_text(
                output.decode("utf-8", errors="replace"), encoding="utf-8")
            entry["ok"] = True
        except Exception as exc:
            entry.update(ok=False, error=str(exc))
        entry["elapsed_ms"] = round((time.monotonic()-start)*1000)
        report["commands"][name] = entry
    report["finished_at"] = datetime.now().isoformat(timespec="milliseconds")
    (folder / "state.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return sum(entry["ok"] for entry in report["commands"].values()), len(COMMANDS)
