"""Mojang version manifest and vanilla server.jar handling.

Uses the official Piston meta endpoints (the same ones the launcher uses):
https://piston-meta.mojang.com/mc/game/version_manifest_v2.json
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import net

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
EULA_URL = "https://aka.ms/MinecraftEULA"


@dataclass
class ServerRelease:
    id: str
    type: str
    url: str  # server.jar download URL
    sha1: str
    size: int
    java_major: int


def fetch_manifest() -> dict:
    return net.get_json(MANIFEST_URL)


def resolve_version_id(manifest: dict, version: str, channel: str) -> str:
    """'latest' -> latest id for the channel; otherwise validate the pinned id."""
    if version.strip().lower() in ("", "latest"):
        return manifest["latest"]["snapshot" if channel == "snapshot" else "release"]
    ids = {v["id"] for v in manifest["versions"]}
    if version not in ids:
        raise ValueError(f"Minecraft version '{version}' does not exist in Mojang's manifest")
    return version


def get_release(manifest: dict, version_id: str) -> ServerRelease:
    entry = next((v for v in manifest["versions"] if v["id"] == version_id), None)
    if entry is None:
        raise ValueError(f"Unknown Minecraft version '{version_id}'")
    meta = net.get_json(entry["url"])
    server = meta.get("downloads", {}).get("server")
    if not server:
        raise ValueError(f"Version {version_id} has no dedicated server download")
    java_major = int(meta.get("javaVersion", {}).get("majorVersion", 8))
    return ServerRelease(
        id=version_id,
        type=entry["type"],
        url=server["url"],
        sha1=server["sha1"],
        size=int(server.get("size", 0)),
        java_major=java_major,
    )


def installed_info(jar: Path) -> dict | None:
    """Read version.json embedded in server.jar (present since 1.14).

    Returns e.g. {"id": "26.4", "java_version": 25, ...} or None.
    """
    if not jar.is_file():
        return None
    try:
        with zipfile.ZipFile(jar) as zf:
            with zf.open("version.json") as fh:
                return json.load(fh)
    except (KeyError, zipfile.BadZipFile, OSError, ValueError):
        return None


def installed_version(jar: Path) -> str | None:
    info = installed_info(jar)
    if info:
        return str(info.get("id") or info.get("name"))
    return "unknown" if jar.is_file() else None


def download_server(release: ServerRelease, jar: Path, progress: net.Progress = None) -> Path:
    return net.download(release.url, jar, sha1=release.sha1, progress=progress, label=f"server.jar {release.id}")


# ----- EULA ------------------------------------------------------------------

def eula_accepted(server_dir: Path) -> bool:
    eula = server_dir / "eula.txt"
    if not eula.is_file():
        return False
    for line in eula.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip().replace(" ", "").lower()
        if line.startswith("eula="):
            return line == "eula=true"
    return False


def accept_eula(server_dir: Path) -> None:
    server_dir.mkdir(parents=True, exist_ok=True)
    (server_dir / "eula.txt").write_text(
        f"#By changing the setting below to TRUE you are indicating your agreement to our EULA ({EULA_URL}).\n"
        "#Accepted through the oneclick-mc-server launcher.\n"
        "eula=true\n",
        encoding="utf-8",
    )


def level_name(server_dir: Path) -> str:
    """World folder name from server.properties (defaults to 'world')."""
    props = server_dir / "server.properties"
    if props.is_file():
        for line in props.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("level-name="):
                name = line.split("=", 1)[1].strip()
                # server.properties escapes some characters (e.g. '\:')
                return name.replace("\\:", ":").replace("\\=", "=") or "world"
    return "world"
