"""World backups with 7-Zip (preferred) or Python's zipfile (fallback)."""

from __future__ import annotations

import os
import re
import subprocess
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import mojang, sevenzip
from .config import Config

Log = Optional[Callable[[str], None]]

CONFIG_FILES = (
    "server.properties",
    "ops.json",
    "whitelist.json",
    "banned-players.json",
    "banned-ips.json",
)
SKIP = {"session.lock"}  # held open by a running server; useless in a backup
BACKUP_RE = re.compile(r".+_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(-\d+)?\.(zip|7z)$")


def backup_items(server_dir: Path) -> list[str]:
    """Relative paths (inside server_dir) that make up a backup."""
    level = mojang.level_name(server_dir)
    items = []
    for folder in (level, f"{level}_nether", f"{level}_the_end"):  # *_nether/_the_end: Bukkit layout
        if (server_dir / folder).is_dir():
            items.append(folder)
    if not items:
        return []
    items += [f for f in CONFIG_FILES if (server_dir / f).is_file()]
    return items


def choose_tool(cfg: Config) -> tuple[str, Path | None]:
    """Return (tool_name, executable) honouring cfg.backup_tool."""
    tools = cfg.tools_path
    want = cfg.backup_tool
    if want == "python":
        return "python", None
    if want in ("auto", "7zG", "7z"):
        prefer_gui = want in ("auto", "7zG")
        exe = sevenzip.find_executable(tools, prefer_gui=prefer_gui)
        if exe:
            return ("7zG" if exe.name.lower() == "7zg.exe" else "7z"), exe
    return "python", None


def create_backup(cfg: Config, log: Log = None, tool_override: str | None = None) -> Path | None:
    log = log or (lambda _msg: None)
    server_dir = cfg.server_path
    items = backup_items(server_dir)
    if not items:
        log("No world folder found, skipping backup.")
        return None

    cfg.backup_path.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    level = items[0]
    tool, exe = choose_tool(cfg) if tool_override is None else (tool_override, None)
    fmt = cfg.backup_format if tool != "python" else "zip"
    archive = (cfg.backup_path / f"{level}_{stamp}.{fmt}").resolve()
    n = 1
    while archive.exists() or archive.with_suffix(".zip").exists():  # two backups in the same second
        n += 1
        archive = (cfg.backup_path / f"{level}_{stamp}-{n}.{fmt}").resolve()

    log(f"Creating backup {archive.name} with {tool} ({', '.join(items)})...")
    if tool in ("7zG", "7z") and exe:
        ok = _backup_7zip(exe, archive, fmt, items, server_dir, log)
        if not ok:
            log("7-Zip failed, falling back to Python zip.")
            archive.unlink(missing_ok=True)
            archive = archive.with_suffix(".zip")
            _backup_python(archive, items, server_dir, log)
    else:
        _backup_python(archive, items, server_dir, log)

    size_mb = archive.stat().st_size / (1024 * 1024)
    log(f"Backup complete: {archive} ({size_mb:.1f} MB)")
    prune(cfg.backup_path, cfg.max_backups, log)
    return archive


def _backup_7zip(exe: Path, archive: Path, fmt: str, items: list[str], cwd: Path, log: Log) -> bool:
    cmd = [str(exe), "a", f"-t{fmt}", "-y", "-ssw", *[f"-xr!{s}" for s in SKIP], str(archive), *items]
    flags = {}
    if os.name == "nt" and exe.name.lower() != "7zg.exe":
        flags["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace", **flags)
    except OSError as exc:
        log(f"Could not run 7-Zip: {exc}")
        return False
    for line in (result.stdout + result.stderr).splitlines():
        line = line.strip()
        if line and ("WARNING" in line or "ERROR" in line or line.startswith("Everything is Ok")):
            log(f"  7-Zip: {line}")
    # 0 = OK, 1 = warning (e.g. a file was in use) -> archive still usable
    if result.returncode in (0, 1) and archive.is_file():
        return True
    log(f"7-Zip exited with code {result.returncode}")
    return False


def _backup_python(archive: Path, items: list[str], server_dir: Path, log: Log) -> None:
    tmp = archive.with_name(archive.name + ".part")
    skipped = 0
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in items:
            src = server_dir / item
            paths = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
            for path in paths:
                if path.name in SKIP:
                    continue
                try:
                    zf.write(path, path.relative_to(server_dir).as_posix())
                except (PermissionError, OSError) as exc:
                    skipped += 1
                    log(f"  skipped {path.name}: {exc}")
    os.replace(tmp, archive)
    if skipped:
        log(f"  {skipped} file(s) could not be read (in use?)")


def list_backups(backup_dir: Path) -> list[Path]:
    if not backup_dir.is_dir():
        return []
    files = [p for p in backup_dir.iterdir() if p.is_file() and BACKUP_RE.match(p.name)]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def prune(backup_dir: Path, keep: int, log: Log = None) -> list[Path]:
    """Delete the oldest backups beyond `keep` (0 keeps everything)."""
    if keep <= 0:
        return []
    removed = []
    for old in list_backups(backup_dir)[keep:]:
        try:
            old.unlink()
            removed.append(old)
            if log:
                log(f"Removed old backup {old.name}")
        except OSError:
            pass
    return removed
