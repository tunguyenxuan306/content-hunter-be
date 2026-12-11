"""Run migrations once, then supervise Uvicorn, one solo worker and locked Beat."""
from __future__ import annotations
import os, signal, subprocess, sys, time
import threading

children: dict[str, subprocess.Popen] = {}
stopping = False
stop_event = threading.Event()
def stop(_sig, _frame):
    global stopping
    stopping = True
    stop_event.set()

def spawn(role, command):
    print(f"Starting {role}: {command[0]} {command[1]}", flush=True)
    options = {"env": os.environ.copy()}
    if os.name != "nt" and role in {"worker", "beat"}:
        options["start_new_session"] = True
    return subprocess.Popen(command, **options)

def kill_process_group(proc):
    # Worker/Beat wrappers and their Celery children share this group. If a
    # wrapper was killed abruptly, reap its orphaned child before restarting.
    if os.name == "nt":
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass

def terminate_all():
    for proc in children.values():
        if proc.poll() is None: proc.terminate()
    deadline = time.monotonic() + 25
    for proc in children.values():
        if proc.poll() is None:
            try: proc.wait(max(0, deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait()
                kill_process_group(proc)

def main():
    global children
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
    migration = subprocess.run([sys.executable, "-m", "scripts.safe_migrate"], check=False)
    if migration.returncode:
        raise SystemExit(f"Safe migration gate failed with exit code {migration.returncode}; services were not started")
    if stopping: return
    port = os.getenv("PORT", "8000")
    commands = {
        "web": [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", port, "--no-access-log"],
        "worker": [sys.executable, "-m", "scripts.run_worker_with_lock"],
        "beat": [sys.executable, "-m", "scripts.run_beat_with_lock"],
    }
    backoff = {"worker": 1, "beat": 1}
    try:
        for role, cmd in commands.items(): children[role] = spawn(role, cmd)
        while not stopping:
            web = children["web"]
            if web.poll() is not None:
                raise SystemExit(f"Uvicorn exited with status {web.returncode}; shutting down stack")
            for role in ("worker", "beat"):
                proc = children[role]
                if proc.poll() is not None:
                    kill_process_group(proc)
                    print(f"{role} exited with status {proc.returncode}; restarting in {backoff[role]}s", flush=True)
                    stop_event.wait(backoff[role]); backoff[role] = min(backoff[role]*2, 30)
                    if not stopping: children[role] = spawn(role, commands[role])
                elif proc.poll() is None: backoff[role] = 1
            time.sleep(1)
    finally:
        terminate_all()

if __name__ == "__main__": main()
