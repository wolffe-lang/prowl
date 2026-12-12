#!/usr/bin/env python3
"""Ordered xargs oracle transport; no xargs parser or stored GNU answers are implemented here.

  python3 -I tools/xargs-oracle.py generate [--check]
  python3 -I tools/xargs-oracle.py record --helper target/helpers/xprobe --out FILE --commit SHA
  python3 -I tools/xargs-oracle.py replay --helper target/helpers/xprobe --table FILE --bin-root target

Record runs only the digest-pinned GNU binary in its pinned image/runtime. Replay needs that record,
never a table made from the candidate. Infrastructure tests use explicitly tagged fixture records
which the public replay entry point rejects. Commands, arguments and both streams retain byte order.
"""
import argparse
import contextlib
import datetime
import hashlib
import itertools
import json
import math
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CASES = ROOT / 'tests/xargs/cases.jsonl'
HELPER = ROOT / 'tests/helpers/xprobe.c'
MAGIC = b'XARGV1\0\0'
MAX_CAPTURE = 16 * 1024 * 1024
ENV = {'PATH': '.:/usr/bin:/bin', 'HOME': 'home', 'TMPDIR': 'tmp', 'LC_ALL': 'C',
       'TZ': 'UTC', 'SHELL': '/bin/sh', 'TERM': 'dumb', 'XARGS_LOG': 'argv.bin'}
CLASSES = {'child', 'trace', 'prompt', 'option', 'input', 'size', 'io', 'warning',
           'cannot-find', 'cannot-invoke', 'child-255', 'child-signal', 'unsupported'}


class Refused(Exception):
    pass


def require(ok, why):
    if not ok:
        raise Refused(why)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def file_sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def blob(value):
    if isinstance(value, dict) and set(value) == {'hex'}:
        return unhex(value['hex'])
    require(isinstance(value, str), 'argument must be text or {hex: bytes}')
    return value.encode('utf-8')


def unhex(value):
    require(isinstance(value, str) and re.fullmatch(r'(?:[0-9a-f]{2})*', value) is not None, 'noncanonical hex')
    return bytes.fromhex(value)


def diagnostics(data):
    """Classes complement exact bytes, never replace them or ignore a diagnostic's operand."""
    result = []
    for line in data.splitlines(keepends=True):
        if line == b'helper-stderr\n':
            kind = 'child'
        elif line.startswith((b'./xprobe ', b'xprobe ')):
            kind = 'trace'
        elif line.startswith(b"Try 'xargs --help'"):
            kind = 'option'
        elif line == b'\n':
            kind = 'warning'
        elif not line.startswith(b'xargs:'):
            raise Refused('unclassified stderr segment: ' + repr(line))
        elif b'not implemented' in line:
            kind = 'unsupported'  # infrastructure stub witness only
        elif b'unmatched' in line or b'null character' in line or b'NUL character' in line or b'backslash' in line:
            kind = 'input'
        elif b'warning:' in line:
            kind = 'warning'
        elif b'exited with status 255' in line:
            kind = 'child-255'
        elif b'terminated by signal' in line:
            kind = 'child-signal'
        elif b'No such file or directory' in line:
            kind = 'cannot-find'
        elif b'Permission denied' in line or b'failed to run command' in line:
            kind = 'cannot-invoke'
        elif b'too long' in line or b'cannot fit' in line or b'argument list' in line:
            kind = 'size'
        elif b'error reading' in line:
            kind = 'io'
        elif any(word in line for word in (b'unknown', b'option', b'invalid', b'number', b'value')):
            kind = 'option'
        else:
            raise Refused('unclassified xargs diagnostic: ' + repr(line))
        result.append({'class': kind, 'bytes': line.hex()})
    return result


def check_result(result):
    require(isinstance(result, dict) and set(result) == {'status', 'stdout', 'stderr', 'diagnostics', 'commands'}, 'result fields')
    require(type(result['status']) is int and -255 <= result['status'] <= 255, 'invalid process status')
    unhex(result['stdout'])
    err = unhex(result['stderr'])
    require(result['diagnostics'] == diagnostics(err), 'diagnostic classes/operands differ from raw stderr')
    require(isinstance(result['commands'], list), 'commands must be ordered vectors')
    for command in result['commands']:
        require(isinstance(command, list) and command, 'empty command vector')
        for arg in command:
            require(b'\0' not in unhex(arg), 'NUL in argv')


def command_vectors(commands):
    return [sorted(command) for command in commands]


def different(want, got):
    check_result(want)
    check_result(got)
    return [key for key in want if (command_vectors(want[key]) != command_vectors(got[key])
                                    if key == 'commands' else want[key] != got[key])]


