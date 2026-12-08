"""Git source updates: GitHub first, CNB fallback, fast-forward only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


def console_print(message, stream=None):
    stream = sys.stdout if stream is None else stream
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes
        try:
            handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
            mode = wintypes.DWORD()
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
                line = str(message) + "\r\n"
                count = wintypes.DWORD()
                length = len(line.encode("utf-16-le")) // 2
                if kernel.WriteConsoleW(handle, ctypes.c_wchar_p(line), length,
                                        ctypes.byref(count), None):
                    return
        except (OSError, ValueError, AttributeError):
            pass
    print(message, file=stream)


def git(*args, timeout=60, check=True):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    result = subprocess.run(["git", *args], cwd=ROOT, env=env,
                            text=True, capture_output=True, timeout=timeout,
                            encoding="utf-8", errors="replace")
    if check and result.returncode:
        raise RuntimeError(f"git {args[0]} 失败（{result.returncode}）")
    return result


def sources():
    config = json.loads((ROOT / "update.sources.json").read_text(encoding="utf-8"))
    local = ROOT / "update.local.json"
    if local.exists():
        config.update(json.loads(local.read_text(encoding="utf-8")))
    if os.environ.get("AZURPLAN_CNB_URL"):
        config["cnb"] = os.environ["AZURPLAN_CNB_URL"]
    return config


def public_url(url, host):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname == host and not (
        p.username or p.password or p.query or p.fragment
    )


def check_update(apply=False):
    config = sources()
    branch = config["branch"]
    if git("branch", "--show-current").stdout.strip() != branch:
        raise RuntimeError(f"请切换到 {branch} 分支")
    if apply and git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise RuntimeError("工作区存在本地修改，请先提交或暂存")
    for name, host in (("github", "github.com"), ("cnb", "cnb.cool")):
        url = config.get(name)
        if not url:
            console_print(f"{name}: 尚未配置")
            continue
        if not public_url(url, host):
            raise RuntimeError(f"{name}: 请使用无令牌的 HTTPS 仓库地址")
        try:
            result = git("-c", "credential.interactive=false", "fetch", "--no-tags",
                         url, f"refs/heads/{branch}", timeout=45, check=False)
        except subprocess.TimeoutExpired:
            console_print(f"{name}: 连接超时")
            continue
        if result.returncode:
            console_print(f"{name}: 获取失败")
            continue
        head = git("rev-parse", "HEAD").stdout.strip()
        remote = git("rev-parse", "FETCH_HEAD").stdout.strip()
        if head == remote:
            console_print(f"{name}: 已是当前版本 {head[:8]}")
            return
        if git("merge-base", "--is-ancestor", head, remote, check=False).returncode == 0:
            console_print(f"{name}: 发现更新 {head[:8]} -> {remote[:8]}")
            if apply:
                git("merge", "--ff-only", "--no-overwrite-ignore", remote)
                console_print("更新完成，请重新启动")
            return
        if git("merge-base", "--is-ancestor", remote, head, check=False).returncode == 0:
            console_print(f"{name}: 镜像版本较旧，保留本地版本")
            return
        raise RuntimeError(f"{name}: 分支历史不一致，请手动检查")
    raise RuntimeError("更新源均不可用")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="快进应用更新")
    args = parser.parse_args()
    try:
        check_update(args.apply)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        console_print(str(exc), sys.stderr)
        raise SystemExit(1)
