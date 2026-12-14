"""Stand-in for the Minecraft server console, used by the tests (no Java, no EULA)."""
import sys

print("[00:00:00] [Server thread/INFO]: Starting minecraft server version test", flush=True)
print('[00:00:01] [Server thread/INFO]: Done (1.000s)! For help, type "help"', flush=True)
for line in sys.stdin:
    cmd = line.strip()
    if cmd == "save-all flush":
        print("[00:00:02] [Server thread/INFO]: Saved the game", flush=True)
    elif cmd in ("save-off", "save-on"):
        print(f"[00:00:02] [Server thread/INFO]: {cmd} ok", flush=True)
    elif cmd == "stop":
        print("[00:00:03] [Server thread/INFO]: Stopping server", flush=True)
        sys.exit(0)
    elif cmd == "crash":
        print("[00:00:03] [Server thread/ERROR]: simulated crash", flush=True)
        sys.exit(1)
    else:
        print(f"[00:00:02] [Server thread/INFO]: echo {cmd}", flush=True)
