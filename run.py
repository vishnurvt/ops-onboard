# This launcher uses the active Python interpreter for both local interfaces. It seeds
# deterministic demo data first, then supervises Streamlit and FastAPI together so developers
# need only one startup command.

"""Start both local interfaces with the current interpreter; Ctrl+C stops both."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path


# Resolve the project root independently of the current directory, initialize data, and launch
# both child services. If a service exits or the user interrupts, terminate remaining children
# and wait with a bounded forced-stop fallback.
def main() -> int:
    root = Path(__file__).resolve().parent
    api_port, workspace_port = os.environ.get("API_PORT", "8000"), os.environ.get("WORKSPACE_PORT", "8501")
    commands = [
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", workspace_port],
        [sys.executable, "-m", "uvicorn", "ops_onboard.api:app", "--host", "127.0.0.1", "--port", api_port],
    ]
    processes = []
    try:
        subprocess.run([sys.executable, "-m", "ops_onboard", "demo"], cwd=root, check=True)
        for command in commands:
            processes.append(subprocess.Popen(command, cwd=root))  # noqa: S603 - fixed commands
        print(f"Workspace: http://127.0.0.1:{workspace_port} | API explorer: http://127.0.0.1:{api_port}/docs", flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        return next((p.returncode for p in processes if p.returncode), 0)
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
