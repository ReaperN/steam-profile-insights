"""Virtual-environment creation and startup helpers."""

import os
import subprocess
import sys
from pathlib import Path

VENV_DIR = "venv"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PYTHON_BIN = (
    os.path.join(VENV_DIR, "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(VENV_DIR, "bin", "python")
)


def create_venv() -> None:
    """Create the project's virtual environment."""
    print("Creating virtual environment...")
    subprocess.check_call([sys.executable, "-m", "venv", VENV_DIR])


def install_packages() -> None:
    """Install the project and its runtime dependencies."""
    print("Installing required packages...")
    subprocess.check_call([PYTHON_BIN, "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call(
        [PYTHON_BIN, "-m", "pip", "install", str(PROJECT_ROOT)]
    )


def restart_in_venv() -> None:
    """Replace the current process with the virtual-environment interpreter."""
    print("Restarting script inside virtual environment...")
    os.execv(PYTHON_BIN, [PYTHON_BIN] + sys.argv)


def in_venv() -> bool:
    """Return whether the current interpreter runs inside a virtual environment."""
    return sys.prefix != sys.base_prefix


def bootstrap() -> None:
    """Ensure isolation is active before the application starts."""
    skip_bootstrap = "--no-venv" in sys.argv or os.getenv("NO_VENV_BOOTSTRAP") == "1"
    if not in_venv() and not skip_bootstrap:
        if not os.path.exists(VENV_DIR):
            create_venv()
            install_packages()
        restart_in_venv()
    if in_venv():
        print("Virtual environment active - script is running in isolation.")
    else:
        print("Virtual-environment bootstrap skipped.")
