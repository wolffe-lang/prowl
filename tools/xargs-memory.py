#!/usr/bin/env python3
"""Bounded-memory first-light rows. No cross-host GNU numbers or uncapped runs."""
import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('x', ROOT / 'tools/xargs-oracle.py')
x = importlib.util.module_from_spec(spec)
spec.loader.exec_module(x)
mspec = importlib.util.spec_from_file_location('find_memory', ROOT / 'tools/memory.py')
find_memory = importlib.util.module_from_spec(mspec)
mspec.loader.exec_module(find_memory)
MIB = 1024 * 1024


def growth(small, large, bound):
    return x.number(large) - x.number(small) <= bound


def oversize_diagnostic_ok(stderr, tier, binary):
    """Exact diagnostic from the measurement launcher's argv[0], not a class regex."""
    prefix = os.fsencode(binary) if tier == 'gnu' else b'xargs'
    return stderr == prefix + b': argument line too long\n'


def self_test():
    gnu = pathlib.Path('/opt/gnu/bin/xargs')
    tests = [('xm-gnu-oversize-prefix', oversize_diagnostic_ok(b'/opt/gnu/bin/xargs: argument line too long\n', 'gnu', gnu)),
             ('xm-gnu-wrong-prefix', not oversize_diagnostic_ok(b'/other/xargs: argument line too long\n', 'gnu', gnu)),
             ('xm-gnu-short-prefix', not oversize_diagnostic_ok(b'xargs: argument line too long\n', 'gnu', gnu)),
             ('xm-prowl-oversize-prefix', oversize_diagnostic_ok(b'xargs: argument line too long\n', 'native', '/work/target/native/xargs')),
             ('xm-release-oversize-prefix', oversize_diagnostic_ok(b'xargs: argument line too long\n', 'release', '/work/target/release/xargs')),
             ('xm-prowl-wrong-prefix', not oversize_diagnostic_ok(b'/opt/gnu/bin/xargs: argument line too long\n', 'native', gnu)),
             ('xm-gnu-wrong-message', not oversize_diagnostic_ok(b'/opt/gnu/bin/xargs: other error\n', 'gnu', gnu)),
             ('xm-gnu-extra-diagnostic', not oversize_diagnostic_ok(b'/opt/gnu/bin/xargs: argument line too long\nextra\n', 'gnu', gnu)),
             ('xm-growth-at', growth(100, 100 + 2*MIB, 2*MIB)),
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
    return struct.unpack('=8Q', path.read_bytes()) if path.exists() else (0, 0, 0, 14695981039346656037, 0, 0, 0, 0)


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
    x.require(count_file(dest / 'counts.bin')[:4] == (2, len(words), sum(map(len, words)), hv), 'sink counts/hash differ from full framing')
    print('PASS xm-sink-framing')


def measured(helper, dest, input_path, binary, flags, env, kind):
    resource_path = (dest / 'time.txt').resolve()
    prefix = ['/usr/bin/time', '-l', '-o', str(resource_path)] if kind == 'bsd' else [
        '/usr/bin/time', '-f', '%M', '-o', str(resource_path)]
    started = time.monotonic()
    p = subprocess.run(prefix + [str(helper / 'xmeasure'), str(input_path), 'stdout', 'stderr', str(binary)] + flags,
                       cwd=dest, env=env, capture_output=True, timeout=600)
    wall = time.monotonic() - started
    x.require(p.returncode == 0 and p.stderr == b'', 'measurement parent failed')
    value = json.loads(p.stdout)
    peak = find_memory.parse_peak(kind, resource_path.read_text())
    x.require(peak is not None, 'malformed external time peak')
    value['wait4_rss'] = value['rss']
    value['rss'] = peak * 1024
    value['wall'] = wall
    value['rss_source'] = '/usr/bin/time-' + kind
    (dest / 'measurement.json').write_text(json.dumps(value, sort_keys=True) + '\n')
    return value


def prompt_reject(helper, work, binary, kind, tier):
    """Offer 4096 bytes (> the supported item payload) but keep EOF unavailable."""
    work.mkdir()
    shutil.copyfile(helper / 'xsink', work / 'xprobe')
    (work / 'xprobe').chmod(0o755)
    read_fd, write_fd = os.pipe()
    resource_path = (work / 'time.txt').resolve()
    prefix = ['/usr/bin/time', '-l', '-o', str(resource_path)] if kind == 'bsd' else [
        '/usr/bin/time', '-f', '%M', '-o', str(resource_path)]
    cmd = prefix + [str(helper / 'xmeasure'), '/dev/fd/%d' % read_fd, 'stdout', 'stderr',
                    str(binary), '-s4096', './xprobe', 'sink']
    p = subprocess.Popen(cmd, cwd=work, env=dict(x.ENV, XARGS_COUNTS='counts.bin'),
                         pass_fds=(read_fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (work / 'parent.pid').write_text(str(p.pid) + '\n')
    os.close(read_fd)
    before_eof = True
    broken_pipe = False
    try:
        offered = os.write(write_fd, b'a' * 4096)
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            before_eof = False
            os.close(write_fd)
            write_fd = None
            out, err = p.communicate(timeout=30)
        if write_fd is not None:
            try:
                os.write(write_fd, b'a')
            except BrokenPipeError:
                broken_pipe = True
    finally:
        if write_fd is not None:
            os.close(write_fd)
    (work / 'parent.stdout').write_bytes(out)
    (work / 'parent.stderr').write_bytes(err)
    value = json.loads(out)
    ok = p.returncode == 0 and err == b'' and offered == 4096 and before_eof and broken_pipe and value['status'] == 1
    ok = ok and count_file(work / 'counts.bin')[0] == 0
    ok = ok and oversize_diagnostic_ok((work / 'stderr').read_bytes(), tier, binary)
    print('XMEM-PRODUCER offered=%d eof-before-exit=%s broken-pipe=%s zero-calls=%s peak_wait4_bytes=%s' % (
        offered, not before_eof, broken_pipe, count_file(work / 'counts.bin')[0] == 0, value['rss']), flush=True)
    return ok


def run_memory(gnu=False):
    helper = compile_helpers()
    mac = sys.platform == 'darwin'
    sizes = (4, 64) if mac else (8, 128)
    kind = find_memory.probe_time()
    x.require(kind == ('bsd' if mac else 'gnu') and find_memory.TIME == '/usr/bin/time', 'existing time mechanism unavailable')
    cap = subprocess.run([str(helper / 'xmeasure'), '--cap-control'], capture_output=True)
    print(cap.stdout.decode(), end='')
    if mac:
        x.require(not gnu, 'no pinned macOS GNU ratio')
        print('SIZES half small_mib=4 large_mib=64 cap=none growth=finite-input-bounded parent=/usr/bin/time-l', flush=True)
    elif cap.returncode:
        print('NOT-MEASURED xargs-memory reason=process-address-space-cap-not-enforced', flush=True)
        return 1
    else:
        print('SIZES full small_mib=8 large_mib=128 cap=268435456 parent=/usr/bin/time-gnu', flush=True)
    workroot = ROOT / 'target/xargs/memory'
    workroot.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix='take-', dir=workroot))
    verify_sink(helper, work)
    floor = work / 'floor'
    floor.mkdir()
    (floor / 'empty').write_bytes(b'')
    shutil.copyfile(helper / 'xsink', floor / 'xprobe')
    (floor / 'xprobe').chmod(0o755)
    floor_measurement = measured(helper, floor, 'empty', './xprobe', ['sink'],
                                 dict(x.ENV, XARGS_COUNTS='counts.bin'), kind)
    x.require(floor_measurement['status'] == 0, 'helper floor failed')
    print('XMEM-FLOOR ' + json.dumps(floor_measurement, sort_keys=True), flush=True)
    # All fixtures are streamed to disk with fixed-size writes, outside measurement.
    inputs = {}
    input_manifest = []
    for mode in ('default', 'null', 'oversize'):
        for size in sizes:
            path = work / ('%s-%d.input' % (mode, size))
            block = b'a' * 65536 if mode == 'oversize' else (b'a' * 63 + (b'\0' if mode == 'null' else b'\n')) * 1024
            with path.open('wb') as out:
                for _ in range(size * 16):
                    out.write(block)
            inputs[mode, size] = path.resolve()
            digest = hashlib.sha256()
            with path.open('rb') as source:
                while chunk := source.read(65536):
                    digest.update(chunk)
            entry = {'mode': mode, 'mib': size, 'bytes': path.stat().st_size, 'sha256': digest.hexdigest(), 'file': path.name}
            input_manifest.append(entry)
            print('XMEM-INPUT ' + json.dumps(entry, sort_keys=True), flush=True)
    (work / 'inputs.json').write_text(json.dumps(input_manifest, indent=2) + '\n')
    programs = {t: (ROOT / 'target' / t / 'xargs').resolve() for t in ('native', 'release')}
    if gnu:
        programs['gnu'] = x.verify_oracle()
    for binary in programs.values():
        x.require(binary.is_file() and os.access(binary, os.X_OK), 'missing executable')
    results = {}
    expected_hashes = {}
    for size in sizes:
        hv = 14695981039346656037
        for _ in range(size * MIB // 64):
            hv = hashed(hv, b'a' * 63)
        expected_hashes[size] = hv
    fails = 0
    for tier, binary in programs.items():
        prompt_ok = prompt_reject(helper, work / (tier + '-producer'), binary, kind, tier)
        for mode in ('default', 'null', 'oversize'):
            for size in sizes:
                run = work / ('%s-%s-%d' % (tier, mode, size))
                run.mkdir()
                shutil.copyfile(helper / 'xsink', run / 'xprobe')
                (run / 'xprobe').chmod(0o755)
                env = dict(x.ENV, XARGS_COUNTS='counts.bin')
                flags = ['-0'] if mode == 'null' else []
                flags += ['-s4096' if mode == 'oversize' else '-s131072', './xprobe', 'sink']
                m = measured(helper, run, inputs[mode, size], binary, flags, env, kind)
                for key in ('rss', 'user', 'system', 'minor', 'major'):
                    x.number(m[key])
                calls, args, byte_count, hv, helper_peak, helper_minor, helper_major, helper_cpu_us = count_file(run / 'counts.bin')
                expected_args = size * MIB // 64
                valid = (m['status'] == 1 and calls == args == byte_count == 0) if mode == 'oversize' else (
                    m['status'] == 0 and calls > 0 and args == expected_args and byte_count == args * 63)
                # A complete independently checked semantic digest is retained at every size.
                if mode != 'oversize':
                    valid = valid and hv == expected_hashes[size]
                valid = valid and (run / 'stdout').read_bytes() == b''
                if mode == 'oversize':
                    valid = valid and prompt_ok
                if mode != 'oversize':
                    valid = valid and (run / 'stderr').read_bytes() == b''
                else:
                    valid = valid and oversize_diagnostic_ok((run / 'stderr').read_bytes(), tier, binary)
                m['time_rss'] = m['rss']
                m['rss'] = max(m['rss'], helper_peak)
                m['rss_source'] = 'maximum-of-time-and-helper'
                m.update(valid=valid, calls=calls, args=args, bytes=byte_count, hash=hv,
                         helper_peak=helper_peak, helper_minor=helper_minor, helper_major=helper_major,
                         helper_cpu_lower_bound_us=helper_cpu_us,
                         nonhelper_cpu_upper_bound=max(0, m['user'] + m['system'] - helper_cpu_us / 1e6))
                results[tier, mode, size] = m
                print('XMEM-SAMPLE tier=%s mode=%s mib=%d %s' % (tier, mode, size, json.dumps(m, sort_keys=True)), flush=True)
    for tier in programs:
        for mode in ('default', 'null', 'oversize'):
            small, large = (results[tier, mode, size] for size in sizes)
            bound = MIB if mode == 'oversize' else 2*MIB
            ok = small['valid'] and large['valid'] and growth(small['rss'], large['rss'], bound)
            if gnu:
                ok = ok and large['rss'] <= 2*results['gnu', mode, sizes[1]]['rss'] + 8*MIB
            fails += not ok
            print(('PASS ' if ok else 'FAIL ') + 'xmem-' + mode + ' tier=' + tier, flush=True)
    print('NOT-MEASURED xmem-replace reason=later-option-stage')
    print('XARGS-MEMORY rows=%d failed=%d evidence=%s' % (len(programs)*3, fails, work), flush=True)
    # These deterministic files are reproducible from inputs.json and the generator;
    # retain every sample/stream/counter, not hundreds of MiB of repeated fixture bytes.
    for path in inputs.values():
        path.unlink()
    return int(bool(fails))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--gnu', action='store_true')
    a = ap.parse_args()
    return self_test() if a.self_test else run_memory(a.gnu)


if __name__ == '__main__':
    sys.exit(main())
