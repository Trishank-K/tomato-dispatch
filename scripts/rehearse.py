"""Run a standalone black-box client against a fresh local server process."""

import subprocess
import sys

from scripts.sandbox import sandbox

if __name__ == "__main__":
    with sandbox(isolate=True) as url:
        subprocess.run(
            [sys.executable, "-m", "scripts.contract", url], check=True, timeout=90
        )
