#!/usr/bin/env python3
"""The oracle image's recipe and tools, held to what they promise. python3 only; no network, no engine.

  OI1 ci/oracle.Containerfile is offline: FROM scratch and the lock's base tarball; no package manager, fetcher
      or URL in any RUN; every digest checked twice; the signature at the pinned fingerprint; findutils made by
      an unprivileged user; its logs never printed. ci/oracle-image builds with --network none and
      prowl-oracle.toml's three digests as the build args.
  OI2 ci/oracle-inputs.lock parses: one base line at Canonical's digest, every deb line a pool path, a size and a
      sha512. While it lists no package, ci/oracle-inputs and ci/oracle-image refuse by name with exit 75.
  OI4 the bounds: 30 s to connect and read, 180 s a file, 2,400 s the whole fetch, pauses of 10 and 20 s, a
      source skipped after 2 failures in a row.
  OI5 `lock-from` turns apt's --print-uris lines, and the same lines with a set name in front, into sorted deb
      lines; other sets and noise are dropped.
  OI6 ci/oracle-image against a stand-in engine: the key follows the recipe's three files; a cold build gets
      --network none and the three build args and is saved under --cache; a warm cache is loaded, not built.
The fetch ladder's own rows are ci/fetch-retry-test.py's inputs-* rows.

Prints PASS or FAIL per row, then ORACLE-IMAGE-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import hashlib
import http.server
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
import threading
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
forbidden = re.compile(r'apt-get|apt |curl|wget|git |pip|https?://|--network')
oi = (ROOT / 'ci' / 'oracle-image').read_text()
say(code.lstrip().startswith('FROM scratch\nADD %s /' % base_file)
    and len(runs) == 2 and not any(forbidden.search(r) for r in runs)
    and code.count('for pass in 1 2') == 2
    and 'VALIDSIG $SIGNING_FINGERPRINT ' in code and 'setpriv --reuid=65534 --regid=65534' in code
    and not re.search(r'(cat|tail|head|less)\s+[^;|]*(configure|make)\.log', code)
    and all('ARG %s' % a in code for a in ('FINDUTILS_SHA256', 'SIG_SHA256', 'SIGNING_FINGERPRINT'))
    and "'build', '--network', 'none'" in oi
    and all("'%s=' + pin['%s']" % (a, k) in oi for a, k in (('FINDUTILS_SHA256', 'sha256'), ('SIG_SHA256', 'sig_sha256'),
                                                             ('SIGNING_FINGERPRINT', 'signing_fingerprint'))),
    'OI1 the image recipe is offline, checks every digest twice and builds findutils unprivileged, unread')

# OI2
inputs = load(ROOT / 'ci' / 'oracle-inputs', 'oracle_inputs')
base, debs, sources = inputs.parse_lock()
well = all(re.fullmatch(r'pool/\S+\.deb', d['pool']) and re.fullmatch(r'[0-9a-f]{128}', d['hex']) for d in debs)
say(len(base) == 1 and base[0]['hex'] == 'c1e67ef7b17a6300e136118bd1dc04725009cb376c1aad10abcf8cd453628d58'
    and base[0]['size'] == 29989394 and well, 'OI2 the lock parses: the base at Canonical\'s digest, %d package line(s)' % len(debs))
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
    lines = ['base base.tar.gz %d %s %s/base.tar.gz' % (len(files['base.tar.gz']), hashlib.sha256(files['base.tar.gz']).hexdigest(), nowhere)]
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
    say(r.returncode == 0 and len(built) == 1 and built[0].startswith('build --network none --build-arg FINDUTILS_SHA256=%s'
                                                                         % hashlib.sha256(files['f.tar.xz']).hexdigest())
        and 'SIGNING_FINGERPRINT=ABCD' in built[0] and (cache / (k + '.tar')).is_file()
        and 'IMAGE localhost/prowl-oracle:%s id=sha256:feed' % k in r.stdout,
        'OI6 a cold build: --network none, the three build args, saved under --cache%s' % ('' if r.returncode == 0 else ': ' + r.stdout[-300:]))
    (state / 'has').unlink()
    (state / 'calls').unlink()
    r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-image'), '--cache', str(cache), '--inputs', str(out)],
                       capture_output=True, text=True, env=env6)
    calls = (state / 'calls').read_text() if (state / 'calls').exists() else ''
    say(r.returncode == 0 and 'load -i' in calls and 'build ' not in calls, 'OI6 a warm cache is loaded, not built')
    (tree / 'ci' / 'oracle.Containerfile').write_text(cf + '\n')
    k2 = load(tree / 'ci' / 'oracle-image', 'oracle_image_copy2').key()
    say(k2 != k, 'OI6 the key follows the recipe (%s, then %s)' % (k, k2))
finally:
    shutil.rmtree(tree, ignore_errors=True)

# OI4
say((inputs.CONNECT_READ, inputs.WHOLE_FILE, inputs.PAUSES, inputs.SKIP_AFTER) == (30, 180, (10, 20), 2)
    and float(os.environ.get('PROWL_INPUTS_BUDGET', '2400')) == inputs.BUDGET == 2400.0,
    'OI4 the bounds: 30 s connect and read, 180 s a file, 2,400 s in all, pauses 10 and 20 s, skip after 2')

# OI5
apt = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
apt.write("noise line\n'http://archive.ubuntu.com/ubuntu/pool/main/g/gcc-13/gcc-13_1_amd64.deb' gcc-13_1_amd64.deb 12 SHA512:%s\n"
          "full http://security.ubuntu.com/ubuntu/pool/main/a/a/a_1_amd64.deb a_1_amd64.deb 3 SHA512:%s\n"
          "oracle http://archive.ubuntu.com/ubuntu/pool/main/o/o/o_1_amd64.deb o_1_amd64.deb 3 SHA512:%s\n" % ('a' * 128, 'B' * 128, 'c' * 128))
apt.close()
r = subprocess.run([sys.executable, '-I', str(ROOT / 'ci' / 'oracle-inputs'), 'lock-from', apt.name], capture_output=True, text=True)
os.unlink(apt.name)
say(r.returncode == 0 and r.stdout.splitlines() == ['deb pool/main/a/a/a_1_amd64.deb 3 ' + 'b' * 128,
                                                    'deb pool/main/g/gcc-13/gcc-13_1_amd64.deb 12 ' + 'a' * 128],
    'OI5 lock-from: apt\'s lines and the full set\'s, sorted; the other set and noise dropped')

print('ORACLE-IMAGE-ROWS rows=%d failed=%d' % (rows, fails))
sys.exit(1 if fails else 0)
