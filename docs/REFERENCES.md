# References and technical attribution

The reconstructed application code was authored for this project; these references identify the documented techniques and external services, not claims that their examples were copied. Review licenses and provider terms before release. Accessed December 2, 2026 where checked; other official links are implementation reading references and not a claim of live verification.

## Architecture and programming

- Gamma, E., Helm, R., Johnson, R., & Vlissides, J. (1994). *Design patterns: Elements of reusable object-oriented software*. Addison-Wesley. Adapter, Strategy, Factory Method and Facade concepts.
- Fowler, M. (2002). *Patterns of enterprise application architecture*. Addison-Wesley. Repository, service and data layer separation. https://martinfowler.com/eaaCatalog/repository.html
- SQLAlchemy. (n.d.). *MySQL and MariaDB dialect*. https://docs.sqlalchemy.org/en/20/dialects/mysql.html — `config.py`, repository and CRUD.
- SQLAlchemy. (n.d.). *Working with engines and connections*. https://docs.sqlalchemy.org/en/20/core/connections.html — transaction scope.
- Oracle. (n.d.). *MySQL 8.4 reference manual*. https://dev.mysql.com/doc/refman/8.4/en/ — server, privileges, backups.
- FastAPI. (n.d.). *Documentation*. https://fastapi.tiangolo.com/ — API routing, dependency isolation, testing.
- Pydantic. (n.d.). *Documentation*. https://docs.pydantic.dev/ — input validation.
- Python Software Foundation. (n.d.). *Python documentation*. https://docs.python.org/3/ — setup, virtual environments, process management.
- Mozilla. (n.d.). *MDN Web Docs*. https://developer.mozilla.org/ — HTML, CSS, JavaScript modules, Fetch, SVG, accessibility.
- Nielsen, J. (2006). *F-shaped pattern for reading web content*. Nielsen Norman Group. https://www.nngroup.com/articles/f-shaped-pattern-reading-web-content-discovered/ — prioritizing headings and key information while preserving meaningful content.
- World Wide Web Consortium. (2018). *Web Content Accessibility Guidelines (WCAG) 2.1*. https://www.w3.org/TR/WCAG21/ — acceptance target.

## Machine learning and testing

- Hochreiter, S., & Schmidhuber, J. (1997). Long short-term memory. *Neural Computation, 9*(8), 1735–1780. https://doi.org/10.1162/neco.1997.9.8.1735
- PyTorch. (n.d.). *LSTM*. https://docs.pytorch.org/docs/stable/generated/torch.nn.LSTM.html — LSTM implementation.
- PyTorch. (n.d.). *Adam*. https://docs.pytorch.org/docs/stable/generated/torch.optim.Adam.html — optimization.
- Hyndman, R. J., & Athanasopoulos, G. (2021). *Forecasting: Principles and practice* (3rd ed.). OTexts. https://otexts.com/fpp3/ — temporal validation, baseline and forecast accuracy.
- pandas. (n.d.). *Documentation*. https://pandas.pydata.org/docs/ — monthly time-series alignment.
- pytest. (n.d.). *Documentation*. https://docs.pytest.org/ — regression suite.
- Coverage.py. (n.d.). *Branch coverage measurement*. https://coverage.readthedocs.io/en/latest/branch.html — branch acceptance gate.
- Node.js. (n.d.). *Test runner*. https://nodejs.org/api/test.html — JS tests and coverage.
- Microsoft. (n.d.). *Playwright for Python*. https://playwright.dev/python/docs/intro — browser workflow tests.
- OWASP Foundation. (n.d.). *Application Security Verification Standard*. https://owasp.org/www-project-application-security-verification-standard/ — planned security acceptance.

## Financial formulas, rules and data

