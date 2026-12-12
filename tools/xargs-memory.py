#!/usr/bin/env python3
"""Bounded-memory first-light rows. No cross-host GNU numbers or uncapped runs."""
import argparse
import importlib.util
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)
MIB = 1024 * 1024


def growth(small, large, bound):
    return x.number(large) - x.number(small) <= bound


def self_test():
    tests = [('xm-growth-at', growth(100, 100 + 2*MIB, 2*MIB)),
             ('xm-growth-over', not growth(100, 101 + 2*MIB, 2*MIB)),
             ('xm-oversize-at', growth(100, 100 + MIB, MIB)),
             ('xm-oversize-over', not growth(100, 101 + MIB, MIB)),
             ('xm-absolute-at', x.memory_ok(10*MIB, 10*MIB, MIB)),
             ('xm-absolute-over', not x.memory_ok(10*MIB, 10*MIB+1, MIB))]
    for name, ok in tests:
        print(('PASS ' if ok else 'FAIL ') + name)
    return int(not all(ok for _, ok in tests))


def compile_helpers():
    helper = ROOT / 'target/helpers'
    helper.mkdir(parents=True, exist_ok=True)
    for name in ('xsink', 'xmeasure'):
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(ROOT / ('tests/helpers/' + name + '.c')), '-o', str(helper / name)], check=True)
    return helper


def hashed(hash_value, word):
    for b in struct.pack('>I', len(word)) + word:
        hash_value = ((hash_value ^ b) * 1099511628211) & ((1 << 64) - 1)
    return hash_value


def count_file(path):
    return struct.unpack('=4Q', path.read_bytes()) if path.exists() else (0, 0, 0, 14695981039346656037)


def verify_sink(helper, work):
    """Compare the sink's constant record to the independently framed argv witness."""
    subprocess.run(['sh', str(ROOT / 'tools/build-xprobe')], cwd=ROOT, check=True)
    dest = work / 'sink-control'
    dest.mkdir()
    shutil.copyfile(helper / 'xsink', dest / 'xprobe')
    (dest / 'xprobe').chmod(0o755)
    env = dict(x.ENV, XARGS_COUNTS='counts.bin')
    groups = [[b'', bytes(range(1, 256)), b'a\nb', b'a', b'a'], [b'z']]
    for group in groups:
        argv = [b'./xprobe', b'sink'] + group
        sink = subprocess.run(argv, cwd=dest, env=env, capture_output=True, timeout=10)
        framed = subprocess.run(argv, executable=str(helper / 'xprobe'), cwd=dest, env=env,
                                capture_output=True, timeout=10)
        x.require(sink.returncode == 0 and framed.returncode == 126, 'sink/full-frame control failed')
    vectors = x.decode_commands((dest / 'argv.bin').read_bytes())
    words = [bytes.fromhex(a) for cmd in vectors for a in cmd[2:]]
    hv = 14695981039346656037
    for word in words:
        hv = hashed(hv, word)
    x.require(count_file(dest / 'counts.bin') == (2, len(words), sum(map(len, words)), hv), 'sink counts/hash differ from full framing')
    print('PASS xm-sink-framing')