def encode_commands(commands, start=0):
    out = bytearray()
    for index, command in enumerate(commands, start):
        out += MAGIC + struct.pack('>II', index, len(command))
        for arg in command:
            out += struct.pack('>I', len(arg)) + arg
    return bytes(out)


def decode_commands(data):
    require(len(data) <= MAX_CAPTURE, 'argv log exceeds cap')
    commands, at = [], 0

    def number():
        nonlocal at
        require(at + 4 <= len(data), 'truncated argv integer')
        n = struct.unpack_from('>I', data, at)[0]
        at += 4
        return n

    while at < len(data):
        require(data[at:at + 8] == MAGIC, 'invalid/truncated argv frame magic')
        at += 8
        require(number() == len(commands), 'argv invocation index out of order')
        argc = number()
        require(0 < argc <= 131072, 'invalid argc')
        command = []
        for _ in range(argc):
            n = number()
            require(at + n <= len(data), 'truncated argv bytes')
            arg = data[at:at + n]
            require(b'\0' not in arg, 'argv contains NUL')
            command.append(arg.hex())
            at += n
        commands.append(command)
    return commands


def generated_cases():
    alphabet = (0x61, 0x20, 0x09, 0x0a, 0x27, 0x22, 0x5c, 0x00)
    inputs = [bytes(items) for size in range(4) for items in itertools.product(alphabet, repeat=size)]
    return [{'name': 'xg-%s-%04d' % (mode, i), 'argv': flags + ['-n2', './xprobe', 'ok'], 'stdin': data.hex()}
            for mode, flags in (('default', []), ('null', ['-0'])) for i, data in enumerate(inputs)]


def hand_cases():
    def case(name, flags=(), data=b'', mode='ok', initial=()):
        return {'name': name, 'argv': list(flags) + ['./xprobe', mode] + list(initial), 'stdin': data.hex()}
    return [case('x-basic-empty'), case('x-basic-blank', data=b' \t\n'),
            case('x-basic-empty-r', ['-r']), case('x-basic-empty-quoted', data=b"'' \"\"\n"),
            case('x-basic-literals', data=b'$HOME ; *.lu\n'),
            case('x-count-two', ['-n2'], b'a b c\n', initial=['prefix']),
            case('x-null-literals', ['-0'], b'a b\0\n\0\'"\\\0'),
            case('x-null-empty', ['-0'], b'\0\0'), case('x-null-tail', ['-0'], b'a\0b'),
            case('x-eof-stop', ['-E', 'STOP'], b'a STOP\nb\n'),
            case('x-eof-disabled', ['-E', ''], b'_ a\n'),
            case('x-size-split', ['-s30'], b'aaaa bbbb cccc dddd\n'),
            case('x-stdin-null', data=b'a\n', mode='stdin'),
            case('x-stdio', data=b'a\n', mode='stdio'),
            case('x-line-posix2024', ['-L1'], b'a b\nc d\n'),
            case('x-replace-twice', ['-I{}'], b'a b\nc\n', initial=['x{}y{}']),
            *[case('x-exit-%d' % n, ['-n1'], b'a b\n', mode='exit=%d' % n) for n in (0, 1, 7, 125, 126, 127, 254, 255)]]


def all_cases():
    return hand_cases() + generated_cases()


def validate_cases(cases):
    require(cases, 'zero cases')
    seen = set()
    for case in cases:
        require(isinstance(case, dict) and set(case) == {'name', 'argv', 'stdin'}, 'case fields')
        name = case['name']
        require(isinstance(name, str) and re.fullmatch(r'[a-z0-9-]+', name) is not None, 'invalid case name')
        require(name.casefold() not in seen, 'duplicate case name')
        seen.add(name.casefold())
        require(isinstance(case['argv'], list), 'argv must be an array')
        for arg in case['argv']:
            require(b'\0' not in blob(arg), 'NUL in initial argv')
        require(len(unhex(case['stdin'])) <= 1024 * 1024, 'case input exceeds transport cap')


def fixture_header(cases):
    return {'schema': 'prowl-xargs-v1', 'origin': 'fixture', 'cases_sha256': digest(cases),
            'helper_sha256': file_sha(HELPER), 'transport_sha256': file_sha(__file__), 'environment': ENV}


def pin():
    return tomllib.loads((ROOT / 'prowl-oracle.toml').read_text())['oracle']


