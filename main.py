import ctypes
from pathlib import Path
import subprocess
import sys
from ctypes import wintypes

ROOT = Path(__file__).resolve().parent
ELEVATED_FLAG = "--uac-relaunch"


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def launch_elevated():
    shell_execute = ctypes.windll.shell32.ShellExecuteW
    shell_execute.argtypes = [
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
    ]
    shell_execute.restype = ctypes.c_void_p
    parameters = subprocess.list2cmdline([
        str(Path(__file__).resolve()), ELEVATED_FLAG, *sys.argv[1:]
    ])
    result = shell_execute(None, "runas", sys.executable, parameters, str(ROOT), 1)
    if not result or result <= 32:
        print(f"Administrator launch failed or cancelled (ShellExecute: {result or 0}).", file=sys.stderr)
        return 1
    return 0


def run():
    if not is_admin():
        if ELEVATED_FLAG in sys.argv[1:]:
            print("Administrator authorization is required.", file=sys.stderr)
            return 1
        return launch_elevated()
    sys.argv[:] = [arg for arg in sys.argv if arg != ELEVATED_FLAG]
    from azurplan.windows import enable_dpi_awareness
    enable_dpi_awareness()
    from azurplan.app import main
    return main()


if __name__ == "__main__":
    raise SystemExit(run())
