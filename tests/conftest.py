import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mc_launcher.config import Config  # noqa: E402


@pytest.fixture
def cfg(tmp_path) -> Config:
    return Config(
        server_dir=str(tmp_path / "server"),
        backup_dir=str(tmp_path / "backups"),
        logs_dir=str(tmp_path / "logs"),
        tools_dir=str(tmp_path / "tools"),
        backup_tool="python",
        restart_delay=1,
    )


def make_fake_jar(path: Path, version: str = "26.4", java_version: int = 25) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("version.json", json.dumps({"id": version, "name": version, "java_version": java_version}))
    return path


def make_world(server_dir: Path, name: str = "world") -> None:
    (server_dir / name / "region").mkdir(parents=True, exist_ok=True)
    (server_dir / name / "level.dat").write_bytes(b"\x00" * 128)
    (server_dir / name / "region" / "r.0.0.mca").write_bytes(b"\x01" * 4096)
    (server_dir / name / "session.lock").write_bytes(b"lock")
    (server_dir / "server.properties").write_text(f"level-name={name}\n")
