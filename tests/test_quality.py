# /tests/test_quality.py
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from scripts.quality import verify_python, verify_js, verify_acceptance
from scripts.pytest_policy import pytest_sessionfinish

@pytest.fixture
def sources(tmp_path):
    (tmp_path/'marketmirror').mkdir();(tmp_path/'scripts').mkdir();(tmp_path/'frontend').mkdir()
    paths=['start.py','marketmirror/a.py','scripts/setup.py']
    for path in paths:(tmp_path/path).write_text('# test-only source')
    (tmp_path/'frontend/a.mjs').write_text('// test-only source')
    return tmp_path,paths

@pytest.mark.parametrize('case',['pass','no_branch','missing_source','missed_line','missed_branch','excluded'])
def test_exact_python_counts(sources,case):
    root,paths=sources
    stats={'meta':{'branch_coverage':case!='no_branch'},'files':{path:{'summary':{'missing_lines':0,'missing_branches':0,'excluded_lines':0}} for path in paths}}
    if case=='missing_source':del stats['files']['scripts/setup.py']
    key={'missed_line':'missing_lines','missed_branch':'missing_branches','excluded':'excluded_lines'}.get(case)
    if key:stats['files']['start.py']['summary'][key]=1
    p=root/'report.json';p.write_text(json.dumps(stats))
    if case=='pass':verify_python(p,root)
    else:
        with pytest.raises(RuntimeError):verify_python(p,root)

VALID='# tests 7\n# skipped 0\n# todo 0\n# cancelled 0\n'
LCOV='SF:frontend/a.mjs\nLF:2\nLH:2\nBRF:1\nBRH:1\nFNF:1\nFNH:1\nend_of_record\n'
@pytest.mark.parametrize('case',['pass','absolute','skipped','todo','missing_summary','zero_tests','missing_source','empty_inventory','missed_line','missed_branch','missed_function','missing_count'])
def test_exact_js_counts(sources,case):
    root,_=sources;report=root/'lcov.info';lcov=LCOV;out=VALID
    if case=='absolute':lcov=lcov.replace('frontend/a.mjs',str(root/'frontend/a.mjs'))
    if case=='skipped':out+='# SKIP disabled test\n'
    if case=='todo':out+='# TODO unfinished test\n'
    if case=='missing_summary':out='# tests 1\n'
    if case=='zero_tests':out=out.replace('# tests 7','# tests 0')
    if case=='missing_source':(root/'frontend/extra.js').write_text('let x=1;')
    if case=='empty_inventory':(root/'frontend/a.mjs').unlink()
    if case=='missed_line':lcov=lcov.replace('LH:2','LH:1')
    if case=='missed_branch':lcov=lcov.replace('BRH:1','BRH:0')
    if case=='missed_function':lcov=lcov.replace('FNH:1','FNH:0')
    if case=='missing_count':lcov=lcov.replace('FNH:1\n','')
    report.write_text(lcov)
    if case in ('pass','absolute'):verify_js(out,report,root)
    else:
        with pytest.raises(RuntimeError):verify_js(out,report,root)

@pytest.mark.parametrize('case',['pass','pending','missing'])
def test_acceptance_matrix(tmp_path,case):
    path=tmp_path/'TRACEABILITY.md';path.write_text({'pass':'| FR-IN-01 | Test | Verified | Evidence |\n| NFR-PA-01 | Test | Verified | Evidence |','pending':'| FR-IN-01 | Test | Open | Evidence |','missing':'# No requirements'}[case])
    if case=='pass':verify_acceptance(path)
    else:
        with pytest.raises(RuntimeError):verify_acceptance(path)

@pytest.mark.parametrize('case',['diagnostic','pass','skipped','xfailed','xpassed','deselected','no_reporter','empty'])
def test_strict_pytest_policy(monkeypatch,case):
    monkeypatch.setenv('MM_STRICT_TESTS','0' if case=='diagnostic' else '1')
    session=Mock();session.config.stash=pytest.Stash();session.exitstatus=pytest.ExitCode.OK;session.testscollected=0 if case=='empty' else 5
    terminal=Mock();terminal.stats={case:[1]} if case in ('skipped','xfailed','xpassed','deselected') else {'passed':[1]}
    session.config.pluginmanager.get_plugin.return_value=None if case=='no_reporter' else terminal
    pytest_sessionfinish(session,session.exitstatus)
    assert session.exitstatus==(pytest.ExitCode.OK if case in ('diagnostic','pass') else pytest.ExitCode.TESTS_FAILED)

@pytest.mark.parametrize('case',['pass','absolute','missing','empty','statements','branches','functions','lines','skipped'])
def test_statement_coverage(sources,case):
    from scripts.quality import verify_statements
    root,_=sources
    name=str(root/'frontend/a.mjs') if case=='absolute' else 'frontend/a.mjs'
    counts={k:dict(total=2,covered=2,skipped=0) for k in ('statements','branches','functions','lines')}
    data={'total':counts.copy(),name:counts}
    if case=='missing':(root/'frontend/extra.js').write_text('let x=1;')
    if case=='empty':(root/'frontend/a.mjs').unlink()
    if case in counts:counts[case]['covered']=1
    if case=='skipped':counts['statements']['skipped']=1
    report=root/'coverage-summary.json';report.write_text(json.dumps(data))
    if case in ('pass','absolute'):verify_statements(report,root)
    else:
        with pytest.raises(RuntimeError):verify_statements(report,root)


def test_live_test_order_and_status(monkeypatch):
    monkeypatch.setenv('MM_ACTIVE_TEST_SET','0');monkeypatch.setenv('MM_DISABLED_TESTS','')
    from scripts.pytest_policy import pytest_collection_modifyitems, pytest_report_teststatus
    from types import SimpleNamespace as S
    from unittest.mock import Mock
    ordinary=Mock();ordinary.get_closest_marker.return_value=None
    database=Mock();database.get_closest_marker.return_value=True
    items=[ordinary,database];pytest_collection_modifyitems(items,Mock());assert items==[database,ordinary]
    for passed,failed in [(True,False),(False,True),(False,False)]:
        result=pytest_report_teststatus(S(when='call',passed=passed,failed=failed,duration=.123),None)
        if passed or failed:assert '0.123s' in result[2]
        else:assert result is None
    assert pytest_report_teststatus(S(when='setup'),None) is None
    assert pytest_report_teststatus(S(when='call',wasxfail=True),None) is None
