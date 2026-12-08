"""Discover local MuMu instances and identify the game's Android display."""
import json
import logging
from pathlib import Path
import re
import subprocess

import psutil

from .adb_input import connect_device, run_adb


GAME_PACKAGES = frozenset({
    "com.manjuu.promilia", "com.jimi.azurpromilia", "com.yostar.azurpromiliajp",
})


def parse_mumu_instances(payload):
    result = {}

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if "adb_port" in value:
                host = value.get("adb_host_ip") or "127.0.0.1"
                try:
                    port = int(value["adb_port"])
                except (ValueError, TypeError):
                    return
                if (host in ("127.0.0.1", "localhost") and 1 <= port <= 65535
                        and value.get("is_android_started") is not False
                        and value.get("is_process_started") is not False):
                    serial = f"127.0.0.1:{port}"
                    result[serial] = str(value.get("name") or serial)
                return
            for item in value.values():
                visit(item)

    visit(payload)
    return result


def find_mumu_managers():
    candidates = set()
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            name = proc.info.get("name") or ""
            exe = proc.info.get("exe")
            if "mumu" not in name.lower() or not exe:
                continue
            path = Path(exe)
            for parent in list(path.parents)[:4]:
                for relative in ("MuMuManager.exe", "nx_main/MuMuManager.exe",
                                 "shell/MuMuManager.exe"):
                    candidate = parent / relative
                    if candidate.is_file():
                        candidates.add(candidate)
        except (OSError, psutil.Error):
            continue
    return sorted(candidates, key=lambda path: str(path).lower())


def discover_addresses(adb):
    addresses = {}
    for manager in find_mumu_managers():
        try:
            result = subprocess.run(
                [str(manager), "info", "--vmindex", "all"],
                cwd=manager.parent, capture_output=True, timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:
                raise RuntimeError(f"退出代码 {result.returncode}")
            for encoding in ("utf-8-sig", "gb18030", "utf-16"):
                try:
                    payload = json.loads(result.stdout.decode(encoding))
                    break
                except (UnicodeError, ValueError):
                    continue
            else:
                raise RuntimeError("无法解析实例 JSON")
            addresses.update(parse_mumu_instances(payload))
            logging.info("MuMu 实例发现：%s | %s", manager, addresses)
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
            logging.warning("MuMu 实例查询失败：%s | %s", manager, exc)
    if addresses:
        return addresses
    # The local ADB server may already know a TCP device even if the manager
    # cannot be found. Exclude USB devices and emulator aliases.
    output = run_adb(adb, "devices").decode("utf-8", errors="replace")
    for line in output.splitlines():
        match = re.fullmatch(r"(?:127\.0\.0\.1|localhost):(\d+)\s+device\s*", line)
        if match and 1 <= int(match.group(1)) <= 65535:
            serial = f"127.0.0.1:{int(match.group(1))}"
            addresses[serial] = serial
    return addresses


def game_display_ids(activity_dump):
    """Return displays whose resumed activity belongs to the game."""
    display = None
    result = set()
    for line in activity_dump.splitlines():
        header = re.match(r"\s*Display\s+#(\d+)\b", line)
        if header:
            display = int(header.group(1))
            continue
        if display is None:
            continue
        if not re.search(r"\b(?:topResumedActivity|mResumedActivity|ResumedActivity)\s*[:=]", line):
            continue
        package = re.search(r"\b([A-Za-z][A-Za-z0-9_.]*)/[A-Za-z0-9_.$]+", line)
        if package and package.group(1).lower() in GAME_PACKAGES:
            result.add(display)
    return result


def query_game_displays(adb, serial):
    raw = run_adb(adb, "-s", serial, "shell", "dumpsys", "activity", "activities")
    return game_display_ids(raw.decode("utf-8", errors="replace"))


def discover_devices(adb, remembered=""):
    addresses = discover_addresses(adb)
    if not addresses and remembered:
        addresses[remembered] = remembered
    devices = []
    for address, name in addresses.items():
        try:
            serial = connect_device(adb, address)
        except RuntimeError as exc:
            logging.warning("ADB 候选设备不可用：%s | %s", address, exc)
            continue
        try:
            game = query_game_displays(adb, serial)
        except RuntimeError as exc:
            logging.warning("游戏显示器查询失败：%s | %s", serial, exc)
            game = set()
        devices.append((serial, name, game))
    return devices