- Zillow Research. (n.d.). *Housing data*. https://www.zillow.com/research/data/ — ZHVI and ZORI; download paths can change. Cite Zillow where shown; review terms before redistributing.
- Freddie Mac. (n.d.). *Primary Mortgage Market Survey*. https://www.freddiemac.com/pmms — benchmark rates; FRED series https://fred.stlouisfed.org/series/MORTGAGE30US and https://fred.stlouisfed.org/series/MORTGAGE15US.
- U.S. Bureau of Labor Statistics. (n.d.). *Consumer Price Index*. https://www.bls.gov/cpi/ — FRED CPIAUCNS https://fred.stlouisfed.org/series/CPIAUCNS.
- Shiller, R. J. (n.d.). *Online data*. https://www.econ.yale.edu/~shiller/data.htm — monthly prices and dividends. Implementation's dividend approximation requires independent verification.
- FHFA. (n.d.). *House Price Index*. https://www.fhfa.gov/data/hpi — planned historical index backfill.
- U.S. Census Bureau. (n.d.). *American Community Survey*. https://data.census.gov/ — planned tax estimate source.
- NAIC. (n.d.). *Homeowners insurance report*. https://content.naic.org/ — planned insurance data.
- Consumer Financial Protection Bureau. (n.d.). *Buying a house*. https://www.consumerfinance.gov/owning-a-home/ — mortgage costs and education; PMI cancellation https://www.consumerfinance.gov/ask-cfpb/when-can-i-remove-private-mortgage-insurance-pmi-from-my-loan-en-202/.
- U.S. Department of Housing and Urban Development. (n.d.). *FHA single family housing*. https://www.hud.gov/program_offices/housing/fhahistory — reference for independent verification of FHA fees/MIP; use applicable mortgagee letters and handbook rather than assuming the illustrative defaults are universal.
- U.S. Department of Veterans Affairs. (n.d.). *VA funding fee and loan closing costs*. https://www.va.gov/housing-assistance/home-loans/funding-fee-and-closing-costs/ — first/repeat use, fee exemptions and scenario rules.
- California Legislative Analyst's Office. (2016). *Common claims about Proposition 13*. https://lao.ca.gov/Publications/Report/3497 — assessment cap.
- Team Week 3 Deliverable (Nov. 29, 2026), Chapter 3, Tables 9–16. Original requirements included under `docs/reference/`.

All exact library versions in `requirements.txt` are top-level pins. Complete transitive lockfiles, licenses and vulnerability results need a release-time audit. No source-provider API credentials are bundled. User-supplied prototype is preserved unchanged for design reference.

## Strict quality gate references

- Coverage.py. *Configuration reference and exact branch measurement*. https://coverage.readthedocs.io/en/latest/config.html and https://coverage.readthedocs.io/en/latest/branch.html — `scripts/quality.py`, `.coveragerc`, `start.py`.
- Node.js. *Test runner: code coverage and LCOV reporter (v22)*. https://nodejs.org/download/release/latest-jod/docs/api/test.html — `frontend/` coverage and Node unit suite.
- c8 maintainers. *Native V8 coverage reporting, per-file thresholds, all source files*. https://github.com/bcoe/c8 — additional required JS statement measurement; not yet executed here.
- Deque Systems. *axe-core accessibility testing engine*. https://github.com/dequelabs/axe-core — browser WCAG automated scan; not yet executed here.
- Oracle. *CHECK TABLE statement*. https://dev.mysql.com/doc/refman/8.4/en/check-table.html — `marketmirror/sql/read.py`, table integrity checks.

## MySQL installation and configuration

- Oracle. *CREATE USER statement (MySQL 8.4)*. https://dev.mysql.com/doc/refman/8.4/en/create-user.html — random password creation for separate local service accounts.
- Oracle. *mysqldump (MySQL 8.4)*. https://dev.mysql.com/doc/refman/8.4/en/mysqldump.html — transactional backups, privileges and GTID options.
- SQLAlchemy. *MySQL dialect*. https://docs.sqlalchemy.org/en/20/dialects/mysql.html — DDL and explicit InnoDB engine.
- python-dotenv. *Documentation*. https://bbc2.github.io/python-dotenv/ — local environment file.
