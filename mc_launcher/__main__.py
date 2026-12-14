"""Entry point: `python -m mc_launcher [command]`.

Without a command the interactive TUI opens. The other commands are
non-interactive helpers, handy for scheduled tasks or headless servers.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, backup, java, mojang, sevenzip
from .config import CONFIG_FILE, Config


def _bar(done: int, total: int, label: str) -> None:
    if total:
        pct = done * 100 // total
        sys.stdout.write(f"\r{label}: {pct:3d}% ({done / 1048576:.1f}/{total / 1048576:.1f} MB)")
    else:
        sys.stdout.write(f"\r{label}: {done / 1048576:.1f} MB")
    if total and done >= total:
        sys.stdout.write("\n")
    sys.stdout.flush()


def cmd_doctor(cfg: Config, _args) -> int:
    print(f"oneclick-mc-server launcher v{__version__}")
    print(f"Config:        {CONFIG_FILE} ({'exists' if CONFIG_FILE.exists() else 'defaults'})")
    for p in cfg.validate():
        print(f"  ! {p}")
    jar = cfg.server_path / "server.jar"
    installed = mojang.installed_info(jar) or {}
    print(f"Server folder: {cfg.server_path}")
    print(f"Installed:     {mojang.installed_version(jar) or 'not installed'}")
    required = installed.get("java_version")
    try:
        manifest = mojang.fetch_manifest()
        vid = mojang.resolve_version_id(manifest, cfg.version, cfg.channel)
        rel = mojang.get_release(manifest, vid)
        print(f"Target:        {vid} ({cfg.version}/{cfg.channel}), needs Java {rel.java_major}")
        required = required or rel.java_major
    except Exception as exc:
        print(f"Target:        could not reach Mojang ({exc})")
    rt, found = java.find_java(cfg.tools_path, required, cfg.java_path)
    for d in found:
        print(f"Java found:    {d}")
    print(f"Java chosen:   {rt or 'NONE suitable'}")
    exe = sevenzip.find_executable(cfg.tools_path)
    print(f"7-Zip:         {exe or 'not found (Python zip fallback)'} {sevenzip.installed_version(cfg.tools_path) or ''}")
    print(f"EULA:          {'accepted' if mojang.eula_accepted(cfg.server_path) else 'NOT accepted'}")
    print(f"World:         {mojang.level_name(cfg.server_path)} -> backups: {len(backup.list_backups(cfg.backup_path))}")
    return 0 if rt else 1


def cmd_update(cfg: Config, args) -> int:
    jar = cfg.server_path / "server.jar"
    manifest = mojang.fetch_manifest()
    vid = mojang.resolve_version_id(manifest, args.version or cfg.version, cfg.channel)
    installed = mojang.installed_version(jar)
    if installed == vid and not args.force:
        print(f"Already on {vid}.")
        return 0
    rel = mojang.get_release(manifest, vid)
    if installed and not args.no_backup:
        backup.create_backup(cfg, print)
    mojang.download_server(rel, jar, progress=_bar)
    print(f"Installed Minecraft server {vid} (requires Java {rel.java_major}).")
    return 0


def cmd_backup(cfg: Config, _args) -> int:
    return 0 if backup.create_backup(cfg, print) else 1


def cmd_install_7zip(cfg: Config, _args) -> int:
    rel = sevenzip.latest_release()
    print(f"Latest 7-Zip: {rel.tag}")
    exe = sevenzip.install(cfg.tools_path, progress=_bar, release=rel)
    print(f"Installed: {exe}")
    return 0


def cmd_install_java(cfg: Config, args) -> int:
    rt = java.install_temurin(args.major, cfg.tools_path, progress=_bar)
    print(f"Installed: {rt}")
    return 0


def cmd_accept_eula(cfg: Config, _args) -> int:
    print(f"Minecraft EULA: {mojang.EULA_URL}")
    mojang.accept_eula(cfg.server_path)
    print("eula=true written.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mc_launcher", description="One-Click Minecraft Server launcher")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("tui", help="open the interactive TUI (default)")
    sub.add_parser("doctor", help="show detected versions, Java, 7-Zip, EULA")
    p = sub.add_parser("update", help="download/upgrade server.jar")
    p.add_argument("--version", dest="version", help="version id instead of launcher.json value")
    p.add_argument("--force", action="store_true", help="re-download even if up to date")
    p.add_argument("--no-backup", action="store_true")
    sub.add_parser("backup", help="back up the world now (server should be stopped)")
    sub.add_parser("install-7zip", help="download the latest official 7-Zip into tools/7zip")
    p = sub.add_parser("install-java", help="download Eclipse Temurin JRE into tools/java")
    p.add_argument("major", type=int, nargs="?", default=25)
    sub.add_parser("accept-eula", help="write eula=true (you agree to the Minecraft EULA)")
    args = parser.parse_args(argv)

    cfg = Config.load()
    if not CONFIG_FILE.exists():
        cfg.save()  # write defaults so users can see/edit them

    if args.command in (None, "tui"):
        from .tui import run
        run(cfg)
        return 0
    handler = {
        "doctor": cmd_doctor,
        "update": cmd_update,
        "backup": cmd_backup,
        "install-7zip": cmd_install_7zip,
        "install-java": cmd_install_java,
        "accept-eula": cmd_accept_eula,
    }[args.command]
    try:
        return handler(cfg, args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
