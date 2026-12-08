"""Local ADB connection preferences."""
import json
import os
from pathlib import Path
import tempfile

SETTINGS_PATH = Path(__file__).resolve().parents[1] / "settings.local.json"


def load_settings(path=SETTINGS_PATH):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("本地设置应为 JSON 对象")
    return data


def save_settings(data, path=SETTINGS_PATH):
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def choose_display(displays, remembered):
    if not displays:
        raise ValueError("没有可用显示器")
    if isinstance(remembered, dict):
        for i, display in enumerate(displays):
            if display.physical_id == remembered.get("physical_id"):
                return i
        matches = [i for i, display in enumerate(displays)
                   if display.name == remembered.get("name")]
        if len(matches) == 1:
            return matches[0]
    return next((i for i, display in enumerate(displays)
                 if display.logical_id == 0), 0)
