# /scripts/quality.py
"""Fail-closed quality checks: exact Python counts, full JS suite, acceptance evidence."""
import json
from pathlib import Path


def verify_python(report, root):
    """Require every authored production Python source and zero missed statements/branches."""
    data = json.loads(report.read_text(encoding='utf-8'))
    if not data['meta']['branch_coverage']:
        raise RuntimeError('Python branch measurement missing')
    expected = {p.relative_to(root) for p in root.glob('*.py')} | {
        p.relative_to(root) for folder in ('marketmirror', 'scripts')
        for p in (root / folder).rglob('*.py')
    }
    measured = {Path(p): v for p, v in data['files'].items()}
    missing = expected - measured.keys()
    if missing:
        raise RuntimeError('Python source absent from coverage: ' + ', '.join(sorted(map(str, missing))))
    for file in sorted(expected):
        summary = measured[file]['summary']
        if summary['missing_lines'] or summary['missing_branches'] or summary['excluded_lines']:
            raise RuntimeError(f'Incomplete Python coverage: {file}')


def verify_js(output, lcov, root):
    """Reject skips/todos in addition to Node's exact coverage thresholds."""
    # TAP reporter prints both totals and test annotations. The exit code is checked by caller.
    for line in output.splitlines():
        normalized = line.lower().strip()
        if '# skip' in normalized or '# todo' in normalized:
            # TAP summary '# skipped 0' and '# todo 0' are valid.
            if normalized not in ('# skipped 0', '# todo 0'):
                raise RuntimeError('Skipped or todo JavaScript test: ' + line)
    if '# tests ' not in output or '# skipped 0' not in output or '# todo 0' not in output:
        raise RuntimeError('JavaScript test evidence is incomplete')
    count = next(line for line in output.splitlines() if line.startswith('# tests '))
    if int(count.split()[-1]) < 1:
        raise RuntimeError('No JavaScript tests executed')
    expected = {p.relative_to(root) for p in (root / 'frontend').rglob('*')
                if p.suffix in ('.js', '.mjs', '.cjs')}
    measured = {}
    for record in lcov.read_text(encoding='utf-8').split('end_of_record'):
        fields = dict(line.split(':', 1) for line in record.splitlines() if ':' in line)
        if 'SF' in fields:
            path = Path(fields['SF'])
            measured[path.relative_to(root) if path.is_absolute() else path] = fields
    if not expected or expected != measured.keys():
        raise RuntimeError('JavaScript source inventory does not match LCOV')
    for file, fields in measured.items():
        for total, hit in [('LF','LH'),('BRF','BRH'),('FNF','FNH')]:
            if total not in fields or hit not in fields or int(fields[total]) != int(fields[hit]):
                raise RuntimeError(f'Incomplete JavaScript coverage: {file} {total}/{hit}')


def verify_acceptance(matrix):
    """Block production while any requirement is unresolved; coverage cannot replace acceptance."""
    rows = [line.split('|') for line in matrix.read_text(encoding='utf-8').splitlines()
            if line.startswith('| NFR-') or line.startswith('| FR-')]
    if not rows:
        raise RuntimeError('Requirements matrix missing')
    pending = [row[1].strip() for row in rows if row[3].strip() != 'Verified']
    if pending:
        raise RuntimeError('Requirements not verified: ' + ', '.join(pending))


def verify_statements(report, root):
    """Require exact statement, branch, function and line counts in c8's JSON summary."""
    data = json.loads(report.read_text(encoding='utf-8'))
    expected = {p.relative_to(root) for p in (root / 'frontend').rglob('*')
                if p.suffix in ('.js', '.mjs', '.cjs')}
    measured = {}
    for name, metrics in data.items():
        if name == 'total':
            continue
        path = Path(name)
        measured[path.relative_to(root) if path.is_absolute() else path] = metrics
    if not expected or expected != measured.keys():
        raise RuntimeError('Statement coverage source inventory does not match c8')
    for file, metrics in measured.items():
        for key in ('statements','branches','functions','lines'):
            values = metrics[key]
            if values['total'] != values['covered'] or values.get('skipped', 0):
                raise RuntimeError(f'Incomplete JavaScript {key} coverage: {file}')
