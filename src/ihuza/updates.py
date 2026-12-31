"""Loads the newest data update in the running app.

The daily GitHub job (update-data.yml) publishes a new model, tender list and evidence as a
GitHub release and points `manifest.json` in the release `data-latest` at it. The app reads
that small file at start and every few hours, downloads a newer version once, checks size
and SHA-256 of every file, and uses it. If anything fails, the app keeps the version it has;
the files committed in src/artifacts/ always work as the last resort.

IHUZA_UPDATES=0 turns this off. It is also off when IHUZA_DB or IHUZA_ARTIFACTS is set.
IHUZA_UPDATES_URL replaces the manifest address (e.g. for a fork).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "src" / "data" / "runtime" / "releases"
REPO_RELEASES = "https://github.com/nbrancal/ihuza_ai/releases/download/"
MANIFEST_URL = REPO_RELEASES + "data-latest/manifest.json"
SCHEMA = 1        # raise it when the code can no longer read older files (and the reverse)
CHECK_HOURS = 6
MODEL_FILES = ("ihuza_model.joblib", "blend.joblib", "evidence.joblib", "metadata.json",
               "products.json")
FILES = (*MODEL_FILES, "ihuza.db")
log = logging.getLogger("ihuza.updates")


def enabled() -> bool:
    return (os.environ.get("IHUZA_UPDATES", "1") != "0"
            and not os.environ.get("IHUZA_DB") and not os.environ.get("IHUZA_ARTIFACTS"))


def read_manifest(folder: Path) -> dict:
    try:
        return json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def usable(m: dict) -> bool:
    """Only this app's format, a plain version name, and files from the expected address:
    model files can run code when loaded, so they must come from our own releases."""
    home = os.environ.get("IHUZA_UPDATES_URL", MANIFEST_URL).rsplit("/", 2)[0] + "/"
    return (m.get("schema") == SCHEMA and set(FILES) <= set(m.get("files", {}))
            and bool(re.fullmatch(r"\d{8}-\d{4}", str(m.get("version"))))
            and str(m.get("base_url", "")).lower().startswith(home.lower()))


def _sound(folder: Path, m: dict) -> bool:
    for name in FILES:
        path, want = folder / name, m["files"][name]
        if not path.exists() or path.stat().st_size != want["size"]:
            return False
        if hashlib.sha256(path.read_bytes()).hexdigest() != want["sha256"]:
            return False
    return True


def saved() -> Path | None:
    """Newest complete version already on this machine."""
    for folder in sorted(STORE.glob("*-*"), reverse=True):
        m = read_manifest(folder)
        if usable(m) and _sound(folder, m):
            return folder
    return None


def latest(have: str | None = None) -> Path | None:
    """Folder of the newest version, downloading it if needed. None = nothing newer than
    `have`, or not reachable. Never raises."""
    import requests
    try:
        r = requests.get(os.environ.get("IHUZA_UPDATES_URL", MANIFEST_URL), timeout=10)
        r.raise_for_status()
        m = r.json()
        if not usable(m):
            log.warning("update ignored: not a version this app can use")
            return None
        if m["version"] == have:
            return None
        folder = STORE / m["version"]
        if usable(read_manifest(folder)) and _sound(folder, m):
            return folder
        tmp = STORE / f".{m['version']}.part"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for name in FILES:
            with requests.get(m["base_url"].rstrip("/") + "/" + name, stream=True,
                              timeout=(10, 120)) as r, open(tmp / name, "wb") as f:
                r.raise_for_status()
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        if not _sound(tmp, m):
            shutil.rmtree(tmp, ignore_errors=True)
            log.warning("update %s ignored: a file did not match its checksum", m["version"])
            return None
        (tmp / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        shutil.rmtree(folder, ignore_errors=True)
        tmp.rename(folder)
        others = [p for p in STORE.glob("[0-9]*-*") if p != folder]
        for old in sorted(others, reverse=True)[1:]:                   # keep two versions
            shutil.rmtree(old, ignore_errors=True)
        return folder
    except Exception as e:  # noqa: BLE001  the app must keep working whatever happens here
        log.warning("update check failed: %s", e)
        return None
