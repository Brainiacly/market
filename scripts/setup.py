# /scripts/setup.py
"""Create a local environment and install pinned dependencies."""
import os
import subprocess
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def python_path(root, platform):
    return root / '.venv' / ('Scripts/python.exe' if platform == 'nt' else 'bin/python')


def main():
    venv.EnvBuilder(with_pip=True).create(ROOT / '.venv')
    subprocess.run([str(python_path(ROOT, os.name)), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)


if __name__ == '__main__':
    main()
