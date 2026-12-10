#!/usr/bin/env python3
"""ci/oracle-lock: the oracle image's package closure, resolved from Ubuntu's signed indexes, never from a
resolver that needs the archive to work. Its rows and their fixtures (a stand-in archive signed with a throwaway
key) need python3, gpg and gpgv. python3 only otherwise; no network.

  LK1 versions compare as dpkg compares them (epochs, revisions, tildes, letters, digit runs).
  LK2 an InRelease is taken only when gpgv verifies it against the keyring of the pinned base (a tampered one,
      and one signed by another key, are refused by name), and a Packages.xz only at the SHA256 and size its
      InRelease names.
  LK3 the closure: the wanted packages at their highest version in the release, updates and security pockets
      (never backports); a dependency the base already meets is left alone; a versioned dependency the base does
      not meet upgrades the base package; the first installable alternative is taken; a virtual package goes to
      its one provider; Pre-Depends count as Depends; a Breaks on a base package upgrades it.
  LK4 a dependency no index can meet is refused by name, and no lock is written.
  LK5 what it writes: the lock's want, base, snapshot and source lines kept, one anchor line per pocket (its
      InRelease's sha256 and Date) and one sorted deb line per package (pool path, size, sha512, all from the
      signed index); the packages file holds exactly the closure's stanzas as the index gives them; a second run
      writes the same bytes.
  LK6 --check re-anchors a committed lock later: each deb line through the live archive's signed indexes first,
      and through the snapshot's (at the lock's own snapshot line) for a version the live archive no longer
      lists; a deb line no verified index lists at its size and sha512 is refused by name, and so is a packages
      file that is not the one the lock names.

Prints PASS or FAIL per row, then ORACLE-LOCK-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import gzip
import hashlib
import http.server
import importlib.machinery
import importlib.util
import io
import lzma
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import re
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOL = ROOT / 'ci' / 'oracle-lock'
rows = fails = 0


def say(ok, what):
    global rows, fails
    rows += 1
    fails += not ok
    print('oracle-lock-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)


def load():
    loader = importlib.machinery.SourceFileLoader('oracle_lock', str(TOOL))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('oracle_lock', loader))
    loader.exec_module(module)
    return module


try:
    lock = load()
except Exception as e:  # the tool is not this shape yet: every row below is red, by name
    lock = None
    print('oracle-lock-test: the tool does not load as the resolver (%s: %s)' % (type(e).__name__, str(e)[:120]))

# LK1
ORDER = [('1.0', '1.0-0', 0), ('1.0~rc1', '1.0', -1), ('1.0', '1.0a', -1), ('1:1.0', '2.0', 1), ('1.0-1', '1.0-1ubuntu1', -1),
         ('2.39-0ubuntu8.7', '2.39-0ubuntu8.10', -1), ('1.2.10', '1.2.9', 1), ('1.0+dfsg', '1.0', 1), ('1.0~', '1.0~~', 1),
         ('0:1.0', '1.0', 0), ('3.0-1~24.04', '3.0-1', -1)]
if lock is None or not hasattr(lock, 'vercmp'):
    say(False, 'LK1 there is no vercmp to compare versions with')
else:
    bad = ['%s %s %s' % (a, b, w) for a, b, w in ORDER if (lock.vercmp(a, b) > 0) - (lock.vercmp(a, b) < 0) != w
           or (lock.vercmp(b, a) > 0) - (lock.vercmp(b, a) < 0) != -w]
    say(not bad, 'LK1 dpkg version order on %d pairs%s' % (len(ORDER), ': wrong for ' + '; '.join(bad) if bad else ''))


# ---- a stand-in archive, signed with a throwaway key ----
def stanza(pkg, ver, deps='', extra=''):
    data = ('%s %s %s' % (pkg, ver, deps)).encode() * 3
    pool = 'pool/main/%s/%s/%s_%s_amd64.deb' % (pkg[0], pkg, pkg, ver.split(':')[-1])
    text = 'Package: %s\nVersion: %s\nArchitecture: amd64\n%s%sFilename: %s\nSize: %d\nSHA256: %s\nSHA512: %s\n' % (
        pkg, ver, ('Depends: %s\n' % deps) if deps else '', extra, pool, len(data), hashlib.sha256(data).hexdigest(),
        hashlib.sha512(data).hexdigest())
    return text, pool, data


POCKETS = {
    'noble': [stanza('libc6', '2.0'), stanza('liba', '1.0'), stanza('mawk', '1.3'), stanza('libold', '1.0'),
              stanza('tool', '1.0', 'libc6 (>= 2.1), liba'), stanza('helper', '1.0', 'libc6'),
              stanza('newpkg', '1.0', '', 'Breaks: libold (<< 2.0)\n'),
              stanza('picky', '1.0', 'gone | helper, awk', 'Pre-Depends: liba (>= 1.0)\n'),
              stanza('libz', '1.0')],
    'noble-updates': [stanza('libc6', '2.1'), stanza('tool', '1.1', 'libc6 (>= 2.1), liba'), stanza('libold', '2.0'),
                      stanza('mawk', '1.4', '', 'Provides: awk\n')],
    'noble-security': [stanza('liba', '1.0')],
    'noble-backports': [stanza('tool', '9.0', 'libc6')],
}
BASE_STATUS = ''.join('Package: %s\nStatus: install ok installed\nVersion: %s\nArchitecture: amd64\n%s\n' % (p, v, x)
                      for p, v, x in (('libc6', '2.0', ''), ('liba', '1.0', ''), ('mawk', '1.3', 'Provides: awk\n'),
                                      ('libold', '1.0', ''), ('libz', '0.9', '')))
WANT_CLOSURE = {'tool': '1.1', 'libc6': '2.1', 'picky': '1.0', 'helper': '1.0', 'newpkg': '1.0', 'libold': '2.0'}


class Archive:
    def __init__(self, root):
        self.root = root
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = srv.root / self.path.lstrip('/')
                body = path.read_bytes() if path.is_file() else None
                self.send_response(200 if body is not None else 404)
                self.send_header('Content-Length', str(len(body or b'')))
                self.end_headers()
                self.wfile.write(body or b'')

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d/' % self.httpd.server_address[1]


def gpg(home, *args, data=None):
    return subprocess.run(['gpg', '--batch', '--homedir', str(home), '--pinentry-mode', 'loopback', '--passphrase', '']
                          + list(args), input=data, capture_output=True)


def build_world(tmp):
    """A signed archive under tmp/archive, a base tarball whose sources point at it, a lock, and a pin file."""
    homes = {}
    for who in ('ubuntu', 'other'):
        homes[who] = tmp / ('gnupg-' + who)
        homes[who].mkdir(mode=0o700)
        r = gpg(homes[who], '--quick-gen-key', '%s stand-in <%s@invalid>' % (who, who), 'default', 'default', 'never')
        if r.returncode:
            raise RuntimeError('gpg could not make a key: ' + r.stderr.decode()[-200:])
    keyring = gpg(homes['ubuntu'], '--export').stdout
    archive = tmp / 'archive'
    for suite, entries in POCKETS.items():
        write_pocket(archive, homes['ubuntu'], suite, entries)
    for home in homes.values():
        subprocess.run(['gpgconf', '--homedir', str(home), '--kill', 'all'], capture_output=True)
    return homes, keyring, archive


def write_pocket(archive, home, suite, entries):
    d = archive / 'dists' / suite
    (d / 'main' / 'binary-amd64').mkdir(parents=True, exist_ok=True)
    packages = '\n'.join(t for t, _, _ in entries).encode() + b'\n'
    xz = lzma.compress(packages)
    (d / 'main' / 'binary-amd64' / 'Packages.xz').write_bytes(xz)
    for _, pool, data in entries:
        (archive / pool).parent.mkdir(parents=True, exist_ok=True)
        (archive / pool).write_bytes(data)
    release = ('Origin: Ubuntu\nSuite: %s\nDate: Thu, 10 Dec 2026 00:00:00 UTC\nSHA256:\n %s %d main/binary-amd64/Packages.xz\n'
               % (suite, hashlib.sha256(xz).hexdigest(), len(xz)))
    signed = gpg(home, '--clearsign', '--output', '-', data=release.encode())
    if signed.returncode:
        raise RuntimeError('gpg could not sign %s: %s' % (suite, signed.stderr.decode()[-200:]))
    (d / 'InRelease').write_bytes(signed.stdout)
    subprocess.run(['gpgconf', '--homedir', str(home), '--kill', 'all'], capture_output=True)


def base_tarball(tmp, keyring, url):
    sources = ('Types: deb\nURIs: %s\nSuites: noble noble-updates noble-backports\nComponents: main\n'
               'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n\nTypes: deb\nURIs: %s\nSuites: noble-security\n'
               'Components: main\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n' % (url, url))
    out = tmp / 'base.tar.gz'
    with tarfile.open(out, 'w:gz') as t:
        for name, data in (('var/lib/dpkg/status', BASE_STATUS.encode()),
                           ('usr/share/keyrings/ubuntu-archive-keyring.gpg', keyring),
                           ('etc/apt/sources.list.d/ubuntu.sources', sources.encode())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out


def tree_for(tmp, base, want='tool picky newpkg'):
    tree = tmp / 'tree'
    if tree.exists():
        shutil.rmtree(tree)
    (tree / 'ci').mkdir(parents=True)
    shutil.copy2(TOOL, tree / 'ci' / 'oracle-lock')
    digest = hashlib.sha256(base.read_bytes()).hexdigest()
    (tree / 'ci' / 'oracle-inputs.lock').write_text(
        '# a test lock\nwant %s\nbase base.tar.gz %d %s http://127.0.0.1:9/base.tar.gz\nsource kept http://127.0.0.1:9/kept\n'
        % (want, base.stat().st_size, digest))
    return tree


def run(tree, base, *extra):
    r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-lock'), '--base', str(base),
                        '--snapshot-stamp', '20261210T000000Z'] + list(extra),
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


tmp = pathlib.Path(tempfile.mkdtemp(prefix='oracle-lock-test-'))
srv = None
try:
    homes, keyring, archive = build_world(tmp)
    srv = Archive(archive)
    base = base_tarball(tmp, keyring, srv.url)

    # LK3 and LK5
    tree = tree_for(tmp, base)
    rc, out = run(tree, base)
    text = (tree / 'ci' / 'oracle-inputs.lock').read_text()
    debs = [l.split() for l in text.splitlines() if l.startswith('deb ')]
    got = {}
    for _, pool, size, sha in debs:
        name, ver = pathlib.PurePosixPath(pool).name.rsplit('_', 2)[:2]
        got[name] = ver
    say(rc == 0 and got == WANT_CLOSURE, 'LK3 the closure: %s%s' % (
        ', '.join('%s=%s' % kv for kv in sorted(got.items())), '' if rc == 0 else ' (exit %d: %s)' % (rc, out.strip()[-300:])))
    every = {pool: (text_, data) for entries in POCKETS.values() for text_, pool, data in entries}
    rightdigests = all(every.get(pool) and int(size) == len(every[pool][1]) and sha == hashlib.sha512(every[pool][1]).hexdigest()
                       for _, pool, size, sha in debs)
    packages = (tree / 'ci' / 'oracle-inputs.packages').read_text() if (tree / 'ci' / 'oracle-inputs.packages').exists() else ''
    stanzas = sorted(p.strip() + '\n' for p in packages.split('\n\n') if p.strip())
    want_stanzas = sorted(every[pool][0] for _, pool, _, _ in debs)
    anchors = [l.split() for l in text.splitlines() if l.startswith('anchor ')]
    kept = all(l in text for l in ('want tool picky newpkg', 'base base.tar.gz', 'source kept http://127.0.0.1:9/kept',
                                   'snapshot https://snapshot.ubuntu.com/ubuntu/20261210T000000Z/'))
    sorted_ok = [d[1] for d in debs] == sorted(d[1] for d in debs)
    first = text
    rc2, _ = run(tree, base)
    say(rc == 0 and rightdigests and stanzas == want_stanzas and kept and sorted_ok
        and sorted(a[1] for a in anchors) == ['noble', 'noble-security', 'noble-updates']
        and all(len(a) >= 4 and len(a[2]) == 64 for a in anchors)
        and rc2 == 0 and (tree / 'ci' / 'oracle-inputs.lock').read_text() == first,
        'LK5 the lock and packages file: digests from the index, stanzas as given, lines kept, anchors, sorted, the same twice')

    # LK2: a tampered InRelease, then one signed by another key
    inrel = archive / 'dists' / 'noble-updates' / 'InRelease'
    good_bytes = inrel.read_bytes()
    inrel.write_bytes(good_bytes.replace(b'Suite: noble-updates', b'Suite: noble-updatez'))
    tree = tree_for(tmp, base)
    rc_t, out_t = run(tree, base)
    other = gpg(homes['other'], '--clearsign', '--output', '-', data=good_bytes.split(b'\n\n', 1)[1].split(b'-----BEGIN PGP SIGNATURE')[0])
    subprocess.run(['gpgconf', '--homedir', str(homes['other']), '--kill', 'all'], capture_output=True)
    inrel.write_bytes(other.stdout)
    rc_o, out_o = run(tree, base)
    inrel.write_bytes(good_bytes)
    xz = archive / 'dists' / 'noble-security' / 'main' / 'binary-amd64' / 'Packages.xz'
    good_xz = xz.read_bytes()
    xz.write_bytes(lzma.compress(lzma.decompress(good_xz) + b'\n'))
    rc_x, out_x = run(tree, base)
    xz.write_bytes(good_xz)
    say(rc_t == 1 and 'REFUSED noble-updates InRelease: gpgv' in out_t and rc_o == 1 and 'REFUSED noble-updates InRelease: gpgv' in out_o
        and rc_x == 1 and 'REFUSED noble-security main Packages.xz: not the sha256 and size its InRelease names' in out_x
        and 'deb ' not in (tree / 'ci' / 'oracle-inputs.lock').read_text(),
        'LK2 a tampered InRelease, another key\'s, and an index its InRelease does not name are refused (exit %d %d %d)'
        % (rc_t, rc_o, rc_x))

    # LK4
    tree = tree_for(tmp, base, want='tool nowhere-pkg')
    rc, out = run(tree, base)
    say(rc == 1 and 'REFUSED nowhere-pkg: no signed index lists it' in out and 'deb ' not in (tree / 'ci' / 'oracle-inputs.lock').read_text(),
        'LK4 a package no index lists is refused by name and no lock is written (exit %d)' % rc)

    # LK6: the lock made, the snapshot taken, then libc6 2.1 leaves the live archive
    tree = tree_for(tmp, base)
    rc, out = run(tree, base)
    snap = tmp / 'snap-root'
    shutil.copytree(archive, snap)
    shutil.copytree(snap, archive / 'snap')
    lockp = tree / 'ci' / 'oracle-inputs.lock'
    made = re.sub(r'(?m)^snapshot .*$', 'snapshot %ssnap/' % srv.url, lockp.read_text())
    lockp.write_text(made)
    write_pocket(archive, homes['ubuntu'], 'noble-updates',
                 [e for e in POCKETS['noble-updates'] if not e[1].endswith('/libc6_2.1_amd64.deb')])

    def check():
        r = subprocess.run([sys.executable, '-I', str(tree / 'ci' / 'oracle-lock'), '--check', '--base', str(base)],
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr
    rc_c, out_c = check()
    ok_check = (rc == 0 and rc_c == 0 and 'ANCHOR libc6_2.1_amd64.deb snapshot noble-updates' in out_c
                and 'ANCHOR tool_1.1_amd64.deb live noble-updates' in out_c and 'LOCK-CHECK debs=6 live=5 snapshot=1' in out_c)
    tool_line = next(l for l in made.splitlines() if l.startswith('deb ') and '/tool_1.1_' in l)
    lockp.write_text(made.replace(tool_line, tool_line[:-8] + '00000000'))
    rc_d, out_d = check()
    lockp.write_text(made)
    pk = tree / 'ci' / 'oracle-inputs.packages'
    pk_bytes = pk.read_bytes()
    pk.write_bytes(pk_bytes + b'\n')
    rc_p, out_p = check()
    pk.write_bytes(pk_bytes)
    say(ok_check and rc_d == 1 and 'REFUSED pool/main/t/tool/tool_1.1_amd64.deb: no verified index lists it at this size and sha512' in out_d
        and rc_p == 1 and 'REFUSED ci/oracle-inputs.packages: not the file the lock\'s packages line names' in out_p,
        'LK6 --check: live first, the snapshot for a superseded version, a wrong digest and a wrong packages file refused '
        '(exit %d %d %d)%s' % (rc_c, rc_d, rc_p, '' if ok_check else ': ' + out_c.strip()[-300:]))
except Exception as e:  # a fixture that cannot be made is a red row, never a pass
    say(False, 'the stand-in archive could not be made or read: %s: %s' % (type(e).__name__, str(e)[:200]))
finally:
    if srv:
        srv.httpd.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print('ORACLE-LOCK-ROWS rows=%d failed=%d' % (rows, fails))
sys.exit(1 if fails else 0)
