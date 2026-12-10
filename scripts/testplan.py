# /scripts/testplan.py
"""Startup test selection and append-only audit history."""
import os
from datetime import datetime, timezone
from hashlib import sha256


def flag(name, default=True):
    value = os.getenv(name, str(default)).strip().lower()
    if value not in ('true', 'false', '1', '0'):
        raise ValueError(f'{name} must be true or false')
    return value in ('true', '1')


def plan(reports):
    import json, secrets, random
    mode=os.getenv('MM_TEST_MODE','critical').strip().lower()
    if mode=='full':return 0
    if mode=='critical':return -1
    if mode=='group':
        value=int(os.getenv('MM_TEST_GROUP','1'))
        if not 1<=value<=10:raise ValueError('MM_TEST_GROUP must be 1–10')
        return value
    if mode!='rotating':raise ValueError('MM_TEST_MODE must be full, critical, group or rotating')
    path=reports/'test-rotation.json'
    remaining=json.loads(path.read_text()) if path.exists() else list(range(1,11))
    if not isinstance(remaining,list) or len(set(remaining))!=len(remaining) or any(type(x)!=int or not 1<=x<=10 for x in remaining):raise ValueError('Invalid test rotation state')
    seed=secrets.randbits(64)
    group=random.Random(seed).choice(remaining or list(range(1,11)))
    append_history(reports/'test-selection.log',f'group={group}; seed={seed}; pool={remaining or list(range(1,11))}')
    return group


def advance(reports,group):
    import json
    if group<=0 or os.getenv('MM_TEST_MODE','rotating').lower()!='rotating':return
    path=reports/'test-rotation.json';remaining=json.loads(path.read_text()) if path.exists() else list(range(1,11))
    remaining=remaining or list(range(1,11))
    if group not in remaining:raise ValueError('Group already completed')
    remaining.remove(group);temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(remaining),encoding='utf8');temporary.replace(path)


def critical_test(nodeid):
    return nodeid.startswith(('tests/test_mysql_live.py::','tests/test_admin.py::test_database_admin','tests/test_finance.py::','tests/test_bounded_market.py::','tests/test_prepared_market.py::','tests/test_forecast_policy.py::','tests/test_forecast_recovery.py::','tests/test_initialization.py::','tests/test_api.py::','tests/test_consolidated_view.py::','tests/test_sql.py::test_literal_password_and_test_isolation','tests/test_startup.py::test_preflight','tests/test_worker.py::test_no_training_on_startup_or_unchanged_data','tests/test_worker.py::test_persistent_policy_and_due','tests/test_update_contract.py::','tests/test_report_alignment.py::test_authenticator','tests/test_report_alignment.py::test_alerts'))


def selected(nodeid,group,disabled):
    if nodeid in disabled:return False
    if not group:return True
    if group==-1:return critical_test(nodeid)
    if os.getenv('MM_NONCRITICAL_ONLY')=='1' and critical_test(nodeid):return False
    return critical_test(nodeid) or int(sha256(nodeid.encode()).hexdigest(),16)%10+1==group


def append_history(path, content):
    with path.open('a', encoding='utf-8') as log:
        log.write('\n' + '=' * 72 + '\n' + datetime.now(timezone.utc).isoformat() + '\n' + content.rstrip() + '\n')


def audit_requirements(matrix, log):
    rows = [line.split('|') for line in matrix.read_text(encoding='utf-8').splitlines()
            if line.startswith(('| NFR-', '| FR-'))]
    if not rows:
        raise RuntimeError('Requirements matrix missing')
    lines = ['REQUIREMENTS AUDIT (recorded status; not new acceptance evidence)',
             f'Total: {len(rows)} | Verified: {sum(row[3].strip() == "Verified" for row in rows)}',
             'ID           | STATUS       | REQUIREMENT / ACCEPTANCE CHECK']
    for row in rows:
        lines.append(f'{row[1].strip():12} | {row[3].strip():12} | {row[2].strip()}\n' +
                     f'  Evidence needed: {row[4].strip()}')
    append_history(log, '\n'.join(lines))


def verify_selected_js(output, disabled):
    """Only explicitly disabled JavaScript tests may be skipped."""
    import re
    expected = {name.strip() for name in disabled.split(';') if name.strip()}
    skipped = set(re.findall(r'^ok \d+ - (.*?) # SKIP disabled by MM_DISABLED_JS_TESTS$', output, re.M))
    counts = dict(re.findall(r'^# (pass|fail|skipped|todo|cancelled) (\d+)$', output, re.M))
    if skipped != expected or int(counts.get('skipped', -1)) != len(expected) or any(counts.get(k) != '0' for k in ('fail','todo','cancelled')) or int(counts.get('pass',0)) < 1:
        raise RuntimeError('JavaScript selection evidence invalid; see detailed test log')
