# Market Mirror

Educational buy-versus-rent-and-invest simulator — CSC686 capstone.

This is a development release, not a certified production deployment. It uses Python/FastAPI, MySQL 8.4 with SQLAlchemy Core, PyTorch, and plain HTML/CSS/JavaScript. No synthetic market data is included in the production database. On first start the scheduler attempts to download and validate public market data; comparisons become available only when the required observations are present. Public comparisons use prepared historical values, approved reconstructions and published projections; unsupported future results are refused rather than fabricated. Forecast publication remains subject to model qualification and independent tests.

## Start here

1. Read [installation and build](docs/INSTALL.md) for Windows, macOS, and Linux, from ZIP or GitHub.
2. Install Python 3.13 (64-bit), Node.js 22, MySQL 8.4 and its command-line tools; Git is optional for ZIP installs.
3. From the extracted/cloned project directory, run `python scripts/setup.py` (on Windows use `py -3.13 scripts/setup.py`).
4. Follow [database installation](docs/DATABASE.md), fill `.env`, install npm dependencies and Playwright browsers as described in INSTALL.md.
5. Launch `.venv\Scripts\python.exe start.py` on Windows or `.venv/bin/python start.py` on macOS/Linux.
6. Only after all mandatory checks and acceptance requirements pass, open `http://127.0.0.1:8000`. The first data refresh runs separately. Check Model & Data for coverage.

MySQL 8.4, Node.js 22, npm test dependencies and Playwright browser engines are required. No frontend bundler, GPU or manually downloaded CSV is required. The ZIP includes an unconfigured `.env`; a GitHub checkout uses `.env.example`. Startup is currently blocked by outstanding acceptance requirements and unavailable live integration evidence.

## Forecast publication policy

Each required series is limited to floor(longest continuous verified monthly history × 15/12), capped at 180 future months. Reconstructed observations do not count. The earliest required-series endpoint limits complete comparisons. This is a ceiling, not a guarantee of forecast accuracy; model qualification and stress tests still apply. Historical comparisons are not limited by the future horizon.

For an existing installation, stop the application, back up the project and database, and copy the updated files into the project. Restart normally and select Admin → Prepare data → Download and prepare data. Train a fresh candidate under the current policy; no database reset is required. If publication fails, inspect the preparation summary and alerts; do not bypass the model tests.

## Documentation

- [Installation, build, supported host computers](docs/INSTALL.md)
- [MySQL database setup and environment settings](docs/DATABASE.md)
- [Frontend implementation](docs/FRONTEND.md)
- [Backend implementation, API, database, ML and calculations](docs/BACKEND.md)
- [Operations, maintenance and recovery](docs/OPERATIONS.md)
- [Requirements traceability and verification](docs/VERIFICATION.md)
- [References and code attribution](docs/REFERENCES.md)
- [Design diagrams](docs/diagrams/index.html) — PNG, SVG and editable Graphviz/sequence sources.

## Data and privacy

Sources: Zillow Research, Freddie Mac PMMS via FRED, BLS CPI via FRED, and Robert Shiller's historical price/dividend dataset. Market values are estimates of typical metro homes/rents, not listings or lending offers. Verify provider terms before redistributing data. Public scenarios are not persisted; downloaded reports are created in memory. Survey responses contain only an answer and a timestamp (plus internal ID).

The application is educational and does not determine eligibility, recommend a loan or guarantee future returns.

### Forecast recovery update
Stop the site, keep MySQL running, and back up the project and database before extracting replacement files. Download and prepare data first. New optional inputs: gas (GASREGW), dollar (DTWEXBGS), treasury10 (GS10); select them in Train. Run Automatic Set Settings only if desired; it is not a prerequisite. Train a **new** five-output model, test, and deploy only after eligibility. Obsolete baseline artifacts are excluded from current model preparation and deployment; keep them archived for audit. New models use a training-only geometric growth baseline for home/rent. Gas and dollar changes are relative changes, yield changes percentage points. No direct gas surcharge or mortgage payment offset is applied. Unknown future indicators are masked, not fabricated. Mortgage/CPI remain labeled assumptions; forecasting mortgage-rate changes is separate future work.
Gap training is available in Admin. Set the maximum total epochs and choose Train / resume gaps, or Start fresh gap attempt to reset initialization. Old pre-checkpoint attempts cannot resume. A data/configuration mismatch requires a fresh attempt. CPI reconstruction learns deviations from local interpolation and publishes only qualified estimates.

### Bounded shared market preparation
Download and prepare data automatically runs short-gap training (up to 300 epochs, early stopping) and reconstructs qualified historical gaps before refreshing projections. Longer leading gaps use a small custom LSTM on overlapping verified proxy changes or a validated statistical proxy; U.S. monthly rent CPI (BLS/FRED CUSR0000SEHA) is a proxy, not San Diego rent. Up to five earlier years are evaluated in 12-month increments, not guaranteed. Internal short gaps may use validated linear interpolation. Raw observations remain intact; estimated values never enter predictive weight fitting. The initial future publication horizon is 12 or 24 months, depending on independent evidence; the absolute 12:15 ratio/180-month ceiling remains. Longer future validation (36–60 months) requires additional independent evidence and is not enabled in this release. Legacy zero-growth models must be retrained and retested. Forecast outputs are qualified and published independently. Failed outputs stay unavailable; comparisons require every relevant series. The LSTM is preferred when it qualifies; separately qualified statistical fallbacks are labeled. No automatic Predictive Engine training occurs unless previously enabled. Inspect Model & data and Admin Data readiness for actual coverage, methods and counts.

### Model operations in the administrator app
Use Admin → Prepare data → Historical Gap Engine to train/resume, start a fresh gap attempt, or rebuild prepared data without short-gap retraining. Use Admin → Train to train a new candidate or resume a saved candidate’s best checkpoint. Resume creates a separate candidate using the original verified snapshot and optimizer state; test it before deployment. No PowerShell model commands are required.
