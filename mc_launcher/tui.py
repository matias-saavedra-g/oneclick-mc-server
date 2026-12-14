"""Textual TUI for the One-Click Minecraft Server launcher."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import platform
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ProgressBar,
    RichLog,
    Select,
    Static,
    Switch,
)

from . import __version__, backup, java, mojang, sevenzip
from .config import AUTO_RESTART_MODES, BACKUP_FORMATS, BACKUP_TOOLS, CHANNELS, Config
from .server import ServerProcess, SessionLog, build_command

CRASH_WINDOW = 600  # seconds used by the crash-loop guard


# ----------------------------------------------------------------------------- modals

class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel"), Binding("y", "dismiss(True)", "Yes", show=False),
                Binding("n", "dismiss(False)", "No", show=False)]

    def __init__(self, message: str, yes: str = "Yes", no: str = "No"):
        super().__init__()
        self.message, self.yes, self.no = message, yes, no

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(self.message, id="question")
            with Horizontal(id="dialog-buttons"):
                yield Button(self.yes, variant="success", id="yes")
                yield Button(self.no, variant="error", id="no")

    def on_mount(self) -> None:
        self.query_one("#yes", Button).focus()

    @on(Button.Pressed)
    def _answer(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")


class SettingsScreen(ModalScreen["Config | None"]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg

    def _row(self, label: str, widget, hint: str = "") -> Horizontal:
        children = [Label(label, classes="setting-label"), widget]
        if hint:
            children.append(Label(hint, classes="setting-hint"))
        return Horizontal(*children, classes="setting-row")

    def compose(self) -> ComposeResult:
        c = self.cfg
        opt = lambda values: [(v, v) for v in values]  # noqa: E731
        with Vertical(id="settings-dialog"):
            yield Static("[b]Settings[/b]  (saved to launcher.json)", id="settings-title")
            with VerticalScroll():
                yield self._row("Minecraft version", Input(c.version, id="version"), "latest or e.g. 26.4")
                yield self._row("Channel", Select(opt(CHANNELS), value=c.channel, allow_blank=False, id="channel"))
                yield self._row("Check updates on start", Switch(c.check_updates_on_start, id="check_updates_on_start"))
                yield self._row("Memory (Xms/Xmx)", Input(c.memory, id="memory"), "e.g. 4G, 6144M")
                yield self._row("Optimized JVM flags", Switch(c.use_optimized_flags, id="use_optimized_flags"), "PaperMC/Aikar")
                yield self._row("Extra JVM args", Input(c.extra_jvm_args, id="extra_jvm_args"))
                yield self._row("Java path", Input(c.java_path, placeholder="auto-detect", id="java_path"))
                yield self._row("Auto restart", Select(opt(AUTO_RESTART_MODES), value=c.auto_restart, allow_blank=False, id="auto_restart"))
                yield self._row("Restart delay (s)", Input(str(c.restart_delay), type="integer", id="restart_delay"))
                yield self._row("Backup on start", Switch(c.backup_on_start, id="backup_on_start"))
                yield self._row("Backups to keep", Input(str(c.max_backups), type="integer", id="max_backups"), "0 = keep all")
                yield self._row("Backup tool", Select(opt(BACKUP_TOOLS), value=c.backup_tool, allow_blank=False, id="backup_tool"))
                yield self._row("Backup format", Select(opt(BACKUP_FORMATS), value=c.backup_format, allow_blank=False, id="backup_format"))
                yield self._row("Server folder", Input(c.server_dir, id="server_dir"))
                yield self._row("Backup folder", Input(c.backup_dir, id="backup_dir"))
            with Horizontal(id="dialog-buttons"):
                yield Button("Save", variant="success", id="save")
                yield Button("Cancel", variant="error", id="cancel")

    @on(Button.Pressed, "#cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#save")
    def _save(self) -> None:
        new = dataclasses.replace(self.cfg)
        for widget in self.query("Input, Select, Switch"):
            if not widget.id or not hasattr(new, widget.id):
                continue
            value = widget.value
            if isinstance(getattr(new, widget.id), bool):
                value = bool(value)
            elif isinstance(getattr(new, widget.id), int):
                try:
                    value = int(value or 0)
                except ValueError:
                    self.notify(f"{widget.id} must be a number", severity="error")
                    return
            else:
                value = str(value).strip()
            setattr(new, widget.id, value)
        problems = new.validate()
        if problems:
            self.notify("\n".join(problems), title="Invalid settings", severity="error")
            return
        self.dismiss(new)


# ----------------------------------------------------------------------------- app

class LauncherApp(App):
    TITLE = "One-Click Minecraft Server"
    CSS = """
    #body { height: 1fr; }
    #sidebar { width: 44; min-width: 36; border: round $primary; padding: 0 1; }
    #status { height: auto; }
    #progress-label { height: 1; color: $text-muted; }
    #progress { margin-bottom: 1; }
    .hidden { display: none; }
    #sidebar Button { width: 100%; margin-bottom: 1; }
    #status { margin-bottom: 1; }
    #main { width: 1fr; }
    #console { border: round $secondary; height: 1fr; }
    #command { dock: bottom; }
    ConfirmScreen, SettingsScreen { align: center middle; }
    #dialog { width: 70; height: auto; border: thick $warning; background: $surface; padding: 1 2; }
    #question { margin-bottom: 1; }
    #dialog-buttons { height: auto; align: center middle; }
    #dialog-buttons Button { margin: 0 2; }
    #settings-dialog { width: 96; height: 90%; border: thick $primary; background: $surface; padding: 1 2; }
    #settings-title { margin-bottom: 1; }
    .setting-row { height: auto; margin-bottom: 1; }
    .setting-label { width: 26; padding-top: 1; }
    .setting-row Input { width: 36; }
    .setting-row Select { width: 36; }
    .setting-hint { padding: 1 0 0 2; color: $text-muted; }
    """
    BINDINGS = [
        Binding("f5", "start", "Start"),
        Binding("f6", "stop", "Stop"),
        Binding("f7", "restart", "Restart"),
        Binding("f8", "backup", "Backup"),
        Binding("f9", "check_updates", "Updates"),
        Binding("f2", "settings", "Settings"),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, cfg: Config | None = None):
        super().__init__()
        self.cfg = cfg or Config.load()
        self.server: ServerProcess | None = None
        self.session_log: SessionLog | None = None
        self.busy = False
        self.loop_active = False
        self.restart_requested = False
        self.cancel_restart = False
        self.saved_event: asyncio.Event | None = None
        self.info: dict = {}
        self._last_progress = 0.0
        self._backed_up = False

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with VerticalScroll(id="sidebar"):
                yield Static("Loading...", id="status")
                yield Label("", id="progress-label", classes="hidden")
                yield ProgressBar(id="progress", show_eta=False, classes="hidden")
                yield Button("▶ Start (F5)", id="start", variant="success", compact=True)
                yield Button("■ Stop (F6)", id="stop", variant="error", compact=True)
                yield Button("⟳ Restart (F7)", id="restart", variant="warning", compact=True)
                yield Button("Backup now (F8)", id="backup", compact=True)
                yield Button("Check updates (F9)", id="check_updates", compact=True)
                yield Button("Install / update 7-Zip", id="install_7zip", compact=True)
                yield Button("Install Java", id="install_java", compact=True)
                yield Button("Accept EULA", id="eula", variant="warning", compact=True)
                yield Button("Settings (F2)", id="settings", compact=True)
            with Vertical(id="main"):
                yield RichLog(id="console", wrap=True, markup=False, highlight=False, max_lines=5000)
                yield Input(placeholder="Server command (say hi, op <name>, stop...) — Enter to send", id="command")
        yield Footer()

    def on_mount(self) -> None:
        self.title = self.cfg.title or self.TITLE
        self.sub_title = f"launcher v{__version__}"
        for problem in self.cfg.validate():
            self.log_msg(f"launcher.json: {problem}", "red")
        self.cfg.server_path.mkdir(parents=True, exist_ok=True)
        self.log_msg(f"Server folder: {self.cfg.server_path}")
        self.log_msg("F5 start · F6 stop · F8 backup · F2 settings · Ctrl+Q quit")
        self.refresh_info()
        self._update_buttons()
        self.set_interval(30, self._render_status, name="uptime")

    # ------------------------------------------------------------------ helpers
    def _q(self, selector, expect_type=None):
        # Always query the main screen, even while a modal dialog is on top.
        screen = self.screen_stack[0] if self.screen_stack else self.screen
        return screen.query_one(selector, expect_type) if expect_type else screen.query_one(selector)

    def log_msg(self, msg: str, style: str = "cyan") -> None:
        text = Text(f"[launcher] {msg}", style=style)
        self._q("#console", RichLog).write(text)
        if self.session_log:
            self.session_log.write(f"[launcher] {msg}")

    def log_threadsafe(self, msg: str) -> None:
        self.call_from_thread(self.log_msg, msg)

    def server_line(self, line: str) -> None:
        style = ""
        if "/ERROR]" in line or "Exception" in line:
            style = "red"
        elif "/WARN]" in line:
            style = "yellow"
        elif "Done (" in line:
            style = "bold green"
        self._q("#console", RichLog).write(Text(line, style=style))
        if self.session_log:
            self.session_log.write(line)
        if self.saved_event and ("Saved the game" in line or "Saved the world" in line):
            self.saved_event.set()
        if "Done (" in line:
            self._update_buttons()

    def progress(self, done: int, total: int, label: str) -> None:
        """Progress callback used from worker threads."""
        now = time.monotonic()
        if done < total and now - self._last_progress < 0.1:
            return
        self._last_progress = now
        self.call_from_thread(self._show_progress, done, total, label)

    def _show_progress(self, done: int, total: int, label: str) -> None:
        bar = self._q("#progress", ProgressBar)
        lab = self._q("#progress-label", Label)
        bar.remove_class("hidden")
        lab.remove_class("hidden")
        lab.update(f"{label}: {done / 1048576:.1f} MB")
        bar.update(total=total or None, progress=done)

    def _hide_progress(self) -> None:
        self._q("#progress", ProgressBar).add_class("hidden")
        self._q("#progress-label", Label).add_class("hidden")

    def _update_buttons(self) -> None:
        if not self.is_running or not self.screen_stack:
            return
        running = bool(self.server and self.server.running)
        self._q("#start", Button).disabled = running or self.loop_active
        self._q("#stop", Button).disabled = not (running or self.loop_active)
        self._q("#restart", Button).disabled = not running
        self._q("#install_java", Button).disabled = running
        self._q("#install_7zip", Button).disabled = False
        self._q("#eula", Button).display = not mojang.eula_accepted(self.cfg.server_path)
        self._render_status()

    def _render_status(self) -> None:
        i = self.info
        running = bool(self.server and self.server.running)
        if running:
            up = int(time.monotonic() - self.server.started_at)
            state = f"[b green]RUNNING[/] ({up // 3600}h{up % 3600 // 60:02d}m)"
        elif self.loop_active:
            state = "[b yellow]STARTING / RESTARTING[/]"
        else:
            state = "[b red]STOPPED[/]"
        installed = i.get("installed") or "[red]not installed[/]"
        latest = i.get("latest", "…")
        if i.get("installed") and i.get("latest_id") and i["installed"] != i["latest_id"]:
            latest = f"[yellow]{latest} (update available)[/]"
        req = i.get("java_required")
        jrt = i.get("java")
        if jrt:
            java_line = f"{jrt.major} ({jrt.source})"
            if req and jrt.major < req:
                java_line = f"[red]{java_line} < {req} required[/]"
        else:
            java_line = f"[red]not found[/] (needs {req or '?'})"
        seven = i.get("7zip") or "[yellow]not installed[/] (zip fallback)"
        eula = "[green]accepted[/]" if mojang.eula_accepted(self.cfg.server_path) else "[red]not accepted[/]"
        backups = backup.list_backups(self.cfg.backup_path)
        last = datetime.fromtimestamp(backups[0].stat().st_mtime).strftime("%Y-%m-%d %H:%M") if backups else "none"
        self._q("#status", Static).update(
            f"Server:    {state}\n"
            f"Installed: {installed}\n"
            f"Latest:    {latest}\n"
            f"Java:      {java_line}\n"
            f"7-Zip:     {seven}\n"
            f"EULA:      {eula}\n"
            f"Backups:   {len(backups)} (last {last})\n"
            f"Memory:    {escape(self.cfg.memory)} · restart: {self.cfg.auto_restart}"
        )

    # ------------------------------------------------------------------ info refresh
    @work(thread=True, group="info")
    def refresh_info(self) -> None:
        cfg = self.cfg
        jar = cfg.server_path / "server.jar"
        info = dict(self.info)
        info["installed"] = mojang.installed_version(jar)
        local = mojang.installed_info(jar) or {}
        info["java_required"] = local.get("java_version")
        try:
            manifest = mojang.fetch_manifest()
            vid = mojang.resolve_version_id(manifest, cfg.version, cfg.channel)
            info["latest_id"] = vid
            info["latest"] = vid if cfg.version.lower() == "latest" else f"{vid} (pinned)"
            info["manifest"] = manifest
        except Exception as exc:  # offline is fine, we can still start
            info["latest"] = "offline?"
            self.log_threadsafe(f"Could not reach Mojang: {exc}")
        rt, _all = java.find_java(cfg.tools_path, info.get("java_required"), cfg.java_path)
        info["java"] = rt or (_all[0] if _all else None)
        sz = sevenzip.find_executable(cfg.tools_path, prefer_gui=cfg.backup_tool != "7z")
        if sz:
            ver = sevenzip.installed_version(cfg.tools_path)
            info["7zip"] = f"{ver} ({sz.name})" if ver else f"system ({sz.name})"
        else:
            info["7zip"] = None
        self.info = info
        self.call_from_thread(self._update_buttons)

    # ------------------------------------------------------------------ actions
    def _guard(self) -> bool:
        if self.busy:
            self.notify("Another task is running, please wait.", severity="warning")
            return False
        return True

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        action = event.button.id
        if action and hasattr(self, f"action_{action}"):
            getattr(self, f"action_{action}")()

    def action_start(self) -> None:
        if self.loop_active or (self.server and self.server.running):
            self.notify("Server is already running.")
            return
        if not self._guard():
            return
        self.server_loop()

    def action_stop(self) -> None:
        self.cancel_restart = True
        self.restart_requested = False
        if self.server and self.server.running:
            self.log_msg("Stopping server (sending 'stop')...", "yellow")
            self._stop_worker()
        elif self.loop_active:
            self.log_msg("Auto-restart cancelled.", "yellow")

    @work(group="stop")
    async def _stop_worker(self) -> None:
        if self.server:
            await self.server.stop()

    def action_restart(self) -> None:
        if self.server and self.server.running:
            self.restart_requested = True
            self.log_msg("Restarting server...", "yellow")
            self._stop_worker()

    def action_backup(self) -> None:
        if self._guard():
            self.backup_worker()

    def action_check_updates(self) -> None:
        if self._guard():
            self.update_worker(interactive=True)

    def action_install_7zip(self) -> None:
        if self._guard():
            self.install_7zip_worker()

    def action_install_java(self) -> None:
        if self._guard():
            self.install_java_worker()

    def action_eula(self) -> None:
        self.eula_worker()

    def action_settings(self) -> None:
        def done(new: Config | None) -> None:
            if new is None:
                return
            if self.server and self.server.running and new.server_dir != self.cfg.server_dir:
                self.notify("Server folder change applies after the server stops.", severity="warning")
            new.save()
            self.cfg = new
            self.log_msg("Settings saved to launcher.json")
            self.refresh_info()

        self.push_screen(SettingsScreen(self.cfg), done)

    async def action_quit(self) -> None:
        if (self.server and self.server.running) or self.loop_active:
            self.quit_worker()
        else:
            self.exit()

    @work(group="quit")
    async def quit_worker(self) -> None:
        if not await self.push_screen_wait(ConfirmScreen("The server is running. Stop it safely and quit?", "Stop & quit", "Cancel")):
            return
        self.cancel_restart = True
        self.restart_requested = False
        if self.server and self.server.running:
            self.log_msg("Stopping server before quitting...", "yellow")
            await self.server.stop()
        self.exit()

    @on(Input.Submitted, "#command")
    async def _command(self, event: Input.Submitted) -> None:
        cmd = event.value.strip()
        event.input.value = ""
        if not cmd:
            return
        if not (self.server and self.server.running):
            self.notify("Server is not running.", severity="warning")
            return
        self._q("#console", RichLog).write(Text(f"> {cmd}", style="bold magenta"))
        if cmd.lstrip("/").lower() == "stop":
            self.cancel_restart = True
        await self.server.send(cmd)

    # ------------------------------------------------------------------ workers
    async def _confirm(self, message: str, yes: str = "Yes", no: str = "No") -> bool:
        return bool(await self.push_screen_wait(ConfirmScreen(message, yes, no)))

    @work(group="ops")
    async def eula_worker(self) -> None:
        await self._ensure_eula()
        self._update_buttons()

    async def _ensure_eula(self) -> bool:
        if mojang.eula_accepted(self.cfg.server_path):
            return True
        ok = await self._confirm(
            "Minecraft requires you to accept the Minecraft EULA before the server can run.\n\n"
            f"Read it at: {mojang.EULA_URL}\n\nDo you accept the Minecraft EULA?",
            "I accept", "Cancel",
        )
        if ok:
            mojang.accept_eula(self.cfg.server_path)
            self.log_msg("EULA accepted (eula.txt written).", "green")
        else:
            self.log_msg("EULA not accepted: the server cannot start.", "red")
        return ok

    async def _ensure_java(self, required: int) -> java.JavaRuntime | None:
        rt, detected = await asyncio.to_thread(java.find_java, self.cfg.tools_path, required, self.cfg.java_path)
        if rt:
            return rt
        found = ", ".join(f"Java {d.major}" for d in detected) or "none"
        if not await self._confirm(
            f"This Minecraft version needs Java {required} or newer (found: {found}).\n\n"
            f"Download Eclipse Temurin {required} JRE from adoptium.net into tools/java? (~50 MB, no admin rights needed)",
            "Download", "Cancel",
        ):
            self.log_msg(f"Java {required} is required. Install it or set java_path in Settings.", "red")
            return None
        return await self._install_java(required)

    async def _install_java(self, major: int) -> java.JavaRuntime | None:
        self.log_msg(f"Downloading Eclipse Temurin {major} JRE ({platform.system()} {platform.machine()})...")
        try:
            rt = await asyncio.to_thread(java.install_temurin, major, self.cfg.tools_path, self.progress)
        except Exception as exc:
            self.log_msg(f"Java install failed: {exc}", "red")
            return None
        finally:
            self._hide_progress()
        self.log_msg(f"Installed {rt}", "green")
        return rt

    async def _update(self, interactive: bool) -> bool:
        """Download/upgrade server.jar. Returns False if the server cannot start."""
        cfg = self.cfg
        jar = cfg.server_path / "server.jar"
        installed = mojang.installed_version(jar)
        try:
            manifest = await asyncio.to_thread(mojang.fetch_manifest)
            vid = mojang.resolve_version_id(manifest, cfg.version, cfg.channel)
            if installed == vid:
                self.log_msg(f"Server is up to date ({vid}).", "green")
                return True
            release = await asyncio.to_thread(mojang.get_release, manifest, vid)
        except Exception as exc:
            if installed:
                self.log_msg(f"Update check failed ({exc}); starting installed {installed}.", "yellow")
                return True
            self.log_msg(f"Cannot download the server: {exc}", "red")
            return False

        if installed:
            if not interactive and not cfg.check_updates_on_start:
                return True
            if not await self._confirm(
                f"Minecraft {release.id} is available (installed: {installed}).\n\n"
                "A backup of the world is made before updating. Worlds cannot be safely downgraded afterwards.\n\nUpdate now?",
                "Update", "Skip",
            ):
                self.log_msg(f"Update to {release.id} skipped.")
                return True
            await self._backup()
            self._backed_up = True
        self.log_msg(f"Downloading Minecraft server {release.id} (needs Java {release.java_major})...")
        try:
            await asyncio.to_thread(mojang.download_server, release, jar, self.progress)
        except Exception as exc:
            self.log_msg(f"Download failed: {exc}", "red")
            return installed is not None
        finally:
            self._hide_progress()
        self.log_msg(f"server.jar {release.id} downloaded and SHA-1 verified.", "green")
        self.refresh_info()
        return True

    @work(group="ops")
    async def update_worker(self, interactive: bool = True) -> None:
        self.busy = True
        try:
            await self._update(interactive)
        finally:
            self.busy = False

    async def _backup(self) -> None:
        running = bool(self.server and self.server.running)
        if running:
            # Flush the world to disk and pause autosave during the copy (Minecraft Wiki recommendation).
            self.saved_event = asyncio.Event()
            await self.server.send("save-off")
            await self.server.send("save-all flush")
            try:
                await asyncio.wait_for(self.saved_event.wait(), 120)
            except asyncio.TimeoutError:
                self.log_msg("Did not see 'Saved the game', backing up anyway.", "yellow")
            self.saved_event = None
        try:
            await asyncio.to_thread(backup.create_backup, self.cfg, self.log_threadsafe)
        except Exception as exc:
            self.log_msg(f"Backup failed: {exc}", "red")
        finally:
            if running and self.server and self.server.running:
                await self.server.send("save-on")
            self._render_status()

    @work(group="ops")
    async def backup_worker(self) -> None:
        self.busy = True
        try:
            await self._backup()
        finally:
            self.busy = False

    @work(group="ops")
    async def install_7zip_worker(self) -> None:
        self.busy = True
        try:
            rel = await asyncio.to_thread(sevenzip.latest_release)
            current = sevenzip.installed_version(self.cfg.tools_path)
            if current == rel.tag and not await self._confirm(f"7-Zip {rel.tag} is already installed. Reinstall?"):
                return
            self.log_msg(f"Downloading 7-Zip {rel.tag} from the official release...")
            exe = await asyncio.to_thread(sevenzip.install, self.cfg.tools_path, self.progress, rel)
            self.log_msg(f"7-Zip {rel.tag} ready: {exe}", "green")
        except Exception as exc:
            self.log_msg(f"7-Zip install failed: {exc}", "red")
        finally:
            self._hide_progress()
            self.busy = False
            self.refresh_info()

    @work(group="ops")
    async def install_java_worker(self) -> None:
        self.busy = True
        try:
            required = self.info.get("java_required")
            if not required:
                try:
                    manifest = await asyncio.to_thread(mojang.fetch_manifest)
                    vid = mojang.resolve_version_id(manifest, self.cfg.version, self.cfg.channel)
                    required = (await asyncio.to_thread(mojang.get_release, manifest, vid)).java_major
                except Exception:
                    required = 25
            if await self._confirm(f"Download Eclipse Temurin {required} JRE into tools/java?", "Download", "Cancel"):
                await self._install_java(required)
        finally:
            self.busy = False
            self.refresh_info()

    @work(group="server")
    async def server_loop(self) -> None:
        self.loop_active = True
        self.cancel_restart = False
        crashes: deque[float] = deque()
        first = True
        try:
            while True:
                self._update_buttons()
                self.busy = True
                try:
                    cmd = await self._prepare(full=first)
                finally:
                    self.busy = False
                if cmd is None:
                    return
                first = False
                header = (f"=== MINECRAFT SERVER SESSION ===\nVersion: {self.info.get('installed')}\n"
                          f"Started: {datetime.now():%Y-%m-%d %H:%M:%S}\nCommand: {' '.join(cmd)}")
                self.session_log = SessionLog(self.cfg.logs_path, self.cfg.max_logs, header)
                self.log_msg("Starting: " + " ".join(cmd), "green")
                self.server = ServerProcess(cmd, self.cfg.server_path, self.server_line)
                try:
                    await self.server.start()
                except OSError as exc:
                    self.log_msg(f"Could not start Java: {exc}", "red")
                    return
                self._update_buttons()
                self._q("#command", Input).focus()
                code = await self.server.wait()
                reason = "normal" if code == 0 else f"exit_code_{code}"
                self.log_msg(f"Server exited with code {code}.", "green" if code == 0 else "red")
                if code != 0 and not mojang.eula_accepted(self.cfg.server_path):
                    self.log_msg("Hint: the EULA has not been accepted.", "yellow")
                self.session_log.close(reason)
                self.log_msg(f"Session log saved to {self.session_log.path}")
                self.session_log = None
                self._update_buttons()

                if self.restart_requested:
                    self.restart_requested = False
                    continue
                mode = self.cfg.auto_restart
                should = mode == "always" or (mode == "crash" and code != 0)
                if self.cancel_restart or not should:
                    return
                now = time.monotonic()
                crashes.append(now)
                while crashes and now - crashes[0] > CRASH_WINDOW:
                    crashes.popleft()
                if self.cfg.max_restarts and len(crashes) > self.cfg.max_restarts:
                    self.log_msg(f"Server stopped {len(crashes)} times in 10 minutes; auto-restart disabled to avoid a crash loop.", "red")
                    return
                for remaining in range(self.cfg.restart_delay, 0, -1):
                    if self.cancel_restart:
                        self.log_msg("Auto-restart cancelled.", "yellow")
                        return
                    if remaining <= 5 or remaining % 5 == 0:
                        self.log_msg(f"Restarting in {remaining}s... (F6 to cancel)", "yellow")
                    await asyncio.sleep(1)
                if self.cancel_restart:
                    return
        finally:
            self.loop_active = False
            self.busy = False
            self._update_buttons()

    async def _prepare(self, full: bool) -> list[str] | None:
        """Everything that must happen before launching java. Returns the command or None."""
        cfg = self.cfg
        cfg.server_path.mkdir(parents=True, exist_ok=True)
        jar = cfg.server_path / "server.jar"
        self._backed_up = False
        if full or not jar.is_file():
            if not await self._update(interactive=False) or not jar.is_file():
                return None
        info = mojang.installed_info(jar) or {}
        required = int(info.get("java_version") or 8)
        rt = await self._ensure_java(required)
        if not rt:
            return None
        self.info["java"] = rt
        self.info["java_required"] = required
        self.info["installed"] = mojang.installed_version(jar)
        if full and cfg.backup_on_start and not self._backed_up:
            await self._backup()
        if not await self._ensure_eula():
            return None
        return build_command(cfg, rt.path, rt.major, jar)


def run(cfg: Config | None = None) -> None:
    if os.name == "nt":
        os.system("")  # enable VT processing on old consoles
    LauncherApp(cfg).run()
