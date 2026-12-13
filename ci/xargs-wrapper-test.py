#!/usr/bin/env python3
"""The xargs wrapper must run its whole manifest after a semantic leaf goes red."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
WANT = ['ci/xargs-oracle-test.py', 'ci/xargs-first-light.py', 'ci/xargs-integration.py',
        'ci/xargs-supplemental.py', 'ci/xargs-e2e.py']


def main():
    evidence = ROOT / 'target/xargs'
    evidence.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='wrapper-control-', dir=evidence))
    repo = work / 'repo'
    (repo / 'tools').mkdir(parents=True)
    (work / 'bin').mkdir()
    (work / 'home').mkdir()
    (work / 'tmp').mkdir()
    shutil.copyfile(ROOT / 'tools/check-xargs', repo / 'tools/check-xargs')
    (repo / 'tools/build-xprobe').write_text('#!/bin/sh\nexit 0\n')
    fake = work / 'bin/python3'
    fake.write_text('#!' + sys.executable + '\nimport os,sys\n'
                    'with open(os.environ["WRAPPER_LOG"],"a") as f: f.write(sys.argv[2]+"\\n")\n'
                    'sys.exit(1 if sys.argv[2]==os.environ.get("WRAPPER_FAIL") else 0)\n')
    fake.chmod(0o755)
    env = {'PATH': str(work / 'bin') + ':/usr/bin:/bin', 'HOME': str(work / 'home'),
           'TMPDIR': str(work / 'tmp'), 'SHELL': '/bin/sh', 'LC_ALL': 'C'}
    results = []
    for label, failure in [('red', WANT[0]), ('green', '')]:
        log = work / (label + '.calls')
        run = subprocess.run(['/bin/sh', str(repo / 'tools/check-xargs')], cwd=repo,
                             env=dict(env, WRAPPER_LOG=str(log), WRAPPER_FAIL=failure),
                             capture_output=True, timeout=20)
        (work / (label + '.stdout')).write_bytes(run.stdout)
        (work / (label + '.stderr')).write_bytes(run.stderr)
        calls = log.read_text().splitlines() if log.exists() else []
        if label == 'red':
            results += [('xw-continue-after-red', calls == WANT), ('xw-propagate-red', run.returncode == 1)]
        else:
            results += [('xw-all-green', run.returncode == 0 and calls == WANT)]
    for name, ok in results:
        print(('PASS ' if ok else 'FAIL ') + name)
    failures = sum(not ok for _, ok in results)
    print('XARGS-WRAPPER rows=3 failed=%d evidence=%s' % (failures, work))
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(main())
