"""Start and supervise the integrated multimodal homework-grader.

The question bank owns the teacher-facing workflow.  When a teacher uploads an
exam paper, the grading service should be available without asking them to
open another terminal.  This module resolves the bundled homework-grader
(checkout root or a sibling installation for development), starts its Flask
backend lazily, waits for ``/api/health`` and keeps the process handle for a
clean shutdown.
"""

from __future__ import annotations

import atexit
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from mathbank.paths import PROJECT_ROOT, SYSTEM_GENERATED_DIR

DEFAULT_BASE_URL = ""
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
LOG_FILE = SYSTEM_GENERATED_DIR / "homework_grader.log"
PID_FILE = SYSTEM_GENERATED_DIR / "homework_grader.pid.json"

_LOCK = threading.RLock()
_PROCESS: subprocess.Popen | None = None
_LOG_HANDLE = None


class GraderStartError(RuntimeError):
    """Raised when the grading service cannot be started or reached."""


def _truthy(value: str | None, default: bool = True) -> bool:
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() not in {"0", "false", "no", "off", "disabled"}


def base_url() -> str:
    return (os.getenv("HOMEWORK_GRADER_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL).rstrip("/")


def _parsed_base() -> tuple[str, int]:
    parsed = urlparse(base_url())
    host = (parsed.hostname or "127.0.0.1").lower()
    try:
        port = int(parsed.port or 5000)
    except (TypeError, ValueError):
        port = 5000
    return host, port


def is_local_service() -> bool:
    return _parsed_base()[0] in LOCAL_HOSTS


def _start_timeout() -> int:
    try:
        return max(5, int(os.getenv("HOMEWORK_GRADER_START_TIMEOUT", "60")))
    except (TypeError, ValueError):
        return 60


def check_health(timeout: float = 2.0) -> dict:
    """Return a normalized health record; never raise for a down service."""

    url = base_url()
    if not url:
        return {"available": False, "base_url": "", "detail": "请先配置可选批改服务"}
    try:
        response = requests.get(f"{url}/api/health", timeout=timeout)
        if response.status_code != 200:
            return {"available": False, "base_url": url, "detail": f"HTTP {response.status_code}"}
        data = response.json()
        if not isinstance(data, dict) or data.get("service") != "homework-grader":
            return {
                "available": False,
                "base_url": url,
                "detail": "该端口上的服务不是作业批改模块",
                "occupied": True,
            }
        return {"available": True, "base_url": url, "detail": data}
    except Exception as exc:
        return {"available": False, "base_url": url, "detail": str(exc)}


def resolve_home() -> Path | None:
    """Find the sibling homework-grader checkout (or an explicit override)."""

    candidates: list[Path] = []
    configured = (os.getenv("HOMEWORK_GRADER_HOME") or "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.extend(
        [
            PROJECT_ROOT / "homework-grader-master",
        ]
    )
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if (resolved / "backend" / "app.py").is_file():
            return resolved
    return None


def resolve_python(home: Path) -> Path:
    configured = (os.getenv("HOMEWORK_GRADER_PYTHON") or "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return candidate.absolute()
    if os.name == "nt":
        candidate = home / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = home / ".venv" / "bin" / "python"
    if candidate.is_file():
        return candidate.absolute()
    return Path(sys.executable)


def _log_tail(max_lines: int = 30, max_chars: int = 3000) -> str:
    try:
        if not LOG_FILE.is_file():
            return ""
        text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
        tail = "\n".join(text.splitlines()[-max_lines:])
        return tail[-max_chars:]
    except OSError:
        return ""


def _rotate_log() -> None:
    try:
        if LOG_FILE.is_file() and LOG_FILE.stat().st_size > 5 * 1024 * 1024:
            backup = LOG_FILE.with_suffix(".log.1")
            backup.unlink(missing_ok=True)
            LOG_FILE.replace(backup)
    except OSError:
        pass


def _write_pid_record(process: subprocess.Popen, home: Path, port: int) -> None:
    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(
            json.dumps(
                {
                    "pid": int(process.pid or 0),
                    "base_url": base_url(),
                    "home": str(home),
                    "port": port,
                    "started_at": int(time.time()),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def _clear_pid_record() -> None:
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _wait_until_healthy(timeout: int, process: subprocess.Popen | None = None) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        health = check_health(timeout=1.5)
        if health.get("available"):
            return health
        if process is not None and process.poll() is not None:
            return None
        time.sleep(0.4)
    return None


def _spawn(home: Path) -> tuple[subprocess.Popen, int]:
    global _PROCESS, _LOG_HANDLE

    python = resolve_python(home)
    app_path = home / "backend" / "app.py"
    if not app_path.is_file():
        raise GraderStartError(f"找不到批改模块入口：{app_path}")
    _, port = _parsed_base()

    _rotate_log()
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    _LOG_HANDLE = open(LOG_FILE, "ab", buffering=0)

    env = os.environ.copy()
    env["PORT"] = str(port)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["HOMEWORK_GRADER_MANAGED"] = "1"

    kwargs = {
        "cwd": str(home / "backend"),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": _LOG_HANDLE,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True

    print(f"[作业批改] 正在启动批改模块：{python} {app_path} (端口 {port})", flush=True)
    try:
        process = subprocess.Popen([str(python), str(app_path)], **kwargs)
    except Exception as exc:
        try:
            _LOG_HANDLE.close()
        except Exception:
            pass
        _LOG_HANDLE = None
        raise GraderStartError(
            f"无法启动批改模块：{type(exc).__name__}: {exc}。日志：{LOG_FILE}"
        ) from exc
    _PROCESS = process
    _write_pid_record(process, home, port)
    atexit.register(shutdown_managed_grader)
    return process, port


def ensure_grader_running(*, timeout: int | None = None) -> dict:
    """Return a running grader, starting the local Flask backend if needed."""

    global _PROCESS

    health = check_health()
    if health.get("available"):
        return {**health, "started": False, "managed": _PROCESS is not None}

    if not _truthy(os.getenv("HOMEWORK_GRADER_AUTOSTART"), default=False):
        raise GraderStartError(
            "作业批改模块未启动，且已配置 HOMEWORK_GRADER_AUTOSTART=0。"
            "请手动启动批改模块后重试。"
        )

    if not is_local_service():
        raise GraderStartError(
            f"远程作业批改模块不可用（{base_url()}）：{health.get('detail') or '健康检查失败'}"
        )

    with _LOCK:
        health = check_health()
        if health.get("available"):
            return {**health, "started": False, "managed": _PROCESS is not None}

        if health.get("occupied"):
            raise GraderStartError(
                f"端口 {_parsed_base()[1]} 已被其他程序占用，无法启动作业批改模块。"
                "请释放端口后点击“重新分析”。"
            )

        home = resolve_home()
        if home is None:
            raise GraderStartError(
                "找不到作业批改模块目录。请设置 HOMEWORK_GRADER_HOME 指向 "
                "homework-grader-master 目录，或手动启动批改模块。"
            )

        process, port = _spawn(home)
        started_health = _wait_until_healthy(timeout or _start_timeout(), process)
        if started_health:
            return {
                **started_health,
                "started": True,
                "managed": True,
                "pid": process.pid,
                "port": port,
                "log_path": str(LOG_FILE),
            }

        _terminate_process_tree(process)
        _clear_pid_record()
        tail = _log_tail()
        raise GraderStartError(
            f"批改模块启动失败（端口 {port}）。日志：{LOG_FILE}"
            + (f"\n{tail}" if tail else "")
        )


def grader_status() -> dict:
    """Describe the current service without starting it."""

    health = check_health()
    home = resolve_home()
    return {
        "available": bool(health.get("available")),
        "base_url": base_url(),
        "managed": _PROCESS is not None and _PROCESS.poll() is None,
        "pid": int(_PROCESS.pid or 0) if _PROCESS is not None and _PROCESS.poll() is None else 0,
        "autostart": _truthy(os.getenv("HOMEWORK_GRADER_AUTOSTART"), default=False),
        "home": str(home) if home else "",
        "log_path": str(LOG_FILE),
        "detail": health,
    }


def _terminate_process_tree(process: subprocess.Popen) -> None:
    """Stop the venv launcher and the real Python child on Windows."""
    try:
        if process.poll() is not None:
            return
    except Exception:
        return

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            try:
                process.terminate()
            except Exception:
                pass
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except Exception:
            try:
                process.terminate()
            except Exception:
                pass
    try:
        process.wait(timeout=5)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def shutdown_managed_grader() -> None:
    """Terminate only the grader process started by this question-bank run."""

    global _PROCESS, _LOG_HANDLE
    with _LOCK:
        process = _PROCESS
        _PROCESS = None
        if process is not None:
            _terminate_process_tree(process)
        if _LOG_HANDLE is not None:
            try:
                _LOG_HANDLE.close()
            except Exception:
                pass
            _LOG_HANDLE = None
        _clear_pid_record()

