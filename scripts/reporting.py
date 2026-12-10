# /scripts/reporting.py
"""Live concise progress, full UTF-8 logs, and per-test timing summaries."""
import re
import json
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import defaultdict


def run_logged(name, command, root, env, log):
    """Run a mandatory stage, save all output, and display test progress."""
    print(f'\n=== {name} ===', flush=True)
    started = time.monotonic()
    lines = []
    with log.open('w', encoding='utf-8') as out:
        with subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                              errors='replace', bufsize=1) as process:
            for line in process.stdout:
                lines.append(line)
                out.write(line)
                out.flush()
                clean = line.strip()
                if clean.startswith(('tests/', 'tests\\', 'ok ', 'not ok ', 'duration_ms:', 'collected ', 'Test selection:', 'ERROR', 'FAIL Required test coverage', 'Required test coverage', 'STARTUP BLOCKED', 'FAIL Required', 'INTERNALERROR')):
                    print(f'[{name}] {clean}', flush=True)
            code = process.wait()
    print(f'{name}: exit {code}; {time.monotonic()-started:.2f}s | Full log: {log}', flush=True)
    return code, ''.join(lines)


def python_summary(report):
    """Read pytest's JUnit XML, including setup/call/teardown time."""
    if not report.is_file():
        raise RuntimeError('Python timing report missing; see python.txt')
    try:
        root = ET.parse(report).getroot()
    except ET.ParseError as exc:
        raise RuntimeError('Invalid Python timing report; see python.txt') from exc
    groups = defaultdict(list)
    for case in root.iter('testcase'):
        status, detail = 'PASS', ''
        for kind, label in (('failure','FAIL'), ('error','ERROR'), ('skipped','SKIP')):
            result = case.find(kind)
            if result is not None:
                status = label
                detail = ' '.join(result.get('message', '').split())[:400]
                break
        groups[case.get('classname','unknown')].append(
            (case.get('name','unnamed'), status, float(case.get('time','0')), detail))
    if not groups:
        raise RuntimeError('Python timing report contains no tests')
    lines = ['PYTHON TEST RESULTS (seconds, including setup and cleanup)']
    failures = []
    counts = dict(PASS=0, FAIL=0, ERROR=0, SKIP=0)
    for group, cases in groups.items():
        lines.append(f'\n{group}: {len(cases)} tests | {sum(c[2] for c in cases):.3f}s')
        for name, status, seconds, detail in cases:
            counts[status] += 1
            lines.append(f'  {status:5} {seconds:9.3f}s  {name}')
            if status != 'PASS':
                failures.append(f'  {status} {group}::{name}: {detail}')
    lines.append('\nTOTAL: ' + ' | '.join(f'{key} {value}' for key,value in counts.items()))
    lines.append('FAILED / NON-PASS DETAILS:')
    lines.extend(failures or ['  None'])
    return '\n'.join(lines)


def javascript_summary(output):
    """Extract individual Node TAP test durations and non-pass status."""
    cases = []
    for line in output.splitlines():
        match = re.match(r'^\s*(ok|not ok)\s+\d+\s+-\s+(.+)$', line)
        if match:
            name = match[2]
            label = 'FAIL' if match[1] == 'not ok' else 'PASS'
            if '# skip' in name.lower() or '# todo' in name.lower():
                label = 'SKIP'
            cases.append([label, name, 'not reported'])
        timing = re.match(r'^\s*duration_ms:\s*([0-9.]+)\s*$', line)
        if timing and cases:
            cases[-1][2] = f'{float(timing[1])/1000:.3f}s'
    if not cases:
        raise RuntimeError('JavaScript test timing evidence missing')
    lines = ['JAVASCRIPT TEST RESULTS']
    for status, name, duration in cases:
        lines.append(f'  {status:5} {duration:>12}  {name}')
    lines.extend(line for line in output.splitlines()
                 if line.startswith(('# tests ', '# pass ', '# fail ', '# cancelled ', '# skipped ', '# todo ', '# duration_ms ')))
    return '\n'.join(lines)


def coverage_summary(report):
    """Read actual raw coverage counts, without mistaking pass rate for coverage."""
    if not report.is_file():
        return 'Python coverage: not available'
    try:
        data = json.loads(report.read_text(encoding='utf-8'))
        totals = data['totals']
        return (f"Python coverage: {totals['covered_lines']}/{totals['num_statements']} statements; "
                f"{totals['covered_branches']}/{totals['num_branches']} branches; "
                f"missing statements: {totals['missing_lines']}; missing branches: {totals['missing_branches']}")
    except (ValueError, KeyError, OSError):
        return 'Python coverage: invalid report; see coverage-python.json'
