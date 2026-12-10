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

Prints PASS or FAIL per row, then FETCH-RETRY-ROWS rows=N failed=M; exit 1 when any row fails.
"""
import http.server
import os
import re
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


def main():
    rows = [('fetch-retry-618', row_618), ('fetch-retry-gives-up', row_gives_up), ('fetch-failure-named', row_named),
            ('fetch-argv-pinned-flags', row_argv), ('fetch-toolchain-uses-the-ladder', row_uses)]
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
