"""Loggfil, innstillinger og filstier for appen."""

import json
import logging
import logging.handlers
import os
import subprocess
import sys
from pathlib import Path

APP_DIR_NAME = "DesktopSoundBridge"

log = logging.getLogger(__name__)


def resource_path(relative_path):
    """Sti til filer som følger med appen, både fra kildekode og fra .exe."""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


def data_dir():
    """Mappe for logg og innstillinger.

    Windows: %APPDATA%\\DesktopSoundBridge
    macOS:   ~/Library/Application Support/DesktopSoundBridge
    Linux:   $XDG_CONFIG_HOME/DesktopSoundBridge (vanligvis ~/.config)
    """
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = base / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging():
    """Skriv logg til fil (roteres) og til konsollen hvis den finnes."""
    log_file = data_dir() / "desktop-sound-bridge.log"
    handlers = [logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    return log_file


def open_folder(path):
    """Åpne en mappe i filbehandleren."""
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


DEFAULT_SETTINGS = {"last_speaker": None, "volume": 20, "manual_ips": []}


def load_settings(path=None):
    path = Path(path) if path else data_dir() / "settings.json"
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        if isinstance(stored, dict):
            settings.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("Kunne ikke lese innstillinger (%s), bruker standardverdier", e)
    if not isinstance(settings.get("manual_ips"), list):
        settings["manual_ips"] = []
    try:
        settings["volume"] = max(0, min(100, int(settings["volume"])))
    except (TypeError, ValueError):
        settings["volume"] = DEFAULT_SETTINGS["volume"]
    return settings


def save_settings(settings, path=None):
    path = Path(path) if path else data_dir() / "settings.json"
    try:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        log.warning("Kunne ikke lagre innstillinger: %s", e)
