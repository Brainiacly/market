# /tests/test_startup.py
"""Verify strict startup, preflight, reporting and cleanup using isolated mocks."""
import runpy
from pathlib import Path
from unittest.mock import Mock, patch
import subprocess
import pytest
import start
from scripts import setup

@pytest.mark.parametrize('failure',[None,'connection','integrity','test_connection','foreign_keys','missing_tool'])
def test_preflight(monkeypatch,failure):
    from unittest.mock import MagicMock
    prod=MagicMock();test=MagicMock()
    monkeypatch.setattr(start.shutil,'which',lambda _: None if failure=='missing_tool' else 'tool')
    monkeypatch.setattr(start,'database_url',lambda is_test: is_test)
    prod.rows.return_value=test.rows.return_value=[{'enabled':1}]
    monkeypatch.setattr(start.Repository,'connect',lambda url: test if url else prod)
    if failure=='connection': prod.rows.side_effect=RuntimeError('connection')
    if failure=='integrity': prod.verify_integrity.side_effect=RuntimeError('integrity')
    if failure=='test_connection': test.rows.side_effect=RuntimeError('test connection')
    if failure=='foreign_keys': prod.rows.return_value=[{'enabled':0}]
    if failure:
        with pytest.raises(RuntimeError): start.preflight()
    else:
        start.preflight();prod.verify_integrity.assert_called_once();test.verify_integrity.assert_not_called()
    if failure=='missing_tool':prod.engine.dispose.assert_not_called()
    else:prod.engine.dispose.assert_called_once()
    if failure in (None,'test_connection'):test.engine.dispose.assert_called_once()

@pytest.fixture
def gate_deps(monkeypatch,tmp_path):
    monkeypatch.setattr(start,'ROOT',tmp_path)
    monkeypatch.setattr(start.sys,'argv',['start.py','--test-only'])
    for k,v in {'MM_TEST_MODE':'full','MM_DISABLED_TESTS':'','MM_DISABLED_JS_TESTS':'','MM_ENFORCE_PYTHON_COVERAGE':'true','MM_ENFORCE_JS_COVERAGE':'true','MM_REQUIRE_ACCEPTANCE':'true'}.items():monkeypatch.setenv(k,v)
    pre=Mock(); py=Mock();js=Mock();stmt=Mock();accept=Mock()
    for name,fn in [('preflight',pre),('verify_python',py),('verify_js',js),('verify_statements',stmt),('verify_acceptance',accept)]:monkeypatch.setattr(start,name,fn)
    run=Mock(return_value=(0,'test output'))
    monkeypatch.setattr(start,'run_logged',run)
    monkeypatch.setattr(start,'python_summary',lambda _: 'TOTAL: PASS 1\n  PASS case\n  FAIL sample')
    monkeypatch.setattr(start,'javascript_summary',lambda _: '# tests 1')
    return pre,run,py,js,stmt,accept,tmp_path


def test_gate_pass(gate_deps):
    pre,run,py,js,stmt,accept,root=gate_deps
    start.gate();pre.assert_called_once();assert run.call_count==3
    by_name={call.args[0]:call.args for call in run.call_args_list}
    for args in by_name.values():assert args[3]['MM_RUN_MYSQL_TESTS']=='1' and args[3]['MM_STRICT_TESTS']=='1'
    assert '--cov-fail-under=100' in by_name['Python'][1]
    assert '--test-coverage-branches=100' in by_name['JavaScript'][1]
    py.assert_called_once();assert js.call_count==2;stmt.assert_called_once();accept.assert_called_once_with(root/'docs'/'TRACEABILITY.md')
    summary=(root/'runtime/quality/startup-summary.txt').read_text(encoding='utf-8')
    assert 'FINAL: PASS' in summary and 'TOTAL: PASS 1' in summary

@pytest.mark.parametrize('case',['python_exit','node_exit','statement_exit','statement_coverage','command_missing','python_coverage','js_coverage','acceptance','preflight','summary_missing'])
def test_gate_rejects(gate_deps,case):
    pre,run,py,js,stmt,accept,root=gate_deps
    def command(name,*args):
        if case=='command_missing' and name=='JavaScript':raise FileNotFoundError('node')
        if {'python_exit':'Python','node_exit':'JavaScript','statement_exit':'Statements'}.get(case)==name:return 1,'failure'
        return 0,'ok'
    run.side_effect=command
    if case=='python_coverage':py.side_effect=RuntimeError('99.99%')
    if case=='js_coverage':js.side_effect=RuntimeError('missing branches')
    if case=='statement_coverage':stmt.side_effect=RuntimeError('missing statements')
    if case=='acceptance':accept.side_effect=RuntimeError('unverified requirements')
    if case=='preflight':pre.side_effect=RuntimeError('invalid credentials')
    if case=='summary_missing':
        # Make the report absent for one stage after its process fails before writing.
        run.side_effect=FileNotFoundError('report missing')
    with pytest.raises(RuntimeError):start.gate()
    summary=(root/'runtime/quality/startup-summary.txt').read_text(encoding='utf-8')
    if case=='preflight':run.assert_not_called();assert 'Database preflight' in summary
    else:assert 'FINAL: BLOCKED' in summary


