#!/usr/bin/env python3
# Carried from wolffe-lang/molt 81fa259f ci/fetch-retry-test.py; own code.
"""tools/fetch-toolchain's downloads, retried through a transient error of any kind.

    ci/fetch-retry-test.py

GitHub has answered a release download with HTTP 618, which curl's --retry does
not count as transient, so one bad answer ended a toolchain stage. Each row runs
exactly the command tools/lib-fetch.sh builds against a loopback HTTP server that
answers by a plan, so no network is used:

- fetch-retry-618: 618 once, then the bytes. Exit 0, the bytes on disk, two requests.
- fetch-retry-gives-up: 618 always. Exit 2 after at most four requests (one try and
  three retries): a lasting error is still an error.
- fetch-failure-named: that failure prints `FETCH-FAILURE <url> curl-exit=<n>`.
- fetch-argv-pinned-flags: -f, --retry 3, --retry-all-errors, --connect-timeout 30
  and --max-time 600 stay in the command.
- fetch-toolchain-uses-the-ladder: tools/fetch-toolchain downloads only through
  fetch_url (no bare curl), so the rows above cover what it runs.

And the oracle image's inputs (ci/oracle-inputs), one fetch of a planned lock through
the same kind of server, standing in for a kept copy, the archive's pool, Launchpad's
librarian and the snapshot:

- inputs-pool-first: a package the pool and the librarian both hold comes from the pool,
  and the librarian is not asked for it.
- inputs-404-is-no-failure: a source that answers 404 ("I do not hold it") has not
  failed: after two of them it is still asked in its place, and nothing says it was
  moved last.
- inputs-asked-last-still-asked: a source that fails two files in a row (502) is asked
  last from then on, yet still gives a file no other source holds, and is back in its
  place once it has given one.
- inputs-wrong-bytes-refused: bytes that are not the lock's are refused by name and the
  next source is asked.
- inputs-sources-named: sources.txt names the URL that gave each file.
- inputs-kept-copy-holds-no-package: the kept copy (a `source` line) is asked for the
  base tarball and GNU's files, first, and never for a package: the packages have three
  sources of their own and their digests come from signed indexes.
- inputs-warm-asks-nothing: a second run finds every file and asks no source.
- inputs-failure-named: a file no source gives ends the run with exit 75 and
  `FETCH-FAILURE oracle-inputs: FILE: SOURCES ASKED` (for a package: archive, librarian,
  snapshot).

Prints PASS or FAIL per row, then FETCH-RETRY-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import hashlib
import http.server
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BODY = b'ladder-archive-bytes\n' * 64


class Plan:
    def __init__(self, statuses):
        self.statuses, self.requests = statuses, 0
        self.lock = threading.Lock()

    def next(self):
        with self.lock:
            i = self.requests
            self.requests += 1
        return self.statuses[min(i, len(self.statuses) - 1)]


def serve(plan):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            code = plan.next()
            if code == 200:
                self.send_response(200)
                self.send_header('Content-Length', str(len(BODY)))
                self.end_headers()
                self.wfile.write(BODY)
            else:
                self.send_response(code, 'Transient')
                self.send_header('Content-Length', '0')
                self.end_headers()

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def sh(script, *args):
    lib = ROOT / 'tools' / 'lib-fetch.sh'
    if not lib.exists():
        return 127, '', 'tools/lib-fetch.sh does not exist'
    env = {'PATH': os.environ['PATH'], 'FETCH_RETRY_DELAY': '1'}
    d = subprocess.run(['sh', '-c', '. "$1"; shift; ' + script, 'sh', str(lib)] + list(args), capture_output=True, text=True,
                       env=env, timeout=120)
    return d.returncode, d.stdout, d.stderr


def run_plan(statuses, work):
    plan = Plan(statuses)
    s = serve(plan)
    try:
        url = 'http://127.0.0.1:%d/lupin-0.0.0-target.tar.gz' % s.server_address[1]
        out = Path(work) / 'archive.tar.gz'
        code, o, err = sh('fetch_url "$1" "$2"', url, str(out))
        return code, plan.requests, (out.read_bytes() if out.exists() else None), err.strip(), url
    finally:
        s.shutdown(); s.server_close()


def row_618(work):
    code, requests, got, err, url = run_plan([618, 200], work)
    if code != 0:
        return 'exit %d after %d request(s): %s' % (code, requests, err)
    if got != BODY:
        return 'exit 0 but the bytes differ'
    return '' if requests == 2 else 'exit 0 after %d requests, wanted 2' % requests


def row_gives_up(work):
    code, requests, got, err, url = run_plan([618], work)
    if code != 2:
        return 'exit %d, wanted 2' % code
    return '' if requests <= 4 else '%d requests, past one and three retries' % requests


def row_named(work):
    code, requests, got, err, url = run_plan([618], work)
    return '' if re.search(r'^FETCH-FAILURE %s curl-exit=\d+' % re.escape(url), err, re.M) else 'no named line: %r' % err


def row_argv(work):
    code, out, err = sh('fetch_url_argv "$1" "$2"', 'URL', 'OUT')
    if code:
        return err.strip()
    words = out.split()
    if not any(w.startswith('-') and not w.startswith('--') and 'f' in w for w in words):
        return 'missing: -f'
    pairs = ['--retry 3', '--retry-all-errors', '--connect-timeout 30', '--max-time 600']
    text = ' ' + ' '.join(words) + ' '
    missing = [p for p in pairs if (' %s ' % p) not in text and (' %s' % p) not in text]
    return ('missing: ' + ', '.join(missing)) if missing else ''


def row_uses(work):
    text = (ROOT / 'tools' / 'fetch-toolchain').read_text()
    body = '\n'.join(l for l in text.splitlines() if not l.lstrip().startswith('#'))
    why = []
    if 'lib-fetch.sh' not in body:
        why.append('does not source lib-fetch.sh')
    if 'fetch_url ' not in body:
        why.append('does not call fetch_url')
    if re.search(r'^\s*curl\b', body, re.M):
        why.append('still runs curl itself')
    return '; '.join(why)


class Planned:
    """A loopback server answering each path by a plan: a list of (status, body), consumed in order, the last
    repeated; a path with no plan answers 404. Every request is kept, in order."""

    def __init__(self):
        self.plan, self.hits = {}, []
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                srv.hits.append(self.path)
                steps = srv.plan.get(self.path, [(404, b'')])
                status, body = steps[0] if len(steps) == 1 else steps.pop(0)
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_address[1]


LADDER = {}


def blob(name):
    return hashlib.sha256(name.encode()).digest() * 40


def ladder():
    """One planned fetch, run once; the inputs-* rows read what it did."""
    if LADDER:
        return LADDER
    srv = Planned()
    tree = Path(tempfile.mkdtemp(prefix='fetch-retry-inputs-'))
    try:
        (tree / 'ci').mkdir()
        shutil.copy2(ROOT / 'ci' / 'oracle-inputs', tree / 'ci' / 'oracle-inputs')
        names = ['base.tar.gz', 'f.tar.xz', 'f.tar.xz.sig', 'keyring.gpg'] + ['d%d.deb' % i for i in range(1, 9)]
        files = {n: blob(n) for n in names}
        debs = ['d%d' % i for i in range(1, 9)]
        lines = ['base base.tar.gz %d %s %s/up/base.tar.gz' % (len(files['base.tar.gz']),
                                                             hashlib.sha256(files['base.tar.gz']).hexdigest(), srv.url),
                 'source kept %s/kept' % srv.url, 'snapshot %s/snap/' % srv.url]
        lines += ['deb pool/main/x/%s/%s.deb %d %s' % (d, d, len(files[d + '.deb']), hashlib.sha512(files[d + '.deb']).hexdigest())
                  for d in debs]
        (tree / 'ci' / 'oracle-inputs.lock').write_text('\n'.join(lines) + '\n')
        (tree / 'prowl-oracle.toml').write_text(
            '[oracle]\ntarball = "f.tar.xz"\nsize = %d\nsha256 = "%s"\nurls = ["%s/gnu/f.tar.xz"]\nsig = "f.tar.xz.sig"\n'
            'sig_sha256 = "%s"\nsig_urls = ["%s/gnu/f.tar.xz.sig"]\nkeyring = "keyring.gpg"\n'
            'keyring_urls = ["%s/gnu/keyring.gpg"]\nsigning_fingerprint = "ABCD"\n'
            % (len(files['f.tar.xz']), hashlib.sha256(files['f.tar.xz']).hexdigest(), srv.url,
               hashlib.sha256(files['f.tar.xz.sig']).hexdigest(), srv.url, srv.url))
        ok = lambda n: [(200, files[n])]
        pool = lambda d: '/pool/pool/main/x/%s/%s.deb' % (d, d)
        snap = lambda d: '/snap/pool/main/x/%s/%s.deb' % (d, d)
        lib = lambda d: '/lib/%s.deb' % d
        srv.plan.update({
            '/up/base.tar.gz': ok('base.tar.gz'), '/kept/base.tar.gz': [(200, b'not the base')],
            '/kept/f.tar.xz': ok('f.tar.xz'), '/kept/f.tar.xz.sig': ok('f.tar.xz.sig'), '/kept/keyring.gpg': ok('keyring.gpg'),
            pool('d1'): ok('d1.deb'), lib('d1'): ok('d1.deb'),
            lib('d2'): ok('d2.deb'),
            snap('d3'): ok('d3.deb'),
            lib('d4'): ok('d4.deb'), snap('d4'): ok('d4.deb'),
            lib('d5'): [(502, b'')], snap('d5'): ok('d5.deb'),
            lib('d6'): [(502, b'')], snap('d6'): ok('d6.deb'),
            lib('d7'): ok('d7.deb'),
            pool('d8'): [(200, b'not d8')], lib('d8'): ok('d8.deb')})
        env = dict(os.environ, PROWL_INPUTS_LIBRARIAN=srv.url + '/lib/', PROWL_INPUTS_ARCHIVE=srv.url + '/pool/',
                   PROWL_INPUTS_PAUSE='0')
        out = tree / 'inputs'
        cmd = [sys.executable, '-I', str(tree / 'ci' / 'oracle-inputs'), 'fetch', str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        LADDER.update(rc=r.returncode, log=r.stdout + r.stderr, hits=list(srv.hits), pool=pool, snap=snap, lib=lib)
        LADDER['served'] = {}
        if (out / 'sources.txt').exists():
            for line in (out / 'sources.txt').read_text().splitlines():
                w = line.split()
                LADDER['served'][w[0]] = w[3].replace(srv.url, '')
        before = len(srv.hits)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        LADDER.update(warm_rc=r.returncode, warm_asked=len(srv.hits) - before, warm_log=r.stdout)
        lines.append('deb pool/main/x/d9/d9.deb 10 %s' % ('0' * 128))
        (tree / 'ci' / 'oracle-inputs.lock').write_text('\n'.join(lines) + '\n')
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        LADDER.update(fail_rc=r.returncode, fail_log=r.stdout + r.stderr)
    finally:
        srv.httpd.shutdown()
        shutil.rmtree(tree, ignore_errors=True)
    return LADDER


def ladder_ok():
    L = ladder()
    return '' if L['rc'] == 0 else 'the fetch exited %d: %s' % (L['rc'], L['log'].strip()[-300:])


def row_pool_first(work):
    L = ladder()
    why = ladder_ok()
    if not why and L['served'].get('debs/d1.deb') != L['pool']('d1'):
        why = 'd1 came from %s' % L['served'].get('debs/d1.deb')
    if not why and L['lib']('d1') in L['hits']:
        why = 'the librarian was asked for d1, which the pool holds'
    return why


def row_404(work):
    L = ladder()
    why = ladder_ok()
    if not why and L['served'].get('debs/d4.deb') != L['lib']('d4'):
        why = 'd4 came from %s, after the librarian answered 404 twice' % L['served'].get('debs/d4.deb')
    if not why and L['snap']('d4') in L['hits']:
        why = 'the snapshot was asked for d4 before the librarian'
    if not why and re.search(r'(kept|archive) asked last', L['log']):
        why = 'a source that only answered 404 was moved last'
    return why


def row_asked_last(work):
    L = ladder()
    why = ladder_ok()
    h = L['hits']
    if not why and 'librarian asked last from now on, after 2 failures in a row' not in L['log']:
        why = 'no line says the librarian was moved last after two 502s'
    if not why and L['served'].get('debs/d7.deb') != L['lib']('d7'):
        why = 'd7, held only by the librarian, came from %s' % L['served'].get('debs/d7.deb')
    if not why and not (L['snap']('d7') in h and h.index(L['snap']('d7')) < h.index(L['lib']('d7'))):
        why = 'the librarian was not asked last for d7'
    if not why and not (L['lib']('d8') in h and L['served'].get('debs/d8.deb') == L['lib']('d8')):
        why = 'the librarian was not back in its place for d8 after giving d7'
    return why


def row_wrong_bytes(work):
    L = ladder()
    why = ladder_ok()
    if not why and 'MISMATCH d8.deb from archive' not in L['log']:
        why = 'no MISMATCH line for the pool\'s wrong d8'
    if not why and 'MISMATCH base.tar.gz from kept' not in L['log']:
        why = 'no MISMATCH line for the kept copy\'s wrong base'
    return why


def row_sources_named(work):
    L = ladder()
    why = ladder_ok()
    want = {'debs/d1.deb': L['pool']('d1'), 'debs/d2.deb': L['lib']('d2'), 'debs/d3.deb': L['snap']('d3'),
            'debs/d5.deb': L['snap']('d5'), 'debs/d6.deb': L['snap']('d6'), 'base.tar.gz': '/up/base.tar.gz',
            'gnu/f.tar.xz': '/kept/f.tar.xz'}
    wrong = ['%s from %s' % (k, L['served'].get(k)) for k, v in want.items() if L['served'].get(k) != v]
    return why or ('sources.txt: ' + ', '.join(wrong) if wrong else '')


def row_kept_copy(work):
    L = ladder()
    why = ladder_ok()
    h = L['hits']
    asked = [x for x in h if x.startswith('/kept/') and x.endswith('.deb')]
    if not why and asked:
        why = 'the kept copy was asked for %d package(s), e.g. %s' % (len(asked), asked[0])
    if not why and not ('/kept/base.tar.gz' in h and h.index('/kept/base.tar.gz') < h.index('/up/base.tar.gz')):
        why = 'the kept copy was not asked for the base before its upstream URL'
    if not why and '/kept/f.tar.xz' not in h:
        why = 'the kept copy was not asked for GNU\'s tarball'
    return why


def row_warm(work):
    L = ladder()
    if L['warm_rc'] != 0 or L['warm_asked']:
        return 'the second run exited %d after %d request(s)' % (L['warm_rc'], L['warm_asked'])
    return ''


def row_failure_named(work):
    L = ladder()
    if L['fail_rc'] != 75 or 'FETCH-FAILURE oracle-inputs: d9.deb: archive, librarian, snapshot\n' not in L['fail_log']:
        return 'exit %d: %s' % (L['fail_rc'], L['fail_log'].strip()[-200:])
    return ''


def main():
    rows = [('fetch-retry-618', row_618), ('fetch-retry-gives-up', row_gives_up), ('fetch-failure-named', row_named),
            ('fetch-argv-pinned-flags', row_argv), ('fetch-toolchain-uses-the-ladder', row_uses),
            ('inputs-pool-first', row_pool_first), ('inputs-404-is-no-failure', row_404),
            ('inputs-asked-last-still-asked', row_asked_last), ('inputs-wrong-bytes-refused', row_wrong_bytes),
            ('inputs-sources-named', row_sources_named), ('inputs-kept-copy-holds-no-package', row_kept_copy),
            ('inputs-warm-asks-nothing', row_warm),
            ('inputs-failure-named', row_failure_named)]
    failed = 0
    for name, row in rows:
        with tempfile.TemporaryDirectory() as work:
            try:
                got = row(work)
            except Exception as e:
                got = '%s: %s' % (type(e).__name__, e)
        if got:
            failed += 1
            print('FAIL %s %s' % (name, got), flush=True)
        else:
            print('PASS %s' % name, flush=True)
    print('FETCH-RETRY-ROWS rows=%d failed=%d' % (len(rows), failed), flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
