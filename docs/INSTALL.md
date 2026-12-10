# Installation

Windows: Python 3.13 x64, Node.js 22.16 or later within major version 22, MySQL Server 8.0/8.4, `mysql.exe` and `mysqldump.exe` available. Use the existing `.env`; install dependencies with `py -3.13 scripts/setup.py`, then `npm ci`, then `.venv\Scripts\python.exe -m playwright install chromium firefox webkit` if needed. `start-all.ps1` performs these checks and opens the local site when healthy. For a fresh installation, follow DATABASE.md before starting. This build was not executed on a Windows/MySQL host.
