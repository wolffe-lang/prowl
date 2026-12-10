#!/usr/bin/env python3
"""The oracle image's recipe and tools, held to what they promise. python3 only; no network, no engine.

  OI1 ci/oracle.Containerfile is offline: FROM scratch and the lock's base tarball; no fetcher or URL in any RUN,
      and apt only with the options that leave it nothing but the local repository of the locked packages
      (no other source list, --no-install-recommends, the lock's want list); every digest checked twice; the
      installed versions compared with the locked ones; the signature at the pinned fingerprint; findutils made
      by an unprivileged user; its logs never printed. ci/oracle-image builds with --network none and five build
      args: prowl-oracle.toml's three digests, the packages file's digest and the want list.
  OI2 ci/oracle-inputs.lock parses: one base line at Canonical's digest, every deb line a pool path, a size and a
      sha512; want, anchor, packages and snapshot lines are read too. When it lists packages,
      ci/oracle-inputs.packages is the file its packages line names and lists exactly its deb lines' files.
      While it lists no package, ci/oracle-inputs and ci/oracle-image refuse by name with exit 75.
  OI4 the bounds: 30 s to connect and read, 180 s a file, 2,400 s the whole fetch, pauses of 10 and 20 s, a
      source asked last after 2 failures in a row.
  OI6 ci/oracle-image against a stand-in engine: the key follows the recipe's three files; a cold build gets
      --network none and the five build args, a context holding the local repository (Packages as locked, each
      package at its pool path, their sums) and is saved under --cache; a warm cache is loaded, not built.
  OI7 a packages file that is not the one the lock names is refused by name before any fetch or build (exit 1).
  OI8 the oracle is pinned: prowl-oracle.toml's find_sha256 and xargs_sha256 are sha256 digests, and its
      glibc_line is the first line of the C library the lock installs (libc6 at the version
      ci/oracle-inputs.packages names), so a lock that moves libc6 fails here until the identity is measured again.
The fetch ladder's own rows are ci/fetch-retry-test.py's inputs-* rows; the lock's are ci/oracle-lock-test.py's.

Prints PASS or FAIL per row, then ORACLE-IMAGE-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
rows = fails = 0


def say(ok, what):
    global rows, fails
    rows += 1
    fails += not ok
    print('oracle-image-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


# OI1
cf = (ROOT / 'ci' / 'oracle.Containerfile').read_text()
lock_text = (ROOT / 'ci' / 'oracle-inputs.lock').read_text()
base_file = re.search(r'^base (\S+) ', lock_text, re.M).group(1)
code = '\n'.join(line for line in cf.splitlines() if not line.lstrip().startswith('#'))
runs = re.findall(r'^RUN (.*?)(?=^\S|\Z)', code, re.M | re.S)
forbidden = re.compile(r'curl|wget|git |pip|https?://|ftp://|--network|apt |aptitude|dpkg -i')
oi = (ROOT / 'ci' / 'oracle-image').read_text()
local_only = ('set -- -o Dir::Etc::SourceList=/inputs/local.list -o Dir::Etc::SourceParts=/inputs/no-parts '
              '-o Acquire::AllowInsecureRepositories=true;')
say(code.lstrip().startswith('FROM scratch\nADD %s /' % base_file)
    and len(runs) == 2 and not any(forbidden.search(r) for r in runs)
    and code.count('apt-get') == code.count('apt-get "$@" ') == 2 and code.count(local_only) == 1
    and code.index(local_only) < code.index('apt-get')
    and "echo 'deb [trusted=yes] file:/inputs/repo ./' > /inputs/local.list" in code
    and 'install -y --no-install-recommends $WANT' in code
    and 'cmp -s /inputs/locked.txt /inputs/installed.txt' in code
    and code.count('for pass in 1 2') == 2 and 'echo "$PACKAGES_SHA256  Packages" | sha256sum -c --quiet -' in code
    and 'VALIDSIG $SIGNING_FINGERPRINT ' in code and 'setpriv --reuid=65534 --regid=65534' in code
    and not re.search(r'(cat|tail|head|less)\s+[^;|]*(configure|make)\.log', code)
    and all('ARG %s' % a in code for a in ('FINDUTILS_SHA256', 'SIG_SHA256', 'SIGNING_FINGERPRINT', 'PACKAGES_SHA256', 'WANT'))
    and "'build', '--network', 'none'" in oi
    and all("'%s=' + pin['%s']" % (a, k) in oi for a, k in (('FINDUTILS_SHA256', 'sha256'), ('SIG_SHA256', 'sig_sha256'),
                                                             ('SIGNING_FINGERPRINT', 'signing_fingerprint')))
    and "'PACKAGES_SHA256=' + lock['packages']" in oi and "'WANT=' + ' '.join(lock['want'])" in oi,
    'OI1 the image recipe is offline (apt sees only the local repository), checks every digest twice, compares '
    'the installed versions with the locked ones, and builds findutils unprivileged, unread')

# OI2
inputs = load(ROOT / 'ci' / 'oracle-inputs', 'oracle_inputs')
base, debs, sources, snapshot = inputs.parse_lock()
well = all(re.fullmatch(r'pool/\S+\.deb', d['pool']) and re.fullmatch(r'[0-9a-f]{128}', d['hex']) for d in debs)
say(len(base) == 1 and base[0]['hex'] == 'c1e67ef7b17a6300e136118bd1dc04725009cb376c1aad10abcf8cd453628d58'
    and base[0]['size'] == 29989394 and well, 'OI2 the lock parses: the base at Canonical\'s digest, %d package line(s)' % len(debs))
SAMPLE = ('# a comment\nwant gcc make\nbase b.tar.gz 3 %s http://127.0.0.1:9/b.tar.gz\nsource kept http://127.0.0.1:9/kept\n'
          'snapshot https://snapshot.ubuntu.com/ubuntu/20261210T000000Z/\n'
          'anchor noble-updates %s Wed, 09 Dec 2026 20:49:23 UTC\npackages %s\ndeb pool/main/g/gcc/gcc_1_amd64.deb 3 %s\n'
          % ('a' * 64, 'b' * 64, 'c' * 64, 'd' * 128))
sample = tempfile.NamedTemporaryFile('w', suffix='.lock', delete=False)
sample.write(SAMPLE)
sample.close()
try:
    got = inputs.parse_lock(sample.name)
    meta = inputs.lock_meta(sample.name)
    parsed = (len(got[0]) == 1 and [d['pool'] for d in got[1]] == ['pool/main/g/gcc/gcc_1_amd64.deb']
              and got[3] == 'https://snapshot.ubuntu.com/ubuntu/20261210T000000Z/'
              and meta == dict(want=['gcc', 'make'], packages='c' * 64))
except (Exception, SystemExit) as e:
    parsed = False
    print('oracle-image-test: the sample lock: %s: %s' % (type(e).__name__, str(e)[:160]))
finally:
    os.unlink(sample.name)
say(parsed, 'OI2 want, anchor, packages and snapshot lines are read (want and the packages digest kept for the image)')
if debs:
    pk_path = ROOT / 'ci' / 'oracle-inputs.packages'
    pk = pk_path.read_bytes() if pk_path.is_file() else b''
    named = sorted(re.findall(r'^Filename: (\S+)$', pk.decode(), re.M))
    say(hashlib.sha256(pk).hexdigest() == inputs.lock_meta()['packages'] and named == sorted(d['pool'] for d in debs),
        'OI2 ci/oracle-inputs.packages is the file the lock names and lists exactly its %d deb lines' % len(debs))
if not debs:
    scratch = tempfile.mkdtemp(prefix='oracle-image-test-')
    try:
        r1 = subprocess.run([sys.executable, '-I', str(ROOT / 'ci' / 'oracle-inputs'), 'fetch', scratch], capture_output=True, text=True)
        r2 = subprocess.run([sys.executable, '-I', str(ROOT / 'ci' / 'oracle-image')], capture_output=True, text=True,
                            env=dict(os.environ, PROWL_ENGINE='/nonexistent-engine'))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    say(r1.returncode == 75 and 'lists no package yet' in r1.stdout and r2.returncode == 75 and 'lists no package yet' in r2.stdout,
        'OI2 with no package pinned, fetch and the image refuse by name (exit %d, %d)' % (r1.returncode, r2.returncode))


FAKE_ENGINE = '''#!/usr/bin/env python3
import pathlib, sys
st = pathlib.Path(%r)
args = sys.argv[1:]
with open(st / 'calls', 'a') as f:
    f.write(' '.join(args) + '\\n')
has = set((st / 'has').read_text().split()) if (st / 'has').exists() else set()
def keep():
    (st / 'has').write_text('\\n'.join(sorted(has)) + '\\n')
if args[0] == 'image':
    if args[-1] in has:
        print('sha256:feed')
        sys.exit(0)
    sys.exit(125)
if args[0] == 'build':
    has |= {args[i + 1] for i, a in enumerate(args) if a == '-t'}
    keep()
if args[0] == 'save':
    pathlib.Path(args[2]).write_text('\\n'.join(sorted(has)) + '\\n')
if args[0] == 'load':
    has |= set(pathlib.Path(args[2]).read_text().split())
    keep()
if args[0] == 'tag':
    has.add(args[2])
    keep()
'''


def blob(name):
    return hashlib.sha256(name.encode()).digest() * 40


# OI6 needs filled inputs: they are written in place (the fetch ladder's rows are ci/fetch-retry-test.py's), so the
# image tool's own fetch finds every file there and asks no source.
tree = pathlib.Path(tempfile.mkdtemp(prefix='oracle-image-test-'))
try:
    (tree / 'ci').mkdir()
    shutil.copy2(ROOT / 'ci' / 'oracle-inputs', tree / 'ci' / 'oracle-inputs')
    shutil.copy2(ROOT / 'ci' / 'oracle-image', tree / 'ci' / 'oracle-image')
    shutil.copy2(ROOT / 'ci' / 'oracle.Containerfile', tree / 'ci' / 'oracle.Containerfile')
    files = {n: blob(n) for n in ('base.tar.gz', 'f.tar.xz', 'f.tar.xz.sig', 'keyring.gpg', 'd1.deb', 'd2.deb')}
    nowhere = 'http://127.0.0.1:9'
    packages = ''.join('Package: %s\nVersion: 1\nFilename: pool/main/x/%s/%s.deb\nSize: %d\n\n' % (d, d, d, len(files[d + '.deb']))
                       for d in ('d1', 'd2'))
    (tree / 'ci' / 'oracle-inputs.packages').write_text(packages)
    lines = ['want d1 d2', 'base base.tar.gz %d %s %s/base.tar.gz' % (len(files['base.tar.gz']), hashlib.sha256(files['base.tar.gz']).hexdigest(), nowhere),
             'packages ' + hashlib.sha256(packages.encode()).hexdigest()]
    for d in ('d1', 'd2'):
        lines.append('deb pool/main/x/%s/%s.deb %d %s' % (d, d, len(files[d + '.deb']), hashlib.sha512(files[d + '.deb']).hexdigest()))
    (tree / 'ci' / 'oracle-inputs.lock').write_text('\n'.join(lines) + '\n')
    (tree / 'prowl-oracle.toml').write_text(
        '[oracle]\ntarball = "f.tar.xz"\nsize = %d\nsha256 = "%s"\nurls = ["%s/f.tar.xz"]\nsig = "f.tar.xz.sig"\n'
        'sig_sha256 = "%s"\nsig_urls = ["%s/f.tar.xz.sig"]\nkeyring = "keyring.gpg"\nkeyring_urls = ["%s/keyring.gpg"]\n'
        'signing_fingerprint = "ABCD"\n' % (len(files['f.tar.xz']), hashlib.sha256(files['f.tar.xz']).hexdigest(), nowhere,
                                             hashlib.sha256(files['f.tar.xz.sig']).hexdigest(), nowhere, nowhere))
    out = tree / 'inputs'
    (out / 'gnu').mkdir(parents=True)
    (out / 'debs').mkdir()
    (out / 'base.tar.gz').write_bytes(files['base.tar.gz'])
    for n in ('f.tar.xz', 'f.tar.xz.sig', 'keyring.gpg'):
        (out / 'gnu' / n).write_bytes(files[n])
    for n in ('d1.deb', 'd2.deb'):
        (out / 'debs' / n).write_bytes(files[n])
    env = dict(os.environ, PROWL_INPUTS_PAUSE='0')

    # OI6: the image tool against a stand-in engine, over the filled inputs
    state = tree / 'engine-state'
    state.mkdir()
    fake = tree / 'engine'
    fake.write_text(FAKE_ENGINE % str(state))
    fake.chmod(0o755)
    k = load(tree / 'ci' / 'oracle-image', 'oracle_image_copy').key()
    env6 = dict(env, PROWL_ENGINE=str(fake))
    cache = tree / 'cache'
    r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-image'), '--cache', str(cache), '--inputs', str(out)],
                       capture_output=True, text=True, env=env6)
    calls = (state / 'calls').read_text() if (state / 'calls').exists() else ''
    built = [c for c in calls.splitlines() if c.startswith('build ')]
    ctx = tree / 'target' / 'oracle-context'
    sums = (ctx / 'repo.sums').read_text() if (ctx / 'repo.sums').is_file() else ''
    context_ok = ((ctx / 'repo' / 'Packages').is_file() and (ctx / 'repo' / 'Packages').read_text() == packages
                  and all((ctx / 'repo' / ('pool/main/x/%s/%s.deb' % (d, d))).is_file()
                          and (ctx / 'repo' / ('pool/main/x/%s/%s.deb' % (d, d))).read_bytes() == files[d + '.deb'] for d in ('d1', 'd2'))
                  and sorted(sums.splitlines()) == sorted('%s  pool/main/x/%s/%s.deb' % (hashlib.sha512(files[d + '.deb']).hexdigest(), d, d)
                                                          for d in ('d1', 'd2')))
    say(r.returncode == 0 and len(built) == 1 and built[0].startswith('build --network none --build-arg FINDUTILS_SHA256=%s'
                                                                         % hashlib.sha256(files['f.tar.xz']).hexdigest())
        and 'SIGNING_FINGERPRINT=ABCD' in built[0] and 'PACKAGES_SHA256=%s' % hashlib.sha256(packages.encode()).hexdigest() in built[0]
        and '--build-arg WANT=d1 d2 ' in built[0] and context_ok and (cache / (k + '.tar')).is_file()
        and 'IMAGE localhost/prowl-oracle:%s id=sha256:feed' % k in r.stdout,
        'OI6 a cold build: --network none, the five build args, the local repository in the context, saved under '
        '--cache%s' % ('' if r.returncode == 0 else ': ' + r.stdout[-300:]))
    (state / 'has').unlink(missing_ok=True)
    (state / 'calls').unlink(missing_ok=True)
    r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-image'), '--cache', str(cache), '--inputs', str(out)],
                       capture_output=True, text=True, env=env6)
    calls = (state / 'calls').read_text() if (state / 'calls').exists() else ''
    say(r.returncode == 0 and 'load -i' in calls and 'build ' not in calls, 'OI6 a warm cache is loaded, not built')
    (tree / 'ci' / 'oracle.Containerfile').write_text(cf + '\n')
    k2 = load(tree / 'ci' / 'oracle-image', 'oracle_image_copy2').key()
    say(k2 != k, 'OI6 the key follows the recipe (%s, then %s)' % (k, k2))

    # OI7: a packages file the lock does not name
    (tree / 'ci' / 'oracle-inputs.packages').write_text(packages + 'Package: d3\n')
    (state / 'calls').unlink(missing_ok=True)
    r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-image'), '--inputs', str(out)],
                       capture_output=True, text=True, env=env6)
    calls = (state / 'calls').read_text() if (state / 'calls').exists() else ''
    say(r.returncode == 1 and 'REFUSED ci/oracle-inputs.packages is not the file the lock\'s packages line names' in r.stdout
        and 'build ' not in calls and 'FETCHED' not in r.stdout,
        'OI7 a packages file the lock does not name is refused before any fetch or build (exit %d)' % r.returncode)
finally:
    shutil.rmtree(tree, ignore_errors=True)

# OI4
say((inputs.CONNECT_READ, inputs.WHOLE_FILE, inputs.PAUSES, inputs.DEMOTE_AFTER) == (30, 180, (10, 20), 2)
    and float(os.environ.get('PROWL_INPUTS_BUDGET', '2400')) == inputs.BUDGET == 2400.0,
    'OI4 the bounds: 30 s connect and read, 180 s a file, 2,400 s in all, pauses 10 and 20 s, asked last after 2')

# OI8
pin8 = tomllib.loads((ROOT / 'prowl-oracle.toml').read_text())['oracle']
pk8 = (ROOT / 'ci' / 'oracle-inputs.packages').read_text() if (ROOT / 'ci' / 'oracle-inputs.packages').is_file() else ''
libc6 = re.search(r'^Package: libc6\n(?:.+\n)*?Version: (\S+)$', pk8, re.M)
want8 = 'GNU C Library (Ubuntu GLIBC %s) stable release version %s.' % (libc6.group(1), libc6.group(1).split('-')[0]) if libc6 else None
say(all(re.fullmatch(r'[0-9a-f]{64}', pin8.get(k, '')) for k in ('find_sha256', 'xargs_sha256')) and want8 is not None
    and pin8.get('glibc_line') == want8,
    'OI8 the oracle is pinned: both digests, and the glibc line of the locked libc6 (%s; pinned %r)' % (want8, pin8.get('glibc_line')))

print('ORACLE-IMAGE-ROWS rows=%d failed=%d' % (rows, fails))
sys.exit(1 if fails else 0)
