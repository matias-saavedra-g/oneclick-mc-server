"""Download the latest official 7-Zip build instead of shipping a binary.

Source: Igor Pavlov's official releases (https://www.7-zip.org/download.html),
hosted at https://github.com/ip7z/7zip/releases.

* Windows: downloads `7zr.exe` (standalone extractor) and the official
  installer `7zXXYY-<arch>.exe`, then unpacks only `7zG.exe`, `7z.exe` and
  `7z.dll` from it. Nothing is installed system-wide and no admin rights are
  needed. 7zG.exe/7z.exe need 7z.dll next to them to work.
* Linux / macOS: downloads `7zXXYY-linux-<arch>.tar.xz` / `7zXXYY-mac.tar.xz`
  and unpacks the `7zz` console binary.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path

from . import net
from .java import safe_extract_tar

GITHUB_LATEST = "https://api.github.com/repos/ip7z/7zip/releases/latest"
DOWNLOAD_PAGE = "https://www.7-zip.org/download.html"
ASSET_BASE = "https://github.com/ip7z/7zip/releases/download/{tag}/{name}"

IS_WINDOWS = os.name == "nt"
WINDOWS_FILES = ("7zG.exe", "7z.exe", "7z.dll")


@dataclass
class SevenZipRelease:
    tag: str  # e.g. "26.06"
    assets: dict  # name -> {"url": ..., "sha256": ... or None}

    @property
    def compact(self) -> str:  # "2606"
        return self.tag.replace(".", "")

    def url(self, name: str) -> str:
        if name in self.assets:
            return self.assets[name]["url"]
        return ASSET_BASE.format(tag=self.tag, name=name)

    def sha256(self, name: str) -> str | None:
        return self.assets.get(name, {}).get("sha256")


def latest_release() -> SevenZipRelease:
    """Latest 7-Zip release from GitHub; falls back to scraping 7-zip.org."""
    try:
        data = net.get_json(GITHUB_LATEST)
        assets = {}
        for a in data.get("assets", []):
            digest = a.get("digest") or ""
            sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else None
            assets[a["name"]] = {"url": a["browser_download_url"], "sha256": sha}
        return SevenZipRelease(tag=data["tag_name"], assets=assets)
    except Exception:
        page = net.get_text(DOWNLOAD_PAGE)
        m = re.search(r"releases/download/([0-9.]+)/7z\d+", page)
        if not m:
            raise RuntimeError("Could not determine the latest 7-Zip version") from None
        return SevenZipRelease(tag=m.group(1), assets={})


def install_dir(tools: Path) -> Path:
    return tools / "7zip"


def installed_version(tools: Path) -> str | None:
    marker = install_dir(tools) / "VERSION"
    return marker.read_text(encoding="utf-8").strip() if marker.is_file() else None


def find_executable(tools: Path, prefer_gui: bool = True) -> Path | None:
    """Managed 7-Zip first, then a system-wide one."""
    d = install_dir(tools)
    names = (["7zG.exe", "7z.exe"] if prefer_gui else ["7z.exe", "7zG.exe"]) if IS_WINDOWS else ["7zz"]
    for name in names:
        exe = d / name
        if exe.is_file() and (not IS_WINDOWS or (d / "7z.dll").is_file()):
            return exe
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                for name in names:
                    exe = Path(base) / "7-Zip" / name
                    if exe.is_file():
                        return exe
    for name in ("7zz", "7z", "7za"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _windows_arch() -> str:
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432") or platform.machine()).upper()
    if machine in ("ARM64", "AARCH64"):
        return "-arm64"
    if machine in ("AMD64", "X86_64", "X64"):
        return "-x64"
    return ""  # 32-bit x86


def _unix_asset(rel: SevenZipRelease) -> str:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin":
        return f"7z{rel.compact}-mac.tar.xz"
    arch = {
        "x86_64": "x64", "amd64": "x64",
        "aarch64": "arm64", "arm64": "arm64",
        "i386": "x86", "i686": "x86", "x86": "x86",
        "armv7l": "arm", "armv6l": "arm", "armv8l": "arm",
    }.get(machine)
    if system != "Linux" or not arch:
        raise RuntimeError(f"No official 7-Zip build for {system}/{platform.machine()}")
    return f"7z{rel.compact}-linux-{arch}.tar.xz"


def install(tools: Path, progress: net.Progress = None, release: SevenZipRelease | None = None) -> Path:
    """Download the latest 7-Zip into tools/7zip and return the main executable."""
    rel = release or latest_release()
    target = install_dir(tools)
    staging = tools / "7zip.download"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    try:
        if IS_WINDOWS:
            _install_windows(rel, staging, progress)
        else:
            _install_unix(rel, staging, progress)
        (staging / "VERSION").write_text(rel.tag + "\n", encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    exe = find_executable(tools)
    if not exe:
        raise RuntimeError("7-Zip was downloaded but the executable could not be found")
    return exe


def _install_windows(rel: SevenZipRelease, staging: Path, progress: net.Progress) -> None:
    dl = staging / "_dl"
    installer = f"7z{rel.compact}{_windows_arch()}.exe"
    seven_zr = net.download(rel.url("7zr.exe"), dl / "7zr.exe", sha256=rel.sha256("7zr.exe"), progress=progress)
    setup = net.download(rel.url(installer), dl / installer, sha256=rel.sha256(installer), progress=progress)
    # The official installer is a 7z SFX archive (LZMA + BCJ2), which 7zr.exe can read.
    cmd = [str(seven_zr), "x", str(setup), f"-o{staging}", "-y", *WINDOWS_FILES]
    result = subprocess.run(cmd, capture_output=True, text=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not all((staging / f).is_file() for f in WINDOWS_FILES):
        # Fallback: MSI administrative install = plain file extraction, no admin rights needed.
        msi = installer[:-4] + ".msi"
        msi_path = net.download(rel.url(msi), dl / msi, sha256=rel.sha256(msi), progress=progress)
        admin = dl / "msi"
        r2 = subprocess.run(["msiexec", "/a", str(msi_path), "/qn", f"TARGETDIR={admin}"], capture_output=True, text=True)
        found = {p.name: p for p in admin.rglob("*") if p.name in WINDOWS_FILES}
        if r2.returncode != 0 or len(found) != len(WINDOWS_FILES):
            raise RuntimeError(f"Could not unpack 7-Zip: {result.stdout or result.stderr}".strip())
        for name, path in found.items():
            shutil.copy2(path, staging / name)
    shutil.rmtree(dl, ignore_errors=True)


def _install_unix(rel: SevenZipRelease, staging: Path, progress: net.Progress) -> None:
    name = _unix_asset(rel)
    archive = net.download(rel.url(name), staging / name, sha256=rel.sha256(name), progress=progress)
    with tarfile.open(archive) as tf:
        wanted = [m for m in tf.getmembers() if Path(m.name).name in ("7zz", "License.txt")]
        if not any(Path(m.name).name == "7zz" for m in wanted):
            raise RuntimeError(f"{name} does not contain 7zz")
        safe_extract_tar(tf, staging, members=wanted)
    archive.unlink()
    for found in list(staging.rglob("7zz")) + list(staging.rglob("License.txt")):
        if found.parent != staging:
            shutil.move(str(found), staging / found.name)
    exe = staging / "7zz"
    exe.chmod(exe.stat().st_mode | 0o755)
