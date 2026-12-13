#!/usr/bin/env python3
"""Independent contract integration rows. Expected values are not GNU fixture records."""
import importlib.util
import json
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)


def case(name, flags, data, mode='ok', initial=()):
    return {'name': name, 'argv': list(flags) + ['./xprobe', mode] + list(initial), 'stdin': data.hex()}


def result(args=(), status=0, out=b'', err=b''):
    return {'status': status, 'stdout': out.hex(), 'stderr': err.hex(),
            'diagnostics': x.diagnostics(err),
            'commands': [[a.hex() for a in cmd] for cmd in args]}


def rows():
    prefix = [b'./xprobe', b'ok']
    return [
        (case('xb-count-prefix', ['-n1'], b'a b\n', initial=['p']), result([prefix + [b'p', b'a'], prefix + [b'p', b'b']])),
        (case('xb-null-empty-r', ['-0r'], b''), result()),
        (case('xb-blank-r', ['-r'], b' \t\n'), result()),
        (case('xb-size-exact', ['-s16'], b'abc\n'), result([prefix + [b'abc']])),
        (case('xb-size-over', ['-s16'], b'abcd\n'), result(status=1, err=b'xargs: argument line too long\n')),
        (case('xb-size-strict', ['-xs30'], b'aaaa bbbb cccc dddd\n'), result([prefix + [b'aaaa', b'bbbb', b'cccc'], prefix + [b'dddd']])),
        (case('xb-size-strict-count', ['-n4', '-xs30'], b'aaaa bbbb cccc dddd\n'), result(status=1, err=b'xargs: argument list too long\n')),
        (case('xb-trace-plain', ['-t'], b'a b\n'), result([prefix + [b'a', b'b']], err=b'./xprobe ok a b\n')),
        (case('xb-utf8-invalid', ['-0'], b'\xff\0'), result(status=1, err=b'xargs: passing an argument that is not UTF-8 to a command is not implemented in this build yet\n')),
        (case('xb-utf8-after-dispatch', ['-0n1'], b'a\0\xff\0'), result([prefix + [b'a']], status=1, err=b'xargs: passing an argument that is not UTF-8 to a command is not implemented in this build yet\n')),
        ({'name': 'x-exit-mixed-255', 'argv': ['-n1', './xprobe'], 'stdin': b'exit=1\nexit=255\nok\n'.hex()}, result([[b'./xprobe', b'exit=1'], [b'./xprobe', b'exit=255']], status=124, err=b'xargs: ./xprobe: exited with status 255; aborting\n')),
        (case('xb-signal', ['-n1'], b'a b\n', mode='signal'), result([[b'./xprobe', b'signal', b'a']], status=125, err=b'xargs: ./xprobe: terminated by signal 15\n')),
        ({'name': 'xb-real-utility', 'argv': ['/bin/echo'], 'stdin': b'hi\n'.hex()}, result(out=b'hi\n')),
        ({'name': 'xb-path-search', 'argv': ['xprobe', 'ok'], 'stdin': b'a\n'.hex()}, result([[b'xprobe', b'ok', b'a']])),
        ({'name': 'xb-default-echo', 'argv': [], 'stdin': b'ok a\n'.hex()}, result([[b'echo', b'ok', b'a']])),
        ({'name': 'xb-initial-utf8', 'argv': ['./xprobe', 'ok', {'hex': 'ff'}], 'stdin': b'a\n'.hex()}, result(status=1, err=b'xargs: passing an argument that is not UTF-8 to a command is not implemented in this build yet\n')),
        (case('xb-invalid-whole-batch', ['-0n2'], b'a\0\xff\0'), result(status=1, err=b'xargs: passing an argument that is not UTF-8 to a command is not implemented in this build yet\n')),
        ({'name': 'xb-missing', 'argv': ['./missing'], 'stdin': b'a\n'.hex()}, result(status=127, err=b"xargs: failed to run command './missing': No such file or directory\n")),
        ({'name': 'xb-denied', 'argv': ['./denied'], 'stdin': b'a\n'.hex()}, result(status=126, err=b"xargs: failed to run command './denied': Permission denied\n")),
    ]


def main():
    evidence = ROOT / 'target/xargs'
    evidence.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='integration-', dir=evidence))
    fails = count = 0
    for tier in ('native', 'release'):
        for c, want in rows():
            dest = work / tier / c['name']
            dest.mkdir(parents=True)
            if c['name'] == 'xb-default-echo':
                shutil.copyfile(ROOT / 'target/helpers/xprobe', dest / 'echo')
                (dest / 'echo').chmod(0o755)
            if c['name'] == 'xb-denied':
                (dest / 'denied').write_bytes(b'not executable\n')
                (dest / 'denied').chmod(0o600)
            try:
                got = x.run_case(ROOT / 'target' / tier / 'xargs', ROOT / 'target/helpers/xprobe', c, dest)
                fields = x.different(want, got)
            except x.Refused as error:
                got = {'harness_error': str(error)}
                fields = ['unclassified-or-invalid-result']
            count += 1
            fails += bool(fields)
            if fields:
                (dest / 'difference.json').write_text(json.dumps({'want': want, 'got': got}, indent=2) + '\n')
            print(('FAIL ' if fields else 'PASS ') + c['name'] + ' tier=' + tier + ' fields=' + (','.join(fields) or '-'))
    assert count == 38
    print('XARGS-INTEGRATION rows=%d failed=%d evidence=%s' % (count, fails, work))
    return int(bool(fails))


if __name__ == '__main__':
    sys.exit(main())