def run_memory(gnu=False):
    helper = compile_helpers()
    cap = subprocess.run([str(helper / 'xmeasure'), '--cap-control'], capture_output=True)
    print(cap.stdout.decode(), end='')
    if cap.returncode:
        print('NOT-MEASURED xargs-memory reason=process-address-space-cap-not-enforced', flush=True)
        return 1
    workroot = ROOT / 'target/xargs/memory'
    workroot.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='take-', dir=workroot))
    verify_sink(helper, work)
    floor = work / 'floor'
    floor.mkdir()
    (floor / 'empty').write_bytes(b'')
    shutil.copyfile(helper / 'xsink', floor / 'xprobe')
    (floor / 'xprobe').chmod(0o755)
    f = subprocess.run([str(helper / 'xmeasure'), 'empty', 'stdout', 'stderr', './xprobe', 'sink'],
                       cwd=floor, env=dict(x.ENV, XARGS_COUNTS='counts.bin'), capture_output=True, timeout=20)
    x.require(f.returncode == 0 and f.stderr == b'', 'helper floor not measured')
    floor_measurement = json.loads(f.stdout)
    x.require(floor_measurement['status'] == 0, 'helper floor failed')
    print('XMEM-FLOOR ' + f.stdout.decode().strip(), flush=True)
    (floor / 'measurement.json').write_bytes(f.stdout)
    # All fixtures are streamed to disk with fixed-size writes, outside measurement.
    inputs = {}
    for mode in ('default', 'null', 'oversize'):
        for size in (8, 128):
            path = work / ('%s-%d.input' % (mode, size))
            block = b'a' * 65536 if mode == 'oversize' else (b'a' * 63 + (b'\0' if mode == 'null' else b'\n')) * 1024
            with path.open('wb') as out:
                for _ in range(size * 16):
                    out.write(block)
            inputs[mode, size] = path.resolve()
    programs = {t: (ROOT / 'target' / t / 'xargs').resolve() for t in ('native', 'release')}
    if gnu:
        programs['gnu'] = x.verify_oracle()
    for binary in programs.values():
        x.require(binary.is_file() and os.access(binary, os.X_OK), 'missing executable')
    results = {}
    expected_hashes = {}
    for size in (8, 128):
        hv = 14695981039346656037
        for _ in range(size * MIB // 64):
            hv = hashed(hv, b'a' * 63)
        expected_hashes[size] = hv
    fails = 0
    for tier, binary in programs.items():
        for mode in ('default', 'null', 'oversize'):
            for size in (8, 128):
                run = work / ('%s-%s-%d' % (tier, mode, size))
                run.mkdir()
                shutil.copyfile(helper / 'xsink', run / 'xprobe')
                (run / 'xprobe').chmod(0o755)
                env = dict(x.ENV, XARGS_COUNTS='counts.bin')
                flags = ['-0'] if mode == 'null' else []
                flags += ['-s4096' if mode == 'oversize' else '-s131072', './xprobe', 'sink']
                p = subprocess.run([str(helper / 'xmeasure'), str(inputs[mode, size]), 'stdout', 'stderr', str(binary)] + flags,
                                   cwd=run, env=env, capture_output=True, timeout=600)
                x.require(p.returncode == 0 and p.stderr == b'', 'measurement parent failed')
                m = json.loads(p.stdout)
                (run / 'measurement.json').write_bytes(p.stdout)
                for key in ('rss', 'user', 'system', 'minor', 'major'):
                    x.number(m[key])
                calls, args, byte_count, hv = count_file(run / 'counts.bin')
                expected_args = size * MIB // 64
                valid = (m['status'] == 1 and calls == args == byte_count == 0) if mode == 'oversize' else (
                    m['status'] == 0 and calls > 0 and args == expected_args and byte_count == args * 63)
                # A complete independently checked semantic digest is retained at every size.
                if mode != 'oversize':
                    valid = valid and hv == expected_hashes[size]
                valid = valid and (run / 'stdout').read_bytes() == b''
                if mode != 'oversize':
                    valid = valid and (run / 'stderr').read_bytes() == b''
                else:
                    valid = valid and (run / 'stderr').read_bytes() == b'xargs: argument line too long\n'
                m.update(valid=valid, calls=calls, args=args, bytes=byte_count, hash=hv)
                results[tier, mode, size] = m
                print('XMEM-SAMPLE tier=%s mode=%s mib=%d %s' % (tier, mode, size, json.dumps(m, sort_keys=True)), flush=True)
    for tier in programs:
        for mode in ('default', 'null', 'oversize'):
            small, large = (results[tier, mode, size] for size in (8, 128))
            bound = MIB if mode == 'oversize' else 2*MIB
            ok = small['valid'] and large['valid'] and growth(small['rss'], large['rss'], bound)
            if gnu:
                ok = ok and large['rss'] <= 2*results['gnu', mode, 128]['rss'] + 8*MIB
            fails += not ok
            print(('PASS ' if ok else 'FAIL ') + 'xmem-' + mode + ' tier=' + tier, flush=True)
    print('NOT-MEASURED xmem-replace reason=later-option-stage')
    print('XARGS-MEMORY rows=%d failed=%d evidence=%s' % (len(programs)*3, fails, work), flush=True)
    return int(bool(fails))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--gnu', action='store_true')
    a = ap.parse_args()
    return self_test() if a.self_test else run_memory(a.gnu)


if __name__ == '__main__':
    sys.exit(main())
