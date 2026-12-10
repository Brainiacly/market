# /scripts/pytest_policy.py
"""Strict pytest acceptance policy for the startup runner."""
import os
import pytest
from scripts.testplan import selected, critical_test

# Keep selection evidence on this pytest configuration, never in shared process state.
EXPECTED_DESELECTED = pytest.StashKey[int]()


def pytest_sessionfinish(session, exitstatus):
    if os.getenv('MM_STRICT_TESTS') != '1':
        return
    terminal = session.config.pluginmanager.get_plugin('terminalreporter')
    if terminal is None or session.testscollected == 0:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        return
    expected = session.config.stash.get(EXPECTED_DESELECTED, 0)
    actual = len(terminal.stats.get('deselected', []))
    unexpected = {key: len(terminal.stats.get(key, [])) for key in ('skipped','xfailed','xpassed')}
    if any(unexpected.values()) or actual != expected:
        terminal.write_line(f'STARTUP BLOCKED: expected deselected={expected}; actual={actual}; '
                            + ', '.join(f'{key}={count}' for key, count in unexpected.items()))
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_collection_modifyitems(items, config):
    """Run live database checks first, in the same serial pytest process."""
    items.sort(key=lambda item: item.get_closest_marker('mysql') is None)
    group = int(os.getenv('MM_ACTIVE_TEST_SET', '0'))
    disabled = {name.strip() for name in os.getenv('MM_DISABLED_TESTS', '').split(';') if name.strip()} 
    if group or disabled:
        if group==-1: disabled=set()
        unknown = disabled - {item.nodeid for item in items}
        if unknown:
            raise pytest.UsageError('Unknown disabled test IDs: ' + '; '.join(sorted(unknown)))
        omitted = [item for item in items if not selected(item.nodeid, group, disabled)]
        items[:] = [item for item in items if selected(item.nodeid, group, disabled)]
        config.stash[EXPECTED_DESELECTED] = len(omitted)
        config.hook.pytest_deselected(items=omitted)
        print(f'Test selection: {len(items)} enabled, {len(omitted)} not scheduled', flush=True)


@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(report, config):
    """Show call-phase duration on the live verbose result; JUnit records full duration."""
    if report.when == 'call' and not hasattr(report, 'wasxfail'):
        if report.passed:
            return 'passed', '.', f'PASSED ({report.duration:.3f}s)'
        if report.failed:
            return 'failed', 'F', f'FAILED ({report.duration:.3f}s)'
    return None
