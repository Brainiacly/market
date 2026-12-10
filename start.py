# /start.py
"""Run the mandatory startup gate; never serve when any mandatory check fails."""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from filelock import FileLock
from scripts.quality import verify_python, verify_js, verify_acceptance, verify_statements
from scripts.testplan import flag, plan, advance, append_history, audit_requirements, verify_selected_js
from scripts.reporting import run_logged, python_summary, javascript_summary, coverage_summary
from marketmirror.config import database_url
from marketmirror.repository import Repository
from marketmirror.sql import read

ROOT = Path(__file__).resolve().parent


def preflight():
    """Check both connections before running expensive tests. Create missing tables only, then verify integrity."""
    for tool in ('mysql', 'mysqldump'):
        if not shutil.which(tool):
            raise RuntimeError(f'{tool} not found on PATH; add the MySQL Server bin directory')
    for test in (False, True):
        label = 'Test MySQL connection' if test else 'Production MySQL connection and integrity'
        print(f'CHECK  {label}', flush=True)
        started = time.monotonic()
        repo = Repository.connect(database_url(test))
        try:
            if repo.rows(read.foreign_key_checks()) != [{'enabled': 1}]:
                raise RuntimeError(f'{label}: foreign-key enforcement disabled')
            if not test:
                repo.initialize()
                repo.verify_integrity()
        finally:
            repo.engine.dispose()
        print(f'PASS   {label} | {time.monotonic()-started:.2f}s', flush=True)


def run_stage(name, command, env, reports, verify, summarize):
    """Report each completed stage; return an error rather than losing other results."""
    started = time.monotonic()
    try:
        code, output = run_logged(name, command, ROOT, env, reports / (name.lower() + '.txt'))
        summary = summarize(output)
        (reports / (name.lower() + '-summary.txt')).write_text(summary, encoding='utf-8')
        if code:
            raise RuntimeError(f'tests failed (exit {code}); see {name.lower()}-summary.txt and {name.lower()}.txt')
        verify(output)
    except Exception as exc:
        message = f'{name}: {type(exc).__name__}: {exc}'
        print(f'FAIL   {message} | {time.monotonic()-started:.2f}s', flush=True)
        return message
    print(f'PASS   {name} enabled checks | {time.monotonic()-started:.2f}s', flush=True)
    return None


def gate():
    reports = ROOT / 'runtime' / 'quality'
    reports.mkdir(parents=True, exist_ok=True)
    # Prevent overlapping admin and startup runs from sharing the test schema.
    with FileLock(str(reports / 'test-run.lock'), timeout=0):
        return execute_gate()


