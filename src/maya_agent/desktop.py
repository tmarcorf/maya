from __future__ import annotations

import contextlib
import logging
import os
import shutil
import signal
import site
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import webview
from dotenv import load_dotenv
from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from .config import PROJECT_ROOT, AppSettings, load_settings
from .ui_server import livekit_http_url

logger = logging.getLogger("maya.desktop")

LOG_DIR = Path.home() / ".cache" / "maya"
LOG_FILE = LOG_DIR / "desktop.log"
ICON_PATH = PROJECT_ROOT / "packaging" / "maya.svg"


def http_ready(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 500
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def wait_for(url: str, timeout: float, interval: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if http_ready(url):
            return True
        time.sleep(interval)
    return False


def docker_daemon_ready(docker: str) -> bool:
    try:
        result = subprocess.run(
            [docker, "info"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def wait_for_docker(docker: str, timeout: float = 120.0, interval: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if docker_daemon_ready(docker):
            return True
        time.sleep(interval)
    return False


def start_docker_desktop(docker: str) -> None:
    logger.info("Docker daemon is down; starting Docker Desktop")

    try:
        result = subprocess.run(
            [docker, "desktop", "start"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
        if result.returncode == 0:
            return
        logger.warning("docker desktop start returned %s", result.returncode)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("docker desktop start failed: %s", exc)

    systemctl = shutil.which("systemctl")
    if systemctl is not None:
        try:
            result = subprocess.run(
                [systemctl, "--user", "start", "docker-desktop"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("systemctl docker-desktop start failed: %s", exc)
        else:
            if result.returncode == 0:
                return
            logger.warning(
                "systemctl docker-desktop start returned %s", result.returncode
            )

    desktop_bin = Path("/opt/docker-desktop/bin/docker-desktop")
    if desktop_bin.is_file():
        try:
            subprocess.Popen(
                [str(desktop_bin)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return
        except OSError as exc:
            logger.warning("failed to launch Docker Desktop binary: %s", exc)


def ensure_livekit(settings: AppSettings) -> bool:
    url = f"{livekit_http_url(settings.livekit.url).rstrip('/')}/"
    if http_ready(url):
        return True

    docker = shutil.which("docker")
    if docker is None:
        raise RuntimeError(
            "O LiveKit não está rodando e o Docker não foi encontrado. "
            "Inicie o LiveKit e tente novamente."
        )

    if not docker_daemon_ready(docker):
        start_docker_desktop(docker)
        if not wait_for_docker(docker):
            raise RuntimeError(
                "Não consegui iniciar o Docker Desktop automaticamente. "
                "Abra o Docker Desktop e tente novamente."
            )

    logger.info("starting LiveKit with docker compose")
    try:
        compose = subprocess.run(
            [docker, "compose", "up", "-d"],
            cwd=PROJECT_ROOT,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("docker compose up failed: %s", exc)
        compose = None
    if compose is not None and compose.returncode != 0:
        logger.warning(
            "docker compose up returned %s: %s",
            compose.returncode,
            (compose.stderr or compose.stdout or "").strip()[:1000],
        )
    return wait_for(url, timeout=90.0)


def prepare_cuda_env() -> None:
    paths: list[str] = []
    for site_dir in site.getsitepackages():
        nvidia = Path(site_dir) / "nvidia"
        if not nvidia.is_dir():
            continue
        paths.extend(str(path) for path in nvidia.glob("*/lib") if path.is_dir())
    if paths:
        current = os.environ.get("LD_LIBRARY_PATH", "")
        os.environ["LD_LIBRARY_PATH"] = ":".join(filter(None, [*paths, current]))


def ensure_frontend() -> None:
    dist = PROJECT_ROOT / "frontend" / "dist" / "index.html"
    if dist.is_file():
        return
    npm = shutil.which("npm")
    if npm is None:
        raise RuntimeError(
            "O frontend não foi compilado e o npm não foi encontrado. "
            "Rode `cd frontend && npm install && npm run build`."
        )
    frontend = PROJECT_ROOT / "frontend"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("building the frontend")
    with LOG_FILE.open("a", buffering=1) as log:
        if not (frontend / "node_modules").is_dir():
            subprocess.run(
                [npm, "install"],
                cwd=frontend,
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        subprocess.run(
            [npm, "run", "build"],
            cwd=frontend,
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def start_services(
    settings: AppSettings,
) -> tuple[list[subprocess.Popen[bytes]] | None, object | None]:
    ui_url = f"http://127.0.0.1:{settings.ui.port}/api/health"
    if http_ready(ui_url):
        logger.info("reusing an existing Maya UI server")
        return None, None

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_FILE.open("a", buffering=1)
    logger.info("starting Maya services; logs at %s", LOG_FILE)
    env = os.environ.copy()
    processes = [
        subprocess.Popen(
            [sys.executable, "-m", "maya_agent.ui_server"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ),
        subprocess.Popen(
            [sys.executable, "-m", "maya_agent", "dev"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ),
    ]
    return processes, log


def stop_services(
    processes: list[subprocess.Popen[bytes]] | None,
    log: object | None,
) -> None:
    if processes:
        logger.info("stopping Maya services")
        for process in processes:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    if log is not None:
        log.close()


class DesktopClipboard(QObject):
    set_text_signal = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.set_text_signal.connect(self._set_text)

    @pyqtSlot(str)
    def _set_text(self, text: str) -> None:
        try:
            from PyQt6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is None:
                return
            clipboard = app.clipboard()
            if clipboard is not None:
                clipboard.setText(text)
        except Exception:
            logger.debug("desktop clipboard failed", exc_info=True)


class DesktopApi:
    def __init__(self) -> None:
        self._clipboard = DesktopClipboard()

    def copy_text(self, text: str) -> bool:
        try:
            self._clipboard.set_text_signal.emit(str(text))
            return True
        except Exception:
            logger.debug("desktop clipboard dispatch failed", exc_info=True)
            return False


def error_window(message: str) -> None:
    body = (
        message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )
    webview.create_window(
        "Maya",
        html=(
            "<!doctype html><meta charset='utf-8'>"
            "<body style='margin:0;background:#070a10;color:#e5edf7;"
            "font-family:system-ui,sans-serif;display:grid;place-items:center;height:100vh'>"
            "<div style='max-width:560px;padding:32px;border:1px solid #263247;"
            "border-radius:20px;background:#0c111b'>"
            "<h1 style='margin:0 0 12px;font-size:22px'>Maya não iniciou</h1>"
            f"<p style='color:#8b9bb4;line-height:1.55'>{body}</p>"
            "</div></body>"
        ),
        width=720,
        height=460,
        background_color="#070a10",
        text_select=True,
    )
    webview.start(gui="qt", icon=str(ICON_PATH) if ICON_PATH.is_file() else None)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    load_dotenv(PROJECT_ROOT / ".env")

    try:
        settings = load_settings(os.environ)
    except Exception as exc:
        logger.exception("invalid Maya settings")
        error_window(f"Configuração inválida: {exc}")
        return

    prepare_cuda_env()
    processes: list[subprocess.Popen[bytes]] | None = None
    log: object | None = None
    try:
        if not ensure_livekit(settings):
            raise RuntimeError(
                "O LiveKit não respondeu. Verifique o Docker Desktop e tente novamente."
            )
        ensure_frontend()
        processes, log = start_services(settings)
        ui_url = f"http://127.0.0.1:{settings.ui.port}"
        if not wait_for(f"{ui_url}/api/health", timeout=120.0):
            raise RuntimeError(
                f"O servidor da UI não iniciou. Veja o log em {LOG_FILE}."
            )
        webview.create_window(
            "Maya",
            ui_url,
            js_api=DesktopApi(),
            width=1280,
            height=860,
            min_size=(640, 360),
            background_color="#070a10",
            text_select=True,
        )
        webview.start(
            gui="qt",
            icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
        )
    except Exception as exc:
        logger.exception("Maya desktop failed")
        error_window(str(exc))
    finally:
        stop_services(processes, log)


if __name__ == "__main__":
    main()
