"""Private ADB server owned by the current application connection."""
import logging
import socket
import subprocess
from threading import Lock
import time

import psutil
import win32api
import win32job
import win32con


def free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop_process(process):
    if process.poll() is None:
        try:
            process.terminate()
        except OSError:
            if process.poll() is None:
                raise
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


class AdbServer:
    def __init__(self, executable):
        self.executable = str(executable)
        self.port = free_loopback_port()
        self.socket_spec = f"tcp:127.0.0.1:{self.port}"
        self.lock = Lock()
        self.closed = False
        self.clients = set()
        self.server = None
        self.job = None
        try:
            self.job = win32job.CreateJobObject(None, None)
            info = win32job.QueryInformationJobObject(
                self.job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(
                self.job, win32job.JobObjectExtendedLimitInformation, info)
            self.server = self._spawn(
                [self.executable, "-L", self.socket_spec, "server", "nodaemon"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._wait_ready()
        except Exception:
            self.close()
            raise
        logging.info("独立 ADB 服务启动：PID=%s | %s", self.server.pid, self.socket_spec)

    def __str__(self):
        return self.executable

    def _spawn(self, args, **kwargs):
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)
        try:
            handle = win32api.OpenProcess(
                win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid)
            try:
                win32job.AssignProcessToJobObject(self.job, handle)
            finally:
                handle.Close()
        except Exception:
            # Short-lived clients may finish before the job assignment.
            if process.poll() is None:
                stop_process(process)
                raise
        return process

    def _wait_ready(self):
        deadline = time.monotonic() + 5
        owner = psutil.Process(self.server.pid)
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                raise RuntimeError(f"独立 ADB 服务启动失败：退出码={self.server.returncode}")
            try:
                if any(conn.status == psutil.CONN_LISTEN
                       and conn.laddr.port == self.port
                       for conn in owner.net_connections(kind="tcp")):
                    return
            except psutil.NoSuchProcess:
                break
            time.sleep(0.05)
        raise RuntimeError("独立 ADB 服务启动超时")

    def run(self, *args, timeout=8, include_stderr=False):
        with self.lock:
            if self.closed or self.server is None or self.server.poll() is not None:
                raise RuntimeError("独立 ADB 服务已关闭，请重新连接")
            process = self._spawn(
                [self.executable, "-L", self.socket_spec, *args],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.clients.add(process)
        try:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                stop_process(process)
                process.communicate()
                raise RuntimeError(f"ADB 命令超时：{args[0]}") from exc
            if process.returncode:
                message = (stderr or stdout).decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"ADB 执行失败：{message or process.returncode}")
            return (stdout, stderr) if include_stderr else stdout
        finally:
            with self.lock:
                self.clients.discard(process)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            clients = tuple(self.clients)
            server = self.server
            job, self.job = self.job, None
        try:
            # No new commands may start after closed is set. Stop clients before
            # the server so they cannot restart it during normal shutdown.
            for client in clients:
                try:
                    stop_process(client)
                except Exception:
                    logging.exception("ADB 客户端结束失败")
            if server is not None:
                try:
                    stop_process(server)
                except Exception:
                    logging.exception("ADB 服务结束失败")
        finally:
            if job is not None:
                job.Close()
        if server is not None:
            try:
                server.wait(timeout=2)
                logging.info("独立 ADB 服务已结束：PID=%s | %s", server.pid, self.socket_spec)
            except subprocess.TimeoutExpired:
                logging.error("独立 ADB 服务未退出：PID=%s", server.pid)
