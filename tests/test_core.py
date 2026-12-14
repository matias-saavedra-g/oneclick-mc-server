import os
import shutil
import zipfile
from pathlib import Path

import pytest

from conftest import make_fake_jar, make_world
from mc_launcher import backup, java, mojang, sevenzip
from mc_launcher.config import Config, parse_memory
from mc_launcher.server import build_command


def test_parse_memory():
    assert parse_memory("4G") == 4096
    assert parse_memory("6144m") == 6144
    assert parse_memory("6.5G") == 6656
    assert parse_memory("abc") is None
    assert parse_memory("100M") is None  # too small to run a server


def test_config_roundtrip(tmp_path):
    path = tmp_path / "launcher.json"
    c = Config(memory="8G", max_backups=3, auto_restart="always")
    c._extra["custom"] = 1
    c.save(path)
    loaded = Config.load(path)
    assert loaded.memory == "8G" and loaded.max_backups == 3 and loaded.auto_restart == "always"
    assert loaded._extra == {"custom": 1}
    assert loaded.validate() == []
    assert Config(channel="beta", memory="x").validate()


@pytest.mark.parametrize("text,major", [
    ('openjdk version "25.0.5.1" 2026-11-17 LTS', 25),
    ('openjdk version "21.0.13.1" 2026-11-17', 21),
    ('java version "1.8.0_401"', 8),
    ('Picked up JAVA_TOOL_OPTIONS: x\nopenjdk version "17.0.2" 2022-01-18', 17),
    ("garbage", None),
])
def test_parse_java_version(text, major):
    assert java.parse_java_version(text) == major


def test_resolve_version():
    manifest = {"latest": {"release": "26.4", "snapshot": "26.4.1-rc-1"},
                "versions": [{"id": "26.4.1-rc-1"}, {"id": "26.4"}, {"id": "1.21.11"}]}
    assert mojang.resolve_version_id(manifest, "latest", "release") == "26.4"
    assert mojang.resolve_version_id(manifest, "latest", "snapshot") == "26.4.1-rc-1"
    assert mojang.resolve_version_id(manifest, "1.21.11", "release") == "1.21.11"
    with pytest.raises(ValueError):
        mojang.resolve_version_id(manifest, "1.22", "release")


def test_installed_version(tmp_path):
    jar = make_fake_jar(tmp_path / "server.jar", "26.4", 25)
    assert mojang.installed_version(jar) == "26.4"
    assert mojang.installed_info(jar)["java_version"] == 25
    assert mojang.installed_version(tmp_path / "missing.jar") is None
    (tmp_path / "old.jar").write_bytes(b"not a zip")
    assert mojang.installed_version(tmp_path / "old.jar") == "unknown"


def test_eula_and_level_name(tmp_path):
    assert not mojang.eula_accepted(tmp_path)
    (tmp_path / "eula.txt").write_text("#comment\neula=false\n")
    assert not mojang.eula_accepted(tmp_path)
    assert mojang.level_name(tmp_path) == "world"
    (tmp_path / "server.properties").write_text("motd=x\nlevel-name=My World\n")
    assert mojang.level_name(tmp_path) == "My World"


def test_build_command_flags(cfg):
    jar = Path("server.jar")
    cmd25 = build_command(cfg, Path("java"), 25, jar)
    assert cmd25[:3] == ["java", "-Xms4G", "-Xmx4G"]
    assert "-XX:+UseCompactObjectHeaders" in cmd25
    assert cmd25[-3:] == ["-jar", "server.jar", "nogui"]
    cmd21 = build_command(cfg, Path("java"), 21, jar)
    assert "-XX:+UseCompactObjectHeaders" not in cmd21 and "-XX:+UseG1GC" in cmd21
    cfg.memory = "16G"
    assert "-XX:G1HeapRegionSize=16M" in build_command(cfg, Path("java"), 25, jar)
    cfg.use_optimized_flags = False
    cfg.extra_jvm_args = "-Dfoo=bar"
    cmd = build_command(cfg, Path("java"), 8, jar)
    assert "-XX:+UseG1GC" not in cmd and "-Dfoo=bar" in cmd and "-Dstdout.encoding=UTF-8" not in cmd


def test_python_backup_and_prune(cfg):
    server = cfg.server_path
    assert backup.create_backup(cfg) is None  # no world yet
    make_world(server)
    archive = backup.create_backup(cfg)
    assert archive and archive.suffix == ".zip"
    names = zipfile.ZipFile(archive).namelist()
    assert "world/level.dat" in names and "server.properties" in names
    assert not any(n.endswith("session.lock") for n in names)
    # retention
    for i in range(6):
        p = cfg.backup_path / f"world_2020-01-0{i + 1}_00-00-00.zip"
        p.write_bytes(b"x")
        os.utime(p, (1_600_000_000 + i, 1_600_000_000 + i))
    removed = backup.prune(cfg.backup_path, 3)
    assert len(removed) == 4 and len(backup.list_backups(cfg.backup_path)) == 3
    assert archive.exists()  # newest one is kept


def _system_7zip(cfg):
    repo_tools = Path(__file__).resolve().parent.parent / "tools"
    return sevenzip.find_executable(repo_tools) or sevenzip.find_executable(cfg.tools_path)


def test_7zip_backup(cfg):
    exe = _system_7zip(cfg)
    if not exe:
        pytest.skip("7-Zip not available (run: ./run.sh install-7zip)")
    dest = cfg.tools_path / "7zip"
    dest.mkdir(parents=True)
    shutil.copy2(exe, dest / exe.name)
    make_world(cfg.server_path)
    cfg.backup_tool, cfg.backup_format = "auto", "7z"
    archive = backup.create_backup(cfg)
    assert archive.suffix == ".7z" and archive.stat().st_size > 0


def test_sevenzip_asset_names(monkeypatch):
    rel = sevenzip.SevenZipRelease(tag="26.06", assets={})
    assert rel.compact == "2606"
    assert rel.url("7zr.exe") == "https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe"
    monkeypatch.setattr(sevenzip.platform, "system", lambda: "Linux")
    monkeypatch.setattr(sevenzip.platform, "machine", lambda: "aarch64")
    assert sevenzip._unix_asset(rel) == "7z2606-linux-arm64.tar.xz"
    monkeypatch.setattr(sevenzip.platform, "machine", lambda: "x86_64")
    assert sevenzip._unix_asset(rel) == "7z2606-linux-x64.tar.xz"
    monkeypatch.setattr(sevenzip.platform, "system", lambda: "Darwin")
    assert sevenzip._unix_asset(rel) == "7z2606-mac.tar.xz"
