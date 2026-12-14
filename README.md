# 1️⃣🖱 One-Click Minecraft Server ⛏

A small terminal app (TUI) that downloads, updates, backs up, starts and restarts a
**vanilla Minecraft: Java Edition** server on Windows, Linux and macOS.

It replaces the old `ClickMe.bat` / `launch.ps1` scripts and no longer ships any
binaries: the official server, 7-Zip and (if needed) Java are downloaded on demand and
verified.

## Quick start

| System | What to do |
| --- | --- |
| Windows 10/11 | Double-click **`run.bat`** |
| Linux / macOS | Run **`./run.sh`** in a terminal |

The only prerequisite is **Python 3.9+**. `run.bat` finds it (or offers to install it with
`winget`), and both scripts create a private `.venv`, install the one dependency
([Textual](https://textual.textualize.io/)) and open the launcher. After that, press
**F5** to start the server. On the first start the launcher will:

1. Download the latest `server.jar` from Mojang and check its SHA-1.
2. Look for a Java version that is new enough. If it finds none, it offers to download
   Eclipse Temurin into `tools/java` (no admin rights needed).
3. Back up the world, if one exists.
4. Ask you to accept the [Minecraft EULA](https://aka.ms/MinecraftEULA). It writes `eula.txt` only after you say yes.
5. Start the server. Its console is on the right, and you type commands in the box at the bottom.

### Keys

| Key | Action |
| --- | --- |
| F5 / F6 / F7 | Start / safe stop / restart |
| F8 | Backup now (works while the server is running) |
| F9 | Check for Minecraft updates |
| F2 | Settings |
| Ctrl+Q | Quit (stops the server safely first) |

## Features

* **Auto-update** from Mojang's official version manifest
  (`piston-meta.mojang.com/mc/game/version_manifest_v2.json`). You can follow the
  `release` or `snapshot` channel, or pin a version such as `1.21.11`. Before an update
  the launcher asks you and backs up the world.
* **Right Java for each version.** The launcher reads the required Java version from
  Mojang's metadata. Minecraft 26.x needs Java 25, and 1.20.5 to 1.21.11 need Java 21.
  If no installed Java is new enough, it can install Eclipse Temurin from adoptium.net
  and check its SHA-256.
* **Backups with 7-Zip.** The launcher downloads the latest official build from
  [7-zip.org](https://www.7-zip.org/download.html) / [ip7z/7zip](https://github.com/ip7z/7zip/releases):
  * On Windows it uses `7zG.exe` (shows a progress window), `7z.exe` and `7z.dll`, taken
    from the official installer without installing anything.
  * On Linux and macOS it uses `7zz`.
  * If 7-Zip is missing, it falls back to Python's built-in zip.

  It backs up the world plus `server.properties`, `ops.json`, the whitelist and the ban
  lists, and keeps the last *N* archives. A backup taken while the server runs uses
  `save-off` → `save-all flush` → copy → `save-on`.
* **Auto-restart** after a crash (or always/never). A crash-loop guard stops it after
  too many restarts in 10 minutes.
* **Tuned JVM flags.** These are the G1 flags PaperMC currently recommends (Aikar's
  flags). `-XX:+UseCompactObjectHeaders` is added on Java 25+, and the larger-heap
  variant is used above 12 GB.
* **Session logs.** Each run's console is saved to `session_logs/`, keeping the last
  *N* logs.

## Command line (optional)

Anything after `run.bat` / `run.sh` is passed to the launcher, which is handy for
scheduled tasks or headless machines:

```
run.sh doctor          # show versions, Java found, 7-Zip, EULA status
run.sh update          # download/upgrade server.jar (backs up first)
run.sh backup          # back up the world (server should be stopped)
run.sh install-7zip    # download the latest official 7-Zip into tools/7zip
run.sh install-java 25 # download Temurin JRE 25 into tools/java
```

## Configuration

Settings live in `launcher.json`, which is created on first run. You can edit them
there or in the Settings screen (F2):

| Key | Default | Meaning |
| --- | --- | --- |
| `version` / `channel` | `latest` / `release` | Which Minecraft version to run |
| `memory` | `4G` | `-Xms`/`-Xmx`. Leave 1–1.5 GB for the OS (e.g. 6500M on an 8 GB machine) |
| `use_optimized_flags` | `true` | PaperMC/Aikar G1 flags |
| `extra_jvm_args`, `java_path` | empty | Extra flags / force a specific Java |
| `auto_restart` | `crash` | `crash`, `always` or `never` |
| `backup_on_start`, `max_backups` | `true`, `5` | Backup policy (`0` keeps everything) |
| `backup_tool`, `backup_format` | `auto`, `zip` | `auto`/`7zG`/`7z`/`python`, `zip`/`7z` |
| `server_dir`, `backup_dir` | `server`, `backups` | Folders (relative to this repo or absolute) |

## Folder layout

```
run.bat / run.sh      launchers
mc_launcher/          the Python app
server/               server.jar, world, server.properties, eula.txt ...  (git-ignored)
backups/              world_YYYY-MM-DD_HH-MM-SS.zip                       (git-ignored)
tools/7zip, tools/java  downloaded 7-Zip and Java                         (git-ignored)
session_logs/         console logs                                        (git-ignored)
```

**Coming from the old `ClickMe.bat`?** Move your `world` folder, `server.properties`,
`ops.json`, `whitelist.json` and `eula.txt` into `server/`, or set `"server_dir": "."`
in `launcher.json` to keep using the repository folder.

## Development

```
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

The tests drive the TUI with a stub server (`tests/fake_server.py`). They do not need
Java or a network connection, and they never accept the EULA.

## Licenses

This project is MIT-licensed. 7-Zip is © Igor Pavlov, under the GNU LGPL with the unRAR
restriction, and is downloaded from its official release page at run time. Temurin is ©
Eclipse Adoptium (GPLv2 + Classpath Exception). Minecraft is © Mojang/Microsoft, and
running a server requires accepting the [Minecraft EULA](https://aka.ms/MinecraftEULA).
