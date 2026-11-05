# This launcher uses the active Python interpreter for both local interfaces. It seeds
# deterministic demo data first, then supervises Streamlit and FastAPI together so developers
# need only one startup command.

"""Start both local interfaces with the current interpreter; Ctrl+C stops both."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path


# Resolve the project root independently of the current directory, initialize data, and launch
# both child services. If a service exits or the user interrupts, terminate remaining children
# and wait with a bounded forced-stop fallback.
def main() -> int:
    root = Path(__file__).resolve().parent
    commands = [
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", "8501"],
        [sys.executable, "-m", "uvicorn", "airportops.api:app", "--host", "127.0.0.1", "--port", "8000"],
    ]
    processes = []
    try:
        subprocess.run([sys.executable, "-m", "airportops", "demo"], cwd=root, check=True)
        for command in commands:
            processes.append(subprocess.Popen(command, cwd=root))
        print("Dashboard: http://127.0.0.1:8501 | API docs: http://127.0.0.1:8000/docs", flush=True)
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
