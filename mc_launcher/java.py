"""Find a suitable Java runtime, or install Eclipse Temurin from Adoptium.

Minecraft 26.1+ requires Java 25; 1.20.5-1.21.11 require Java 21; the exact
requirement of each version is read from Mojang's version JSON
(`javaVersion.majorVersion`).
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import net

ADOPTIUM_ASSETS = "https://api.adoptium.net/v3/assets/latest/{major}/hotspot?os={os}&architecture={arch}&image_type=jre&vendor=eclipse"

IS_WINDOWS = os.name == "nt"
JAVA_EXE = "java.exe" if IS_WINDOWS else "java"

_VERSION_RE = re.compile(r'version "(\d+)(?:\.(\d+))?')


@dataclass
class JavaRuntime:
    path: Path
    major: int
    source: str  # "config" | "managed" | "JAVA_HOME" | "PATH"

    def __str__(self) -> str:
        return f"Java {self.major} ({self.source}: {self.path})"


def java_major(java: Path | str) -> int | None:
    """Return the major version of a java executable, or None if it fails."""
    try:
        out = subprocess.run(
            [str(java), "-version"],
            capture_output=True,
            text=True,
            timeout=30,
            **_no_window(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_java_version(out.stderr + out.stdout)


def parse_java_version(text: str) -> int | None:
    m = _VERSION_RE.search(text)
    if not m:
        return None
    first = int(m.group(1))
    if first == 1 and m.group(2):  # 1.8.0_xxx -> 8
        return int(m.group(2))
    return first


def _no_window() -> dict:
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def managed_root(tools: Path) -> Path:
    return tools / "java"


def _find_java_in(folder: Path) -> Path | None:
    if not folder.is_dir():
        return None
    for candidate in sorted(folder.rglob(JAVA_EXE)):
        if candidate.parent.name == "bin" and candidate.is_file():
            return candidate
    return None


def candidates(tools: Path, configured: str = "") -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    if configured:
        found.append((Path(configured).expanduser(), "config"))
    root = managed_root(tools)
    if root.is_dir():
        for sub in sorted(root.iterdir(), reverse=True):
            exe = _find_java_in(sub)
            if exe:
                found.append((exe, "managed"))
    home = os.environ.get("JAVA_HOME")
    if home:
        found.append((Path(home) / "bin" / JAVA_EXE, "JAVA_HOME"))
    on_path = shutil.which("java")
    if on_path:
        found.append((Path(on_path), "PATH"))
    return found


def find_java(tools: Path, required: int | None = None, configured: str = "") -> tuple[JavaRuntime | None, list[JavaRuntime]]:
    """Return (best runtime meeting `required`, all runtimes detected)."""
    seen: set[str] = set()
    detected: list[JavaRuntime] = []
    for path, source in candidates(tools, configured):
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen or not path.exists():
            continue
        seen.add(key)
        major = java_major(path)
        if major:
            detected.append(JavaRuntime(path, major, source))
    if not detected:
        return None, detected
    if required is None:
        return detected[0], detected
    # A configured java always wins if it is new enough; otherwise prefer the
    # managed runtime matching the requirement exactly, then the closest newer one.
    ok = [rt for rt in detected if rt.major >= required]
    if not ok:
        return None, detected
    for rt in ok:
        if rt.source == "config":
            return rt, detected
    ok.sort(key=lambda rt: (rt.major - required, rt.source != "managed"))
    return ok[0], detected


# ----- Adoptium (Eclipse Temurin) -----------------------------------------------

def adoptium_platform() -> tuple[str, str]:
    system = platform.system().lower()
    os_name = {"windows": "windows", "linux": "linux", "darwin": "mac"}.get(system)
    if not os_name:
        raise RuntimeError(f"Unsupported operating system for automatic Java install: {platform.system()}")
    machine = platform.machine().lower()
    arch = {
        "amd64": "x64", "x86_64": "x64",
        "arm64": "aarch64", "aarch64": "aarch64",
        "x86": "x32", "i386": "x32", "i686": "x32",
        "armv7l": "arm", "armv8l": "arm",
    }.get(machine)
    if not arch:
        raise RuntimeError(f"Unsupported CPU architecture for automatic Java install: {platform.machine()}")
    return os_name, arch


def install_temurin(major: int, tools: Path, progress: net.Progress = None) -> JavaRuntime:
    """Download and unpack the latest Temurin JRE for `major` into tools/java/<major>."""
    os_name, arch = adoptium_platform()
    assets = net.get_json(ADOPTIUM_ASSETS.format(major=major, os=os_name, arch=arch))
    if not assets:
        raise RuntimeError(f"Adoptium has no Java {major} JRE for {os_name}/{arch}")
    pkg = assets[0]["binary"]["package"]
    target = managed_root(tools) / str(major)
    archive = managed_root(tools) / pkg["name"]
    net.download(pkg["link"], archive, sha256=pkg.get("checksum"), progress=progress, label=pkg["name"])
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    try:
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                _safe_extract_zip(zf, target)
        else:
            with tarfile.open(archive) as tf:
                safe_extract_tar(tf, target)
    finally:
        archive.unlink(missing_ok=True)
    exe = _find_java_in(target)
    if not exe:
        raise RuntimeError("Java was downloaded but no bin/java was found in the archive")
    if not IS_WINDOWS:
        exe.chmod(exe.stat().st_mode | 0o111)
    detected = java_major(exe) or major
    return JavaRuntime(exe, detected, "managed")


def _safe_extract_zip(zf: zipfile.ZipFile, target: Path) -> None:
    root = target.resolve()
    for member in zf.infolist():
        dest = (target / member.filename).resolve()
        if root != dest and root not in dest.parents:
            raise RuntimeError(f"Refusing to extract {member.filename!r} outside {target}")
    zf.extractall(target)


def safe_extract_tar(tf: tarfile.TarFile, target: Path, members=None) -> None:
    try:
        tf.extractall(target, members=members, filter="data")  # Python 3.12+ / backports
    except TypeError:
        root = target.resolve()
        chosen = members if members is not None else tf.getmembers()
        for member in chosen:
            dest = (target / member.name).resolve()
            if root != dest and root not in dest.parents:
                raise RuntimeError(f"Refusing to extract {member.name!r} outside {target}")
            if member.issym() or member.islnk():
                link = (dest.parent / member.linkname).resolve()
                if root not in link.parents:
                    raise RuntimeError(f"Refusing unsafe link {member.name!r}")
        tf.extractall(target, members=chosen)