def test_launcher_blocks(monkeypatch,capsys):
    monkeypatch.setattr(start,'gate',Mock(side_effect=RuntimeError('bad regression')))
    worker=Mock();server=Mock();monkeypatch.setattr(start.subprocess,'Popen',worker);monkeypatch.setattr(start.subprocess,'call',server)
    assert start.main()==1;worker.assert_not_called();server.assert_not_called();assert 'STARTUP BLOCKED' in capsys.readouterr().err

@pytest.mark.parametrize('failure',[False,True])
def test_launcher_process_cleanup(monkeypatch,failure):
    monkeypatch.setattr(start,'gate',lambda:None);worker=Mock();server=Mock(return_value=0)
    monkeypatch.setattr(start.subprocess,'Popen',Mock(return_value=worker));monkeypatch.setattr(start.subprocess,'call',server)
    if failure:
        server.side_effect=KeyboardInterrupt
        with pytest.raises(KeyboardInterrupt):start.main()
    else:assert start.main()==0
    assert worker.terminate.call_count==2 and worker.wait.call_count==2


def test_entry_point():
    with patch('marketmirror.repository.Repository.connect',side_effect=RuntimeError('database unavailable')),patch('subprocess.Popen') as worker:
        with pytest.raises(SystemExit) as err:runpy.run_path(str(Path(start.__file__)),run_name='__main__')
        assert err.value.code==1;worker.assert_not_called()

@pytest.mark.parametrize('platform',['nt','posix'])
def test_installer(monkeypatch,tmp_path,platform):
    assert setup.python_path(tmp_path,platform)==tmp_path/'.venv'/('Scripts/python.exe' if platform=='nt' else 'bin/python')
    monkeypatch.setattr(setup,'ROOT',tmp_path)
    with patch('venv.EnvBuilder') as env,patch('subprocess.run') as command:
        setup.main();env.assert_called_once_with(with_pip=True);env.return_value.create.assert_called_once_with(tmp_path/'.venv');assert command.call_args.args[0][-1]==str(tmp_path/'requirements.txt');assert command.call_args.kwargs['check']
        command.side_effect=subprocess.CalledProcessError(1,'pip')
        with pytest.raises(subprocess.CalledProcessError):setup.main()


def test_installer_entry_point():
    with patch('venv.EnvBuilder') as env,patch('subprocess.run') as command:
        runpy.run_path(str(Path(setup.__file__)),run_name='__main__');env.return_value.create.assert_called_once();command.assert_called_once()


def test_rotating_gate(gate_deps,monkeypatch):
    pre,run,py,js,stmt,accept,root=gate_deps
    monkeypatch.setenv('MM_TEST_MODE','rotating');monkeypatch.setenv('MM_REQUIRE_ACCEPTANCE','false')
    monkeypatch.setenv('MM_DISABLED_TESTS','tests/test_model.py::test_model')
    monkeypatch.setenv('MM_DISABLED_JS_TESTS','currency and payload')
    monkeypatch.setattr(start,'verify_selected_js',Mock())
    matrix=root/'docs'/'TRACEABILITY.md';matrix.parent.mkdir();matrix.write_text('| FR-01 | requirement | Open | evidence |')
    accept.side_effect=RuntimeError('Unverified FR-01')
    start.gate();py.assert_not_called();js.assert_not_called();stmt.assert_not_called()
    import json
    remaining=json.loads((root/'runtime/quality/test-rotation.json').read_text())
    assert len(remaining)==9 and set(remaining)<set(range(1,11))
    assert 'FR-01' in (root/'runtime/quality/requirements-history.log').read_text()
    assert 'FR-01' not in (root/'runtime/quality/startup-summary.txt').read_text()
    assert 'FINAL: PASS' in (root/'runtime/quality/startup-summary.txt').read_text()


def test_test_only(monkeypatch):
    import sys
    monkeypatch.setattr(start,'gate',Mock());monkeypatch.setattr(sys,'argv',['start.py','--test-only'])
    popen=Mock();monkeypatch.setattr(start.subprocess,'Popen',popen)
    assert start.main()==0;popen.assert_not_called()
