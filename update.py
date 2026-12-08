"""Git source updates: GitHub first, CNB fallback, fast-forward only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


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
    if apply and git("status", "--porcelain").stdout.strip():
        raise RuntimeError("工作区存在本地修改，请先提交或暂存")
    for name, host in (("github", "github.com"), ("cnb", "cnb.cool")):
        url = config.get(name)
        if not url:
            print(f"{name}: 尚未配置")
            continue
        if not public_url(url, host):
            raise RuntimeError(f"{name}: 请使用无令牌的 HTTPS 仓库地址")
        try:
            result = git("-c", "credential.interactive=false", "fetch", "--no-tags",
                         url, f"refs/heads/{branch}", timeout=45, check=False)
        except subprocess.TimeoutExpired:
            print(f"{name}: 连接超时")
            continue
        if result.returncode:
            print(f"{name}: 获取失败")
            continue
        head = git("rev-parse", "HEAD").stdout.strip()
        remote = git("rev-parse", "FETCH_HEAD").stdout.strip()
        if head == remote:
            print(f"{name}: 已是当前版本 {head[:8]}")
            return
        if git("merge-base", "--is-ancestor", head, remote, check=False).returncode == 0:
            print(f"{name}: 发现更新 {head[:8]} -> {remote[:8]}")
            if apply:
                git("merge", "--ff-only", remote)
                print("更新完成，请重新启动")
            return
        if git("merge-base", "--is-ancestor", remote, head, check=False).returncode == 0:
            print(f"{name}: 镜像版本较旧，保留本地版本")
            return
        raise RuntimeError(f"{name}: 分支历史不一致，请手动检查")
    raise RuntimeError("更新源均不可用")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="快进应用更新")
    args = parser.parse_args()
    try:
        check_update(args.apply)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"{exc}\n")
