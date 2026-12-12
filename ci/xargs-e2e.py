#!/usr/bin/env python3
"""Actual find -print0 output consumed by both compiled sequential xargs tiers."""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)


def main():
    root = ROOT / 'target/xargs'
    root.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='end-to-end-', dir=root))
    names = ['a space', 'line\nbreak', 'café', "quote'\";$HOME"]
    fixture = work / 'tree'
    fixture.mkdir()
    for name in names:
        (fixture / name).write_bytes(b'data\n')
    expected = b''.join(name.encode() + b'\0' for name in names)
    failures = 0
    for tier in ('native', 'release'):
        produced = subprocess.run([str(ROOT / 'target' / tier / 'find')] + names + ['-print0'], cwd=fixture,
                                  env=x.ENV.copy(), capture_output=True, timeout=20)
        ok = produced.returncode == 0 and produced.stderr == b'' and produced.stdout == expected
        dest = work / tier / 'helper'
        dest.mkdir(parents=True)
        case = {'name': 'xe-helper', 'argv': ['-0n2', './xprobe', 'ok'], 'stdin': produced.stdout.hex()}
        result = x.run_case(ROOT / 'target' / tier / 'xargs', ROOT / 'target/helpers/xprobe', case, dest)
        want = [[a.hex() for a in [b'./xprobe', b'ok'] + [n.encode() for n in names[i:i+2]]] for i in (0, 2)]
        ok = ok and result['status'] == 0 and result['stdout'] == result['stderr'] == '' and result['commands'] == want
        failures += not ok
        print(('PASS ' if ok else 'FAIL ') + 'xe-find-print0-argv tier=' + tier)
        dest = work / tier / 'real-echo'
        dest.mkdir(parents=True)
        case = {'name': 'xe-real', 'argv': ['-0', '/bin/echo'], 'stdin': produced.stdout.hex()}
        result = x.run_case(ROOT / 'target' / tier / 'xargs', ROOT / 'target/helpers/xprobe', case, dest)
        ok = result['status'] == 0 and result['stdout'] == ((' '.join(names) + '\n').encode()).hex() and result['stderr'] == ''
        failures += not ok
        print(('PASS ' if ok else 'FAIL ') + 'xe-find-print0-real-utility tier=' + tier)
    print('XARGS-E2E rows=4 failed=%d evidence=%s' % (failures, work))
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(main())
