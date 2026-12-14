"""Drive the Textual app with a stub server (no Java, no network, no EULA)."""
import sys
import time
from pathlib import Path

import pytest

from conftest import make_fake_jar, make_world
from mc_launcher import java, mojang, tui
from mc_launcher.tui import ConfirmScreen, LauncherApp
from textual.widgets import RichLog

FAKE = Path(__file__).with_name("fake_server.py")


def console(app) -> str:
    return "\n".join(str(line.text) for line in app.query_one("#console", RichLog).lines)


async def wait_for(pilot, pred, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        await pilot.pause(0.1)
    raise AssertionError("timed out\n" + console(pilot.app)[-2000:])


@pytest.fixture
def stubbed(cfg, monkeypatch):
    """Stub server.jar, Java and network; the 'server' is tests/fake_server.py."""
    make_fake_jar(cfg.server_path / "server.jar")
    make_world(cfg.server_path)
    monkeypatch.setattr(tui.mojang, "fetch_manifest", lambda: (_ for _ in ()).throw(OSError("offline in tests")))
    rt = java.JavaRuntime(Path(sys.executable), 25, "managed")
    monkeypatch.setattr(tui.java, "find_java", lambda *a, **k: (rt, [rt]))
    monkeypatch.setattr(tui, "build_command", lambda *a, **k: [sys.executable, "-u", str(FAKE)])
    monkeypatch.setattr(tui.sevenzip, "find_executable", lambda *a, **k: None)
    return cfg


async def test_eula_decline_blocks_start(stubbed):
    app = LauncherApp(stubbed)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("f5")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        await pilot.click("#no")
        await wait_for(pilot, lambda: not app.loop_active)
        assert app.server is None
        assert "EULA not accepted" in console(app)
        assert not mojang.eula_accepted(stubbed.server_path)


async def test_start_command_backup_stop(stubbed, monkeypatch):
    monkeypatch.setattr(tui.mojang, "eula_accepted", lambda _d: True)
    app = LauncherApp(stubbed)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("f5")
        await wait_for(pilot, lambda: "Done (" in console(app))
        assert "Backup complete" in console(app)  # backup_on_start
        app.query_one("#command").value = "say hi"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "echo say hi" in console(app))
        await pilot.press("f8")  # live backup: save-off / save-all flush / save-on
        await wait_for(pilot, lambda: console(app).count("Backup complete") >= 2 and "save-on ok" in console(app))
        await pilot.press("f6")
        await wait_for(pilot, lambda: not app.loop_active)
        assert "Server exited with code 0" in console(app)
    assert len(list(stubbed.backup_path.glob("*.zip"))) == 2
    logs = list(stubbed.logs_path.glob("server_session_*.log"))
    assert len(logs) == 1 and "echo say hi" in logs[0].read_text()


async def test_crash_auto_restart_then_stop(stubbed, monkeypatch):
    monkeypatch.setattr(tui.mojang, "eula_accepted", lambda _d: True)
    stubbed.backup_on_start = False
    app = LauncherApp(stubbed)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("f5")
        await wait_for(pilot, lambda: "Done (" in console(app))
        await app.server.send("crash")
        await wait_for(pilot, lambda: console(app).count("Done (") >= 2, timeout=30)
        assert "Server exited with code 1" in console(app)
        await pilot.press("f6")
        await wait_for(pilot, lambda: not app.loop_active)
        assert console(app).count("Done (") == 2
