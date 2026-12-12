#!/usr/bin/env python3
"""tools/build names the release tier's clang and holds it to its floor whenever it builds that tier.

    python3 -I ci/build-test.py

Own code. Each row copies tools/build and what it sources (tools/lib-toolchain.sh, tools/lib-toml.sh,
tools/clang-identity, wolf-toolchain.toml) into a scratch root and runs it there with a fake wolf, lupin and std
that answer the pin (the fake wolf writes each program it is asked for and compiles nothing) and a fake clang first
on PATH. So nothing is built and nothing in the repository is written.

- build-all-names-clang: `tools/build --all` with clang 18 first on PATH prints `IDENTITY clang <its line>` before
  the first program and builds the four programs, exit 0.
- build-default-names-clang: `tools/build` with no option does the same (`--all` is the default).
- build-all-refuses-clang-14: `tools/build --all` with clang 14 first on PATH is refused by name before any program
  is built, exit 75.
- build-all-refuses-no-clang: `tools/build --all` with no clang to call is refused by name, exit 75.
- build-native-needs-no-clang: `tools/build --native` with clang 14 first on PATH names no clang and builds the
  native tier's two programs, exit 0: the native tier does not compile through clang.
- build-release-names-clang: `tools/build --release` with clang 18 names it and builds two programs, exit 0.
- build-release-refuses-clang-14 and build-static-refuses-clang-14: `--release` and `--static` with clang 14 are
  refused by name, exit 75, nothing built.

Prints PASS or FAIL per row, then `BUILD-ROWS rows=N failed=M`; exit 1 when any row fails.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COPIED = ['tools/build', 'tools/lib-toolchain.sh', 'tools/lib-toml.sh', 'tools/clang-identity',
          'wolf-toolchain.toml']
CLANG_18 = 'Ubuntu clang version 18.1.3 (1ubuntu1)'
CLANG_14 = 'Ubuntu clang version 14.0.0-1ubuntu1.1'
REFUSED_14 = "REFUSED clang 14 is below 15, the release tier's floor"

FAKE_WOLF = '''#!/bin/sh
# a fake wolf: answers the pin and writes each program it is asked for
if [ "${1:-}" = --version ]; then
    echo '%s'
    exit 0
fi
out=
while [ $# -gt 0 ]; do
    if [ "$1" = -o ]; then
        out=$2
        shift
    fi
    shift
done
[ -n "$out" ] || exit 2
echo fake >"$out"
'''

FAKE_LUPIN = '''#!/bin/sh
echo '%s'
'''

FAKE_CLANG = '''#!/bin/sh
echo '%s'
echo 'Target: x86_64-pc-linux-gnu'
'''


def pin_value(section, key):
    sect = None
    with open(os.path.join(ROOT, 'wolf-toolchain.toml'), encoding='utf-8') as f:
        for ln in f:
            ln = ln.strip()
            if ln.startswith('['):
                sect = ln.strip('[]')
            elif sect == section and ln.split('=', 1)[0].strip() == key:
                return ln.split('=', 1)[1].strip().strip('"')
    raise SystemExit('build-test: no %s %s in wolf-toolchain.toml' % (section, key))


def script(path, text):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    os.chmod(path, 0o755)


def scratch(work, clang_line):
    """A scratch root holding tools/build and what it reads, the fake toolchain and (unless None) a fake clang."""
    root = os.path.join(work, 'root')
    for rel in COPIED:
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, rel), os.path.join(root, rel))
    os.makedirs(os.path.join(root, 'src'))
    for prog in ('find', 'xargs'):
        open(os.path.join(root, 'src', prog + '.lu'), 'w').close()
    tc = os.path.join(work, 'toolchain')
    os.makedirs(os.path.join(tc, 'std'))
    script(os.path.join(tc, 'wolf'), FAKE_WOLF % pin_value('wolf', 'version_line'))
    script(os.path.join(tc, 'lupin'), FAKE_LUPIN % pin_value('lupin', 'version_line'))
    open(os.path.join(tc, 'libwolf_rt.a'), 'w').close()
    with open(os.path.join(tc, 'std', 'STD-REV'), 'w') as f:
        f.write(pin_value('std', 'rev'))
    bin_dir = os.path.join(work, 'bin')
    os.makedirs(bin_dir)
    if clang_line is not None:
        script(os.path.join(bin_dir, 'clang'), FAKE_CLANG % clang_line)
    env = {
        'PATH': bin_dir + os.pathsep + '/usr/bin' + os.pathsep + '/bin',
        'HOME': work,
        'WOLF_BIN': os.path.join(tc, 'wolf'),
        'LUPIN_BIN': os.path.join(tc, 'lupin'),
        'WOLF_STD': os.path.join(tc, 'std'),
    }
    return root, env


def built(root):
    out = []
    for tier in ('native', 'release', 'static'):
        for prog in ('find', 'xargs'):
            if os.path.isfile(os.path.join(root, 'target', tier, prog)):
                out.append('%s/%s' % (tier, prog))
    return out


def build(work, args, clang_line, extra_env=None):
    root, env = scratch(work, clang_line)
    if extra_env:
        env.update(extra_env)
    p = subprocess.run([os.path.join(root, 'tools', 'build')] + args, cwd=root, env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    return p.returncode, p.stdout.decode('utf-8', 'replace'), built(root)


def names_then_builds(rc, out, progs, want):
    lines = out.splitlines()
    ident = [i for i, ln in enumerate(lines) if ln == 'IDENTITY clang ' + CLANG_18]
    first = [i for i, ln in enumerate(lines) if ln.startswith('build: target/')]
    if rc != 0:
        return 'exit %d, not 0: %s' % (rc, out.strip()[-300:])
    if not ident:
        return 'no "IDENTITY clang %s" line: %s' % (CLANG_18, out.strip()[-300:])
    if first and ident[0] > first[0]:
        return 'the identity line comes after the first program'
    if progs != want:
        return 'built %s, not %s' % (progs, want)
    return ''


def refused(rc, out, progs, why):
    if rc != 75:
        return 'exit %d, not 75; built %s: %s' % (rc, progs, out.strip()[-300:])
    if why not in out:
        return 'no "%s" in: %s' % (why, out.strip()[-300:])
    if progs:
        return 'built %s before the refusal' % progs
    return ''


ALL = ['native/find', 'native/xargs', 'release/find', 'release/xargs']


def row_all_names(work):
    return names_then_builds(*build(work, ['--all'], CLANG_18), want=ALL)


def row_default_names(work):
    return names_then_builds(*build(work, [], CLANG_18), want=ALL)


def row_all_refuses_14(work):
    return refused(*build(work, ['--all'], CLANG_14), why=REFUSED_14)


def row_all_refuses_none(work):
    rc, out, progs = build(work, ['--all'], None, {'WOLF_CLANG': 'prowl-no-such-clang'})
    return refused(rc, out, progs, why='REFUSED clang: no prowl-no-such-clang on PATH')


def row_native_needs_none(work):
    rc, out, progs = build(work, ['--native'], CLANG_14)
    if rc != 0:
        return 'exit %d, not 0: %s' % (rc, out.strip()[-300:])
    if 'IDENTITY clang' in out or 'REFUSED' in out:
        return 'the native tier named or refused a clang: %s' % out.strip()[-300:]
    if progs != ['native/find', 'native/xargs']:
        return 'built %s' % progs
    return ''


def row_release_names(work):
    return names_then_builds(*build(work, ['--release'], CLANG_18), want=['release/find', 'release/xargs'])


def row_release_refuses_14(work):
    return refused(*build(work, ['--release'], CLANG_14), why=REFUSED_14)


def row_static_refuses_14(work):
    return refused(*build(work, ['--static'], CLANG_14), why=REFUSED_14)


ROWS = [
    ('build-all-names-clang', row_all_names),
    ('build-default-names-clang', row_default_names),
    ('build-all-refuses-clang-14', row_all_refuses_14),
    ('build-all-refuses-no-clang', row_all_refuses_none),
    ('build-native-needs-no-clang', row_native_needs_none),
    ('build-release-names-clang', row_release_names),
    ('build-release-refuses-clang-14', row_release_refuses_14),
    ('build-static-refuses-clang-14', row_static_refuses_14),
]


def main():
    failed = 0
    for name, row in ROWS:
        work = tempfile.mkdtemp(prefix='prowl-build-test-')
        try:
            try:
                got = row(work)
            except Exception as e:
                got = '%s: %s' % (type(e).__name__, e)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if got:
            got = ' | '.join(ln for ln in got.splitlines() if ln.strip())
            failed += 1
            print('FAIL %s %s' % (name, got), flush=True)
        else:
            print('PASS %s' % name, flush=True)
    print('BUILD-ROWS rows=%d failed=%d' % (len(ROWS), failed), flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
