# /tests/test_reporting.py
"""Tests for live progress and human-readable reports."""
import sys
import pytest
from scripts.reporting import run_logged, python_summary, javascript_summary


def test_live_progress(tmp_path,capsys):
    import os
    code, output = run_logged('Python', [sys.executable,'-c',
        'import sys; print("tests/test_example.py::test_a PASSED"); print("not ok 2 - example"); print("other output",file=sys.stderr); sys.exit(1)'],
        tmp_path, dict(os.environ), tmp_path/'log.txt')
    assert code == 1
    assert 'other output' in output
    assert (tmp_path/'log.txt').read_text(encoding='utf-8') == output
    terminal=capsys.readouterr().out
    assert 'PASSED' in terminal and 'not ok 2' in terminal and 'exit 1' in terminal
    assert 'other output' not in terminal


def test_python_summary_all_statuses(tmp_path):
    file=tmp_path/'report.xml'
    file.write_text('''<testsuites><testsuite>
      <testcase classname="test_api" name="test_ok" time="0.125"/>
      <testcase classname="test_db" name="test_failure" time="0.25"><failure message="DB unavailable"/></testcase>
      <testcase classname="test_db" name="test_error" time="0.375"><error message="Connection error"/></testcase>
      <testcase classname="test_db" name="test_skipped" time="0"><skipped message="Not allowed"/></testcase>
      </testsuite></testsuites>''',encoding='utf-8')
    report=python_summary(file)
    assert 'test_api: 1 tests | 0.125s' in report
    assert 'test_db: 3 tests | 0.625s' in report
    assert 'PASS 1 | FAIL 1 | ERROR 1 | SKIP 1' in report
    assert 'test_failure: DB unavailable' in report
    assert 'test_error: Connection error' in report
    assert 'test_skipped: Not allowed' in report


def test_python_summary_pass_only(tmp_path):
    file=tmp_path/'report.xml';file.write_text('<testsuite><testcase/></testsuite>')
    report=python_summary(file)
    assert 'unknown' in report and 'unnamed' in report and 'None' in report


@pytest.mark.parametrize('content,expected',[(None,'missing'),('bad XML','Invalid'),('<testsuite/>','no tests')])
def test_python_summary_invalid(tmp_path,content,expected):
    file=tmp_path/'report.xml'
    if content is not None:file.write_text(content)
    with pytest.raises(RuntimeError,match=expected):python_summary(file)


def test_javascript_summary():
    output='''TAP version 13
    duration_ms: 10
ok 1 - first
  duration_ms: 4.5
not ok 2 - failure
  duration_ms: 10.0
ok 3 - skipped # SKIP reason
ok 4 - unfinished # TODO reason
ok 5 - no time
# tests 5
# pass 1
# fail 1
# skipped 1
# todo 1
# cancelled 0
# duration_ms 50
'''
    report=javascript_summary(output)
    assert 'PASS' in report and '0.004s' in report and 'first' in report
    assert 'FAIL' in report and '0.010s' in report and 'failure' in report
    assert 'SKIP' in report and '# TODO reason' in report and 'not reported' in report
    assert '# tests 5' in report


def test_javascript_summary_invalid():
    with pytest.raises(RuntimeError,match='missing'):javascript_summary('TAP version 13')


def test_coverage_summary(tmp_path):
    import json
    from scripts.reporting import coverage_summary
    report=tmp_path/'coverage.json'
    assert 'not available' in coverage_summary(report)
    report.write_text('bad JSON');assert 'invalid report' in coverage_summary(report)
    report.write_text(json.dumps({'totals':{'covered_lines':9,'num_statements':10,'covered_branches':3,'num_branches':4,'missing_lines':1,'missing_branches':1}}))
    assert '9/10 statements' in coverage_summary(report) and '3/4 branches' in coverage_summary(report)