def execute_gate():
    env = dict(os.environ, MM_RUN_MYSQL_TESTS='1', MM_STRICT_TESTS='1', PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    reports = ROOT / 'runtime' / 'quality'
    reports.mkdir(parents=True, exist_ok=True)
    # Remove stale evidence before attempting any new check.
    report = reports / 'coverage-python.json'
    junit = reports / 'python-junit.xml'
    lcov = reports / 'coverage-js.lcov'
    statement_report = reports / 'c8' / 'coverage-summary.json'
    for path in (report, junit, lcov, statement_report, reports/'startup-summary.txt',
                 *(reports / (name + suffix) for name in ('python','javascript','statements') for suffix in ('.txt','-summary.txt'))):
        path.unlink(missing_ok=True)
    started = time.monotonic()
    group = plan(reports) if "--test-only" in sys.argv else -1
    disabled = os.getenv('MM_DISABLED_TESTS', '')
    disabled_js = os.getenv('MM_DISABLED_JS_TESTS', '')
    full_coverage = flag('MM_ENFORCE_PYTHON_COVERAGE') and not group and not disabled
    js_coverage = flag('MM_ENFORCE_JS_COVERAGE') and not disabled_js
    require_acceptance = flag('MM_REQUIRE_ACCEPTANCE')
    env.update(MM_ACTIVE_TEST_SET=str(group), MM_DISABLED_TESTS=disabled,
               MM_DISABLED_JS_TESTS=disabled_js, PYTEST_ADDOPTS='')
    print(f'Test plan: {"FULL" if not group else "CRITICAL" if group==-1 else f"SET {group}/10"}; Python coverage enforcement: {full_coverage}', flush=True)
    if disabled:
        print('DISABLED Python tests: ' + disabled, flush=True)
    if disabled_js:
        print('DISABLED JavaScript tests: ' + disabled_js, flush=True)
    try:
        preflight()
    except Exception as exc:
        message = f'FAIL   Database preflight: {type(exc).__name__}: {exc}'
        (reports/'startup-summary.txt').write_text(message, encoding='utf-8')
        append_history(reports/'test-history.log', message)
        print(message, flush=True)
        raise RuntimeError('Database preflight failed; remaining tests not run') from exc

    def python_tests():
        return run_stage('Python', [sys.executable, '-u', '-m', 'pytest', '-v', '--cov', '--cov-branch',
            '--cov-report=term-missing', f'--cov-report=json:{report}', f'--cov-fail-under={100 if full_coverage else 0}',
            f'--junitxml={junit}', '-o', 'junit_duration_report=total'], env, reports,
            lambda _: verify_python(report, ROOT) if full_coverage else None, lambda _: python_summary(junit))

    def javascript_tests():
        native = run_stage('JavaScript', ['node', '--experimental-test-coverage', '--test-reporter=tap',
            '--test-reporter-destination=stdout', '--test-reporter=lcov', f'--test-reporter-destination={lcov}',
            '--test-coverage-include=frontend/**/*.mjs', '--test-coverage-include=frontend/**/*.js',
            '--test-coverage-include=frontend/**/*.cjs', f'--test-coverage-lines={100 if js_coverage else 0}',
            f'--test-coverage-branches={100 if js_coverage else 0}', f'--test-coverage-functions={100 if js_coverage else 0}', '--test', 'tests/*.test.mjs'],
            env, reports, lambda output: verify_js(output, lcov, ROOT) if js_coverage else verify_selected_js(output, disabled_js), javascript_summary)
        statements = run_stage('Statements', ['node', str(ROOT/'node_modules'/'c8'/'bin'/'c8.js'),
            '--all', '--include=frontend/**', '--extension=.mjs', '--extension=.js', '--extension=.cjs',
            '--check-coverage', '--per-file', f'--lines={100 if js_coverage else 0}', f'--branches={100 if js_coverage else 0}', f'--functions={100 if js_coverage else 0}', f'--statements={100 if js_coverage else 0}',
            '--reporter=json-summary', f'--reports-dir={statement_report.parent}', 'node', '--test',
            '--test-reporter=tap', 'tests/*.test.mjs'], env, reports,
            lambda output: (verify_js(output, lcov, ROOT), verify_statements(statement_report, ROOT)) if js_coverage else verify_selected_js(output, disabled_js), javascript_summary)
        return [native, statements]

    # Mandatory smoke suite is separate from rotating tests, so noncritical
    # regressions are never silently treated as a passing critical gate.
    critical_failure=None
    if group:
        critical_env=dict(env,MM_ACTIVE_TEST_SET='-1',MM_DISABLED_TESTS='',MM_NONCRITICAL_ONLY='0')
        critical_failure=run_stage('Critical',[sys.executable,'-u','-m','pytest','-v','--junitxml='+str(reports/'critical-junit.xml')],critical_env,reports,lambda _:None,lambda _:python_summary(reports/'critical-junit.xml'))
        if critical_failure:
            (reports/'startup-summary.txt').write_text('FINAL: BLOCKED\n'+critical_failure,encoding='utf8')
            append_history(reports/'test-history.log',critical_failure)
            raise RuntimeError(critical_failure)
        if group==-1:
            # The JavaScript tests exercise UI calculation payloads and interactions; fast enough for every startup.
            js_smoke=run_stage('Critical-UI',['node','--test','tests/*.test.mjs'],dict(env,MM_DISABLED_JS_TESTS=''),reports,lambda output:verify_selected_js(output,''),javascript_summary)
            if js_smoke:
                (reports/'startup-summary.txt').write_text('FINAL: BLOCKED\n'+js_smoke,encoding='utf8');append_history(reports/'test-history.log',js_smoke);raise RuntimeError(js_smoke)
            (reports/'startup-summary.txt').write_text('FINAL: PASS (critical only; UI checks passed)',encoding='utf8');return
        env['MM_NONCRITICAL_ONLY']='1'
    # Python (including serial destructive test-schema checks) and JS are independent.
    # Do not run multiple Python workers against the same disposable schema.
    print('Running Python and JavaScript suites concurrently; database tests remain serial.', flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        python = pool.submit(python_tests)
        javascript = pool.submit(javascript_tests)
        results = [python.result(), *javascript.result()]
    failures = [failure for failure in results if failure]
    warnings = list(failures) if group>0 and not flag('MM_STRICT_STARTUP',False) else []
    # JS failures remain blocking because the JS suites contain essential UI behavior.
    if warnings:failures=[failure for failure in results[1:] if failure]
    if warnings:
        try:
            repo=Repository.connect(database_url());repo.event('failed','Noncritical test group '+str(group)+' reported errors; see startup summary');repo.engine.dispose()
        except Exception:pass
    # Requirements are recorded separately. Never print a list of unmet IDs in test output.
    try:
        matrix = ROOT/'docs'/'TRACEABILITY.md'
        if matrix.is_file():
            audit_requirements(matrix, reports/'requirements-history.log')
        verify_acceptance(matrix)
    except Exception as exc:
        append_history(reports/'requirements-history.log', str(exc))
        if require_acceptance:
            failures.append('Requirements acceptance incomplete; see requirements-history.log')
    if not failures and group>0:
        advance(reports, group)
    lines = ['MARKET MIRROR — STARTUP SUMMARY', f'Elapsed wall time: {time.monotonic()-started:.2f}s',
             'Production/test database preflight: PASS',
             f'Test plan: {group or "FULL"}; Python coverage enforced: {full_coverage}',
             f'Disabled Python tests: {disabled or "None"}',
             f'Disabled JavaScript tests: {disabled_js or "None"}; JS coverage enforced: {js_coverage}',
             f'Requirements enforcement: {require_acceptance} (separate audit log)', coverage_summary(report)]
    for name, result in zip(('Python','JavaScript','Statements'), results):
        lines.append(f'{name}: {"FAIL" if result else "PASS"}')
        summary = reports/(name.lower()+'-summary.txt')
        if summary.is_file():
            lines.append(summary.read_text(encoding='utf-8'))
    lines.extend(['\nNONCRITICAL WARNINGS:', *(warnings or ['None']), '\nBLOCKERS:', *(failures or ['None']), f'FINAL: {"BLOCKED" if failures else "PASS"}'])
    (reports/'startup-summary.txt').write_text('\n'.join(lines), encoding='utf-8')
    append_history(reports/'test-history.log', '\n'.join(lines))
    print('\n' + '\n'.join(lines[:8]), flush=True)
    for name, result in zip(('Python','JavaScript','Statements'), results):
        print(f'{name}: {"FAIL" if result else "PASS"}', flush=True)
        summary = reports/(name.lower()+'-summary.txt')
        if summary.is_file():
            for line in summary.read_text(encoding='utf-8').splitlines():
                if line.startswith(('TOTAL:', '# tests ', '# pass ', '# fail ', '# skipped ', '# duration_ms ')) or (' tests | ' in line) or line.startswith(('  FAIL ', '  ERROR ', '  SKIP ')):
                    print('  '+line, flush=True)
    print('\n'.join(lines[-(len(failures) or 1)-2:]), flush=True)
    print(f'Full test-by-test timings and errors: {reports / "startup-summary.txt"}', flush=True)
    if failures:
        raise RuntimeError('Mandatory startup gate failed:\n' + '\n'.join(failures))


def main():
    try:
        if '--test-only' not in sys.argv:
            from marketmirror.totp import configured, required
            if required() and not configured():raise RuntimeError('Authenticator setup is required. With the server stopped, run python -m scripts.setup_authenticator.')
        gate()
    except Exception as exc:
        print(f'STARTUP BLOCKED: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        try:
            repo=Repository.connect(database_url());repo.event('failed','Automatic test gate failed; see runtime quality logs');repo.engine.dispose()
        except Exception:pass
        return 1
    if '--test-only' in sys.argv:
        return 0
    print('PASS   Mandatory startup checks passed. Starting API and data worker.', flush=True)
    worker = subprocess.Popen([sys.executable, '-m', 'marketmirror.worker'], cwd=ROOT)
    scheduler = subprocess.Popen([sys.executable, '-m', 'marketmirror.scheduled_tests'], cwd=ROOT)
    try:
        return subprocess.call([sys.executable, '-m', 'uvicorn', 'marketmirror.api:app',
                                '--host', '127.0.0.1', '--port', '8000', '--no-access-log'], cwd=ROOT)
    finally:
        scheduler.terminate(); scheduler.wait()
        worker.terminate()
        worker.wait()


if __name__ == '__main__':
    raise SystemExit(main())