def validate_table(table, cases, fixture=False):
    validate_cases(cases)
    require(isinstance(table, list) and len(table) == len(cases) + 1, 'missing/duplicate/extra record rows')
    header = table[0]
    require(isinstance(header, dict), 'record header must be an object')
    require(header.get('schema') == 'prowl-xargs-v1', 'wrong table schema')
    require(header.get('origin') == ('fixture' if fixture else 'gnu'), 'fixture records cannot seed GNU replay')
    require(header.get('helper_sha256') == file_sha(HELPER), 'stale helper digest')
    require(header.get('transport_sha256') == file_sha(__file__), 'stale transport/normalizer digest')
    require(header.get('environment') == ENV and header.get('cases_sha256') == digest(cases), 'stale environment/corpus')
    if not fixture:
        p = pin()
        require(header.get('xargs_sha256') == p['xargs_sha256'], 'oracle binary digest differs')
        require(header.get('version_line') == p['xargs_version_line'] and header.get('libc') == p['glibc_line'], 'oracle runtime identity differs')
        require(re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', header.get('image', '')) is not None, 'missing immutable image id')
        require(re.fullmatch(r'[0-9a-f]{40}', header.get('commit', '')) is not None, 'missing source commit')
        require(re.fullmatch(r'[0-9a-f]{64}', header.get('helper_binary_sha256', '')) is not None, 'missing recorded helper binary digest')
        require(isinstance(header.get('recorded'), str) and header['recorded'].endswith('+00:00'), 'missing UTC record time')
        datetime.datetime.fromisoformat(header['recorded'])
    for case, row in zip(cases, table[1:]):
        require(isinstance(row, dict) and set(row) == {'name', 'case_sha256', 'result'}, 'record row fields')
        require(row['name'] == case['name'] and row['case_sha256'] == digest(case), 'stale/misordered case row')
        check_result(row['result'])
        if not fixture:
            require(not any(d['class'] == 'unsupported' for d in row['result']['diagnostics']), 'candidate scaffold is not a GNU result')


def run_case(binary, helper, case, scratch):
    validate_cases([case])
    work = pathlib.Path(scratch)
    for name in ('home', 'tmp'):
        (work / name).mkdir()
    shutil.copyfile(helper, work / 'xprobe')
    (work / 'xprobe').chmod(0o755)
    argv = [b'xargs'] + [blob(a) for a in case['argv']]
    with (work / 'stdout').open('wb') as out, (work / 'stderr').open('wb') as err:
        try:
            child = subprocess.run(argv, executable=str(pathlib.Path(binary).resolve()), cwd=work,
                                   env=ENV.copy(), input=unhex(case['stdin']), stdout=out, stderr=err,
                                   timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused('execution not measured: ' + str(e)) from e
    for path in ('stdout', 'stderr', 'argv.bin'):
        require(not (work / path).exists() or (work / path).stat().st_size <= MAX_CAPTURE, 'capture exceeds cap')
    out, err = (work / 'stdout').read_bytes(), (work / 'stderr').read_bytes()
    log = (work / 'argv.bin').read_bytes() if (work / 'argv.bin').exists() else b''
    result = {'status': child.returncode, 'stdout': out.hex(), 'stderr': err.hex(),
              'diagnostics': diagnostics(err), 'commands': decode_commands(log)}
    check_result(result)
    return result


def replay(table, cases, binaries, helper, scratch, fixture=False):
    validate_table(table, cases, fixture=fixture)
    require(binaries and helper.is_file(), 'no binaries/helper')
    failures = 0
    for tier, binary in binaries.items():
        require(binary.is_file() and os.access(binary, os.X_OK), 'missing executable for ' + tier)
        for case, entry in zip(cases, table[1:]):
            work = pathlib.Path(scratch) / tier / case['name']
            work.mkdir(parents=True)
            got = run_case(binary, helper, case, work)
            fields = different(entry['result'], got)
            if fields:
                failures += 1
                (work / 'difference.json').write_text(json.dumps({'want': entry['result'], 'got': got}, indent=2) + '\n')
            print('%s %s tier=%s fields=%s' % ('FAIL' if fields else 'PASS', case['name'], tier, ','.join(fields) or '-'))
    print('XARGS-REPLAY origin=%s tiers=%d rows=%d failed=%d' % (table[0]['origin'], len(binaries), len(cases) * len(binaries), failures))
    return bool(failures)


def verify_oracle():
    p = pin()
    require(os.environ.get('PROWL_IN_CONTAINER') == '1', 'record needs pinned oracle container')
    binary = pathlib.Path(p['xargs'])
    require(binary.is_file() and file_sha(binary) == p['xargs_sha256'], 'not the pinned GNU xargs')
    libc = subprocess.check_output(['/usr/lib/x86_64-linux-gnu/libc.so.6'], env=ENV, timeout=10).splitlines()[0].decode()
    version = subprocess.check_output([str(binary), '--version'], env=ENV, timeout=10).splitlines()[0].decode()
    require(libc == p['glibc_line'] and version == p['xargs_version_line'], 'GNU version/libc identity differs')
    return binary


def number(value):
    require(type(value) in (int, float) and math.isfinite(value) and value >= 0, 'malformed measurement')
    return value


def memory_ok(small, large, gnu, absolute=True):
    return number(large) - number(small) <= 2 * 1024 * 1024 and (not absolute or large <= 2 * number(gnu) + 8 * 1024 * 1024)


def cpu_ok(ours, gnu, tier):
    require(tier in ('native', 'release'), 'unknown tier')
    return number(ours) <= (3 if tier == 'native' else 2) * max(number(gnu), .05)


def scaling_ok(small, large):
    return number(large) <= 2.5 * max(number(small), .05)


def read_jsonl(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'duplicate JSON key: ' + key)
            result[key] = value
        return result
    return [json.loads(line, object_pairs_hook=unique) for line in pathlib.Path(path).read_text().splitlines() if line.strip()]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=('generate', 'record', 'replay'))
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--helper', type=pathlib.Path)
    ap.add_argument('--out', type=pathlib.Path)
    ap.add_argument('--table', type=pathlib.Path)
    ap.add_argument('--commit')
    ap.add_argument('--bin-root', type=pathlib.Path, default=ROOT / 'target')
    ap.add_argument('--evidence', type=pathlib.Path, default=ROOT / 'target/xargs')
    a = ap.parse_args()
    if a.mode == 'generate':
        data = ''.join(json.dumps(c, sort_keys=True) + '\n' for c in all_cases())
        if a.check:
            require(CASES.read_text() == data, 'generated xargs cases are stale')
        else:
            CASES.parent.mkdir(parents=True, exist_ok=True)
            CASES.write_text(data)
        print('XARGS-CASES hand=%d generated=%d total=%d' % (len(hand_cases()), len(generated_cases()), len(all_cases())))
        return 0
    require(a.helper is not None and a.helper.is_file(), '--helper required')
    cases = read_jsonl(CASES)
    validate_cases(cases)
    require(cases == all_cases(), 'case corpus is not the frozen generation')
    if a.mode == 'record':
        require(a.out is not None and a.commit is not None and re.fullmatch(r'[0-9a-f]{40}', a.commit) is not None, 'record needs --out and a full --commit')
        require(re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', os.environ.get('PROWL_IMAGE', '')) is not None, 'record needs immutable PROWL_IMAGE id')
    a.evidence.mkdir(parents=True, exist_ok=True)
    with contextlib.nullcontext(tempfile.mkdtemp(prefix=a.mode + '-', dir=a.evidence.resolve())) as scratch:
        print('XARGS-EVIDENCE ' + str(scratch), flush=True)
        if a.mode == 'replay':
            require(a.table is not None, '--table required; no implicit empty replay')
            return int(replay(read_jsonl(a.table), cases, {t: (a.bin_root / t / 'xargs').resolve() for t in ('native', 'release')}, a.helper.resolve(), scratch))
        require(a.out is not None and a.commit is not None, 'record needs --out and --commit')
        binary = verify_oracle()
        header = dict(fixture_header(cases), origin='gnu', commit=a.commit,
                      image=os.environ.get('PROWL_IMAGE', ''), recorded=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      helper_binary_sha256=file_sha(a.helper),
                      xargs_sha256=pin()['xargs_sha256'], version_line=pin()['xargs_version_line'], libc=pin()['glibc_line'])
        table = [header]
        for case in cases:
            work = pathlib.Path(scratch) / case['name']
            work.mkdir()
            table.append({'name': case['name'], 'case_sha256': digest(case), 'result': run_case(binary, a.helper.resolve(), case, work)})
            print('PASS recorded-' + case['name'], flush=True)
        validate_table(table, cases)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = a.out.with_suffix(a.out.suffix + '.new')
        tmp.write_text(''.join(json.dumps(r, sort_keys=True) + '\n' for r in table))
        tmp.replace(a.out)
        print('XARGS-RECORD rows=%d sha256=%s' % (len(cases), file_sha(a.out)))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Refused, OSError, ValueError, KeyError, TypeError) as e:
        print('XARGS-REFUSED ' + str(e), file=sys.stderr)
        sys.exit(2)
