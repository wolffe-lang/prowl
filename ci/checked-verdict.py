#!/usr/bin/env python3
"""A zero conform-run transport status is not a passing checked semantic verdict."""
import argparse
import json
import pathlib
import sys


def valid(result):
    return (isinstance(result, dict) and result.get('phase_reached') == 'run'
            and result.get('verdict') == 'exit(0)' and result.get('diagnostics') == []
            and result.get('warnings') == [])


def self_test():
    good = {'phase_reached': 'run', 'verdict': 'exit(0)', 'diagnostics': [], 'warnings': []}
    tests = [('checked-success', good, True),
             ('checked-trap', dict(good, verdict='trap(assert)'), False),
             ('checked-decline', dict(good, verdict='unsupported'), False),
             ('checked-wrong-phase', dict(good, phase_reached='typecheck'), False),
             ('checked-diagnostic', dict(good, diagnostics=[{'code': 'error'}]), False),
             ('checked-warning', dict(good, warnings=[{'code': 'warning'}]), False)]
    failures = 0
    for name, value, want in tests:
        ok = valid(value) == want
        failures += not ok
        print(('PASS ' if ok else 'FAIL ') + name)
    print('CHECKED-VERDICT rows=%d failed=%d' % (len(tests), failures))
    return int(bool(failures))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('path', nargs='?', type=pathlib.Path)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.path is None:
        ap.error('path required')
    try:
        value = json.loads(a.path.read_text())
        ok = valid(value)
    except (OSError, ValueError, TypeError):
        ok = False
    print('CHECKED-SEMANTIC %s file=%s' % ('PASS' if ok else 'FAIL', a.path))
    return int(not ok)


if __name__ == '__main__':
    sys.exit(main())
