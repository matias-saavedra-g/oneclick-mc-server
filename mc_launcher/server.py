"""Running the Minecraft server process (asyncio based, UI agnostic)."""

from __future__ import annotations

import asyncio
import os
import shlex
import time
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from .config import Config, parse_memory

# PaperMC's recommended G1 flags ("Aikar's flags"), as published at
# https://docs.papermc.io/paper/aikars-flags (checked Dec 2026).
OPTIMIZED_FLAGS = [
    "-XX:+AlwaysPreTouch",
    "-XX:+DisableExplicitGC",
    "-XX:+PerfDisableSharedMem",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+UseG1GC",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1NewSizePercent=30",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:G1ReservePercent=20",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:MaxTenuringThreshold=1",
    "-XX:SurvivorRatio=32",
    "-Dusing.aikars.flags=https://mcflags.emc.gs",
    "-Daikars.new.flags=true",
]
# Above 12 GB of heap PaperMC recommends larger regions / new-gen sizes.
LARGE_HEAP_OVERRIDES = {
    "-XX:G1HeapRegionSize=8M": "-XX:G1HeapRegionSize=16M",
    "-XX:G1MaxNewSizePercent=40": "-XX:G1MaxNewSizePercent=50",
    "-XX:G1NewSizePercent=30": "-XX:G1NewSizePercent=40",
    "-XX:G1ReservePercent=20": "-XX:G1ReservePercent=15",
    "-XX:InitiatingHeapOccupancyPercent=15": "-XX:InitiatingHeapOccupancyPercent=20",
}


def build_command(cfg: Config, java: Path, java_major: int, jar: Path) -> list[str]:
    mem = cfg.memory.strip().upper()
    cmd = [str(java), f"-Xms{mem}", f"-Xmx{mem}"]
    if cfg.use_optimized_flags:
        flags = list(OPTIMIZED_FLAGS)
        if (parse_memory(mem) or 0) > 12 * 1024:
            flags = [LARGE_HEAP_OVERRIDES.get(f, f) for f in flags]
        if java_major >= 25:
            # JEP 519 (product feature since JDK 25), part of PaperMC's current recommendation.
            flags.insert(-2, "-XX:+UseCompactObjectHeaders")
        cmd += flags
    # The launcher reads the console through a pipe: force UTF-8 so accents survive on Windows.
    if java_major >= 18:
        cmd += ["-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8"]
    if cfg.extra_jvm_args.strip():
        cmd += shlex.split(cfg.extra_jvm_args, posix=os.name != "nt")
    cmd += ["-jar", jar.name, "nogui"]
    return cmd


class SessionLog:
    """Copies console output to session_logs/server_session_<timestamp>.log."""

    def __init__(self, folder: Path, keep: int, header: str = ""):
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y.%m.%d_%H.%M.%S")
        self.path = folder / f"server_session_{stamp}.log"
        self._fh = open(self.path, "a", encoding="utf-8")
        if header:
            self._fh.write(header.rstrip() + "\n\n")
        self._prune(folder, keep)

    @staticmethod
    def _prune(folder: Path, keep: int) -> None:
        if keep <= 0:
            return
        logs = sorted(folder.glob("server_session_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in logs[keep:]:
            try:
                old.unlink()
            except OSError:
                pass

    def write(self, line: str) -> None:
        if not self._fh.closed:
            self._fh.write(line.rstrip("\n") + "\n")
            self._fh.flush()

    def close(self, reason: str = "normal") -> None:
        if not self._fh.closed:
            self._fh.write(f"\n=== Session ended ({reason}) at {datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
            self._fh.close()


class ServerProcess:
    """Async wrapper around the java process with line-based I/O."""

    def __init__(self, cmd: list[str], cwd: Path, on_line: Callable[[str], None | Awaitable[None]]):
        self.cmd = cmd
        self.cwd = cwd
        self.on_line = on_line
        self.proc: asyncio.subprocess.Process | None = None
        self.stop_requested = False
        self.started_at = 0.0
        self._reader: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def start(self) -> None:
        kwargs = {}
        if os.name == "nt":
            import subprocess
            # Own process group, so Ctrl+C in the launcher window doesn't kill java uncleanly.
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self.proc = await asyncio.create_subprocess_exec(
            *self.cmd,
            cwd=str(self.cwd),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **kwargs,
        )
        self.started_at = time.monotonic()
        self._reader = asyncio.ensure_future(self._read())

    async def _read(self) -> None:
        assert self.proc and self.proc.stdout
        while True:
            raw = await self.proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            result = self.on_line(line)
            if asyncio.iscoroutine(result):
                await result

    async def send(self, command: str) -> None:
        if not self.running or not self.proc or not self.proc.stdin:
            raise RuntimeError("Server is not running")
        if command.strip().lstrip("/").lower() == "stop":
            self.stop_requested = True
        self.proc.stdin.write((command.rstrip("\n") + "\n").encode("utf-8"))
        await self.proc.stdin.drain()

    async def wait(self) -> int:
        assert self.proc
        code = await self.proc.wait()
        if self._reader:
            await self._reader
        return code

    async def stop(self, timeout: float = 90.0) -> int | None:
        """Graceful 'stop', then terminate/kill if it does not exit in time."""
        if not self.running or not self.proc:
            return self.proc.returncode if self.proc else None
        self.stop_requested = True
        try:
            await self.send("stop")
        except (RuntimeError, ConnectionError, BrokenPipeError):
            pass
        try:
            return await asyncio.wait_for(self.wait(), timeout)
        except asyncio.TimeoutError:
            self.proc.terminate()
            try:
                return await asyncio.wait_for(self.wait(), 15)
            except asyncio.TimeoutError:
                self.proc.kill()
                return await self.wait()
