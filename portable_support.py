"""Cross-platform paths and frozen TLS resources; no credentials on disk."""
from __future__ import annotations
import os, ssl, subprocess, sys
from pathlib import Path

VERSION = "2.2.0"
ROOT = Path(__file__).resolve().parent

def settings_path(platform=None, home=None, localappdata=None):
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        base = localappdata or os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(base) / "ZadarmaArchive" / "settings.json"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "ZadarmaArchive" / "settings.json"
    return home / ".config" / "ZadarmaArchive" / "settings.json"

def open_directory(path):
    path = Path(path).expanduser().resolve()
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])

def tls_context(frozen=None, resource_root=None):
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:
        # CA bundle shipped from the pinned certifi distribution. Portable macOS
        # binaries cannot assume a Python installation or its certificate symlink.
        root = ROOT if resource_root is None else Path(resource_root)
        return ssl.create_default_context(cafile=str(root / "cacert.pem"))
    return ssl.create_default_context()

FONT = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
FONT_BOLD = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI Semibold"
