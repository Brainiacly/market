# /marketmirror/scheduled_tests.py
"""Separate weekly runner: isolated test schema, shared test gate lock, durable outcome."""
import os, sys, subprocess, time
from . import automation
from .config import ROOT, database_url
from .repository import Repository
from filelock import FileLock, Timeout

def tick(repo, now, runner=subprocess.run):
    policy=automation.policy(repo);slot=automation.weekly_slot(policy,now).isoformat()
    previous=automation.load(repo,'weekly_tests')
    if previous.get('slot')==slot:return False
    # Catch up a missed weekly slot after the server returns; never replay every missed week.
    report=ROOT/'runtime'/'quality';report.mkdir(parents=True,exist_ok=True)
    with FileLock(str(report/'weekly-scheduler.lock'),timeout=0):
        if automation.load(repo,'weekly_tests').get('slot')==slot:return False
        if (report/'test-run.lock').exists():
            # Check whether the existing lock is held (lock files may persist after release).
            try:
                with FileLock(str(report/'test-run.lock'),timeout=0):pass
            except Timeout:return False
        env=dict(os.environ,MM_TEST_MODE='full',MM_DISABLED_TESTS='',MM_DISABLED_JS_TESTS='',MM_ENFORCE_PYTHON_COVERAGE='false',MM_ENFORCE_JS_COVERAGE='false',MM_REQUIRE_ACCEPTANCE='false')
        with (report/'weekly-tests.log').open('a',encoding='utf8') as log:
            log.write('\nScheduled slot '+slot+'\n');log.flush()
            result=runner([sys.executable,'-u',str(ROOT/'start.py'),'--test-only'],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        automation.save(repo,'weekly_tests',{'slot':slot,'completed_at':automation.utcnow().isoformat(),'exit_code':result.returncode})
        repo.event('failed' if result.returncode else 'passed','Weekly comprehensive automated test run '+('failed; see weekly-tests.log' if result.returncode else 'passed'))
        return True

def run():
    from .worker import website_ready
    while not website_ready():time.sleep(15)
    repo=Repository.connect(database_url());repo.initialize()
    try:
        while True:
            try:
                if website_ready():tick(repo,automation.utcnow())
            except Timeout:pass
            except Exception as exc:repo.event('failed','Weekly test runner error: '+type(exc).__name__)
            time.sleep(60)
    finally:repo.engine.dispose()
if __name__=='__main__':run()
