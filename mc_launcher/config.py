"""Launcher configuration, stored as JSON next to the run scripts."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

# Repository root: the folder that holds run.bat / run.sh.
ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = ROOT / "launcher.json"

AUTO_RESTART_MODES = ("crash", "always", "never")
BACKUP_TOOLS = ("auto", "7zG", "7z", "python")
BACKUP_FORMATS = ("zip", "7z")
CHANNELS = ("release", "snapshot")


@dataclass
class Config:
    # Minecraft version: "latest" follows `channel`, or pin an id such as "26.4".
    version: str = "latest"
    channel: str = "release"
    check_updates_on_start: bool = True

    # Java
    memory: str = "4G"  # used for both -Xms and -Xmx
    use_optimized_flags: bool = True  # PaperMC-recommended (Aikar's) G1 flags
    extra_jvm_args: str = ""
    java_path: str = ""  # empty = auto-detect (managed runtime, JAVA_HOME, PATH)

    # Lifecycle
    auto_restart: str = "crash"  # crash | always | never
    restart_delay: int = 10  # seconds
    max_restarts: int = 5  # within 10 minutes, to stop crash loops

    # Backups
    backup_on_start: bool = True
    max_backups: int = 5
    backup_tool: str = "auto"  # auto | 7zG | 7z | python
    backup_format: str = "zip"  # zip | 7z

    # Folders (relative to the repository root unless absolute)
    server_dir: str = "server"
    backup_dir: str = "backups"
    logs_dir: str = "session_logs"
    tools_dir: str = "tools"
    max_logs: int = 10

    # Title shown in the TUI header (cosmetic)
    title: str = "MT Server"

    _extra: dict = field(default_factory=dict, repr=False, compare=False)

    # ----- paths -----------------------------------------------------------
    def _path(self, value: str) -> Path:
        p = Path(value).expanduser()
        return p if p.is_absolute() else ROOT / p

    @property
    def server_path(self) -> Path:
        return self._path(self.server_dir)

    @property
    def backup_path(self) -> Path:
        return self._path(self.backup_dir)

    @property
    def logs_path(self) -> Path:
        return self._path(self.logs_dir)

    @property
    def tools_path(self) -> Path:
        return self._path(self.tools_dir)

    # ----- validation ------------------------------------------------------
    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty when valid)."""
        problems = []
        if self.channel not in CHANNELS:
            problems.append(f"channel must be one of {CHANNELS}")
        if self.auto_restart not in AUTO_RESTART_MODES:
            problems.append(f"auto_restart must be one of {AUTO_RESTART_MODES}")
        if self.backup_tool not in BACKUP_TOOLS:
            problems.append(f"backup_tool must be one of {BACKUP_TOOLS}")
        if self.backup_format not in BACKUP_FORMATS:
            problems.append(f"backup_format must be one of {BACKUP_FORMATS}")
        if not parse_memory(self.memory):
            problems.append("memory must look like 4G, 6144M or 6.5G")
        for name in ("max_backups", "max_logs", "restart_delay", "max_restarts"):
            if getattr(self, name) < 0:
                problems.append(f"{name} must be >= 0")
        return problems

    # ----- persistence -----------------------------------------------------
    @classmethod
    def load(cls, path: Path = CONFIG_FILE) -> "Config":
        cfg = cls()
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            known = {f.name: f for f in fields(cls) if not f.name.startswith("_")}
            for key, value in data.items():
                if key in known:
                    default = getattr(cfg, key)
                    # Coerce to the default's type so a hand-edited "8" still works.
                    if isinstance(default, bool):
                        value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
                    elif isinstance(default, int):
                        value = int(value)
                    else:
                        value = str(value)
                    setattr(cfg, key, value)
                else:
                    cfg._extra[key] = value
        return cfg

    def save(self, path: Path = CONFIG_FILE) -> None:
        data = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        data.update(self._extra)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def parse_memory(value: str) -> int | None:
    """Parse '4G', '6144M', '6.5g' into megabytes. Returns None when invalid."""
    v = value.strip().upper()
    if not v:
        return None
    unit = v[-1]
    try:
        if unit == "G":
            mb = float(v[:-1]) * 1024
        elif unit == "M":
            mb = float(v[:-1])
        else:
            mb = float(v) / (1024 * 1024)  # bare bytes
    except ValueError:
        return None
    return int(mb) if mb >= 256 else None
