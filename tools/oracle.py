#!/usr/bin/env python3
"""Byte oracle: prowl's find and xargs against the pinned GNU findutils, case by case; no stored answers.

Shape of wolffe-lang/molt 81fa259f tools/oracle.py; own code.

    tools/oracle [--bin target/native] [--only GLOB] [--field]
    tools/oracle --self-test

A case (tests/cases/*.jsonl, one JSON object a line) names `name`, `prog` ("find" or "xargs") and `argv` (after
argv[0]; an item may be {"hex": ...} for bytes that are not UTF-8), and may give `stdin` ({"text": ...} or
{"hex": ...}), `env`, `cwd` (inside the case directory), `merged` (also compare the single-pipe interleaving of
stdout and stderr), `nofile` (the soft RLIMIT_NOFILE both programs start with), `timeout` (seconds, default
20), `hosts` (["linux"] for a Linux-only case), `fs` ("tmpfs": the tree is built under
$PROWL_TMPFS, a tmpfs mount the caller provides; without it the case is skipped by name and counted) and `tree`: either a generator call {"gen": TREE,
"seed": N, "set": [...], "at": DIR} (tools/mktree) or {"entries": [...]}, each {"d": PATH} | {"f": PATH,
"size": N, "mode": "644"} | {"l": PATH, "to": TARGET} | {"p": PATH} | {"h": PATH, "of": PATH}; a {"d": PATH, "mode":
"000"} takes its mode after every entry is made, so it may hold entries its mode forbids; a PATH or TARGET
may be {"hex": ...} for bytes that are not UTF-8.

One tree, both programs: the case's tree is built once, and GNU's program and prowl's run on that same instance,
one after the other, so the host's directory order is the same for both. The tree is read before and after each
run (every entry's name, kind, mode, size and link target, in the host's listing order); a run that changes it is
a harness failure, never a verdict. Both run as argv[0] `find` or `xargs`, with LC_ALL=C, TZ=UTC, a scratch HOME,
SHELL=/bin/sh, TERM=dumb and a fixed PATH. Compared: stdout bytes, stderr bytes, the status, and for `merged`
cases the interleaving in one pipe.

tests/divergences.json holds published differences: {name: {rule, case_sha256, gnu, prowl}};
tests/upstream-blocked.json holds the rows a missing wolf feature blocks: {name: {issue, case_sha256, gnu,
prowl}}, GNU's outcome kept as the witness. A case agrees, is reviewed or blocked (its outcomes equal the entry's
exactly), or differs; an entry whose case or outcome moved is stale. Exit 1 on any difference or stale entry,
2 on a refusal. Case names that differ only in letter case are refused (macOS folds case). The gate runs in the
oracle container and refuses to compare while prowl-oracle.toml's find_sha256 or xargs_sha256 is empty, or a
binary is not the pinned one, or the C library is not the pinned one: its identity is the first line the library
itself prints when run (ldd belongs to libc-bin, which the image's closure does not upgrade with libc6, so its
version line can name an older C library than the one the programs load). --field compares with a local GNU findutils ($PROWL_FIELD_FIND and
$PROWL_FIELD_XARGS, else gfind and gxargs) and never gates. --self-test runs the harness's own rows against
stand-in programs and reads no case.
"""
import argparse, fnmatch, hashlib, json, os, pathlib, shutil, stat, subprocess, sys, tempfile, time, tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROGS = ('find', 'xargs')
LIBC = '/usr/lib/x86_64-linux-gnu/libc.so.6'


def _mktree():
    import importlib.machinery, importlib.util
    loader = importlib.machinery.SourceFileLoader('mktree', str(ROOT / 'tools' / 'mktree'))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader('mktree', loader))
    loader.exec_module(module)
    return module


MKTREE = _mktree()


class Refused(Exception):
    pass


def refuse(text):
    raise Refused(text)


def arg_bytes(item):
    if isinstance(item, dict):
        return bytes.fromhex(item['hex'])
    return str(item).encode()


def load_cases(directory):
    cases = []
    for path in sorted(pathlib.Path(directory).glob('*.jsonl')):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if line.strip():
                try:
                    cases.append(json.loads(line))
                except json.JSONDecodeError as e:
                    refuse('%s:%d is not JSON (%s)' % (path.name, n, e.msg))
    seen = {}
    for c in cases:
        if not isinstance(c.get('name'), str) or c.get('prog') not in PROGS or not isinstance(c.get('argv'), list):
            refuse('a case needs a name, a prog (find or xargs) and an argv: %s' % json.dumps(c)[:120])
        key = c['name'].casefold()
        if key in seen:
            refuse('cases %r and %r differ only in letter case, or not at all' % (seen[key], c['name']))
        seen[key] = c['name']
        if c.get('mutates'):
            refuse('%s: mutating cases are not supported by this harness yet' % c['name'])
    return cases


def make_tree(work, spec):
    if not spec:
        return
    if 'gen' in spec:
        at = work / spec.get('at', 't')
        sets = sum((['--set', s] for s in spec.get('set', [])), [])
        r = subprocess.run([sys.executable, '-I', str(ROOT / 'tools' / 'mktree'), spec['gen'], str(at),
                            '--seed', str(spec.get('seed', 1))] + sets, capture_output=True, text=True)
        if r.returncode:
            refuse('mktree: ' + (r.stdout + r.stderr).strip())
        return
    dir_modes = []
    for e in spec.get('entries', []):
        # a path or link target may be {"hex": ...}: bytes that are not UTF-8, as the host takes them
        e = {k: (os.fsdecode(bytes.fromhex(v['hex'])) if isinstance(v, dict) and 'hex' in v else v)
             for k, v in e.items()}
        if 'd' in e:
            (work / e['d']).mkdir(parents=True)
            dir_modes.append((work / e['d'], int(e.get('mode', '755'), 8)))
        elif 'f' in e:
            p = work / e['f']
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'x' * int(e.get('size', 0)))
            os.chmod(p, int(e.get('mode', '644'), 8))
        elif 'l' in e:
            (work / e['l']).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(e['to'], work / e['l'])
            # Linux gives every link mode 0777, macOS the umask's: the same tree on both
            if stat.S_IMODE(os.lstat(work / e['l']).st_mode) != 0o777:
                os.chmod(work / e['l'], 0o777, follow_symlinks=False)
        elif 'p' in e:
            os.mkfifo(work / e['p'])
        elif 'h' in e:
            os.link(work / e['of'], work / e['h'], follow_symlinks=False)
        else:
            refuse('a tree entry of no known kind: %s' % json.dumps(e))
    # a directory takes its mode after every entry is made, the last made first, so one whose mode forbids
    # entries (000, or no write) can still hold them
    for path, mode in reversed(dir_modes):
        os.chmod(path, mode)


def read_tree(work):
    """Every entry under work in the host's listing order, each directory's entries right after it, as [depth,
    name, kind, mode, size, target] (the path is the names above it). One directory open at a time, climbing
    back by `..` as mktree's remove does, so neither depth, PATH_MAX, the descriptor limit nor Python's recursion
    limit bounds it; an entry that cannot be listed or stat'd is a row naming why, not a failure."""
    out = []
    try:
        fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as e:
        return [[0, '', 'unlistable', e.strerror]]
    try:
        names = os.listdir(fd)
    except OSError as e:
        os.close(fd)
        return [[0, '', 'unlistable', e.strerror]]
    above = []  # per directory held above this one: (its names, the next index, its device and inode)
    i = 0
    while True:
        if i < len(names):
            nm = names[i]
            i += 1
            depth = len(above)
            try:
                st = os.lstat(nm, dir_fd=fd)
            except OSError as e:
                out.append([depth, nm, 'unstatable', e.strerror])
                continue
            kind = ('d' if stat.S_ISDIR(st.st_mode) else 'l' if stat.S_ISLNK(st.st_mode) else
                    'f' if stat.S_ISREG(st.st_mode) else 'p' if stat.S_ISFIFO(st.st_mode) else 'o')
            out.append([depth, nm, kind, oct(stat.S_IMODE(st.st_mode)), st.st_size if kind == 'f' else 0,
                        os.readlink(nm, dir_fd=fd) if kind == 'l' else ''])
            if kind != 'd':
                continue
            try:
                sub = os.open(nm, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as e:
                out.append([depth + 1, '', 'unlistable', e.strerror])
                continue
            try:
                inner = os.listdir(sub)
            except OSError as e:
                os.close(sub)
                out.append([depth + 1, '', 'unlistable', e.strerror])
                continue
            me = os.fstat(fd)
            above.append((names, i, (me.st_dev, me.st_ino)))
            os.close(fd)
            fd, names, i = sub, inner, 0
            continue
        if not above:
            break
        names, i, ident = above.pop()
        try:
            up = os.open('..', os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
        except OSError:
            # a directory without search permission has no `..` to climb; every directory above it was searched
            # (its entries were stat'd), so open the parent again from the top by the names entered
            up = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
            for names_k, i_k, _ in above:
                nxt = os.open(names_k[i_k - 1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=up)
                os.close(up)
                up = nxt
        os.close(fd)
        fd = up
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != ident:
            out.append([len(above), '', 'moved', 'its parent is not the directory it was listed in'])
            break
    os.close(fd)
    return out


def run_one(binary, prog, case, work, home, merged=False):
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'LC_ALL': 'C', 'TZ': 'UTC', 'SHELL': '/bin/sh', 'TERM': 'dumb'}
    env.update(case.get('env', {}))
    stdin = case.get('stdin') or {}
    data = bytes.fromhex(stdin['hex']) if 'hex' in stdin else stdin.get('text', '').encode()
    argv = [prog.encode()] + [arg_bytes(a) for a in case['argv']]
    cwd = work / case.get('cwd', '')
    limit = None
    if 'nofile' in case:
        import resource
        n = int(case['nofile'])

        def limit():
            resource.setrlimit(resource.RLIMIT_NOFILE, (n, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    try:
        r = subprocess.run(argv, executable=str(binary), cwd=cwd, env=env, input=data,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merged else subprocess.PIPE,
                           timeout=case.get('timeout', 20), preexec_fn=limit)
        if merged:
            return [r.stdout.hex(), r.returncode]
        return [r.stdout.hex(), r.stderr.decode('latin-1'), r.returncode]
    except subprocess.TimeoutExpired:
        return ['', 'HARNESS TIMEOUT', 124]


def runnable(cases, host, env):
    """-> (the cases this host runs, [(name, why)] for those it skips by name). A case for another host is not
    this host's at all; a tmpfs case without $PROWL_TMPFS is skipped and counted."""
    run, skipped = [], []
    for c in cases:
        if host not in c.get('hosts', [host]):
            continue
        if c.get('fs') == 'tmpfs' and not env.get('PROWL_TMPFS'):
            skipped.append((c['name'], 'needs PROWL_TMPFS, a tmpfs mount'))
            continue
        run.append(c)
    return run, skipped


def compare(case, gnu_bin, ours_bin, scratch):
    """-> ({'gnu': outcome, 'prowl': outcome}, harness failure text or None). One tree, both programs."""
    home = scratch / 'home'
    home.mkdir(parents=True)
    on_tmpfs = case.get('fs') == 'tmpfs'
    if on_tmpfs:
        if not os.environ.get('PROWL_TMPFS'):
            refuse('%s needs PROWL_TMPFS, a tmpfs mount' % case['name'])
        base = pathlib.Path(os.environ['PROWL_TMPFS']) / 'prowl-oracle'
        work = base / case['name']
        MKTREE.remove(work)
    else:
        work = scratch / 'tree'
    work.mkdir(parents=True)
    try:
        make_tree(work, case.get('tree'))
        before = read_tree(work)
        got = {}
        for who, binary in (('gnu', gnu_bin), ('prowl', ours_bin)):
            outcome = run_one(binary, case['prog'], case, work, home)
            if case.get('merged'):
                outcome.append(run_one(binary, case['prog'], case, work, home, merged=True))
            got[who] = outcome
            if read_tree(work) != before:
                return got, '%s changed the tree' % who
        return got, None
    finally:
        if on_tmpfs:
            MKTREE.remove(work)
            try:
                base.rmdir()
            except OSError:
                pass


def case_sha(case):
    """The digest that pins a case: its JSON with sorted keys."""
    return hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()


def records(data):
    """-> (count, sha256) of a stream as a set of records: NUL-terminated where it holds a NUL, lines otherwise,
    sorted bytewise, each with its terminator. Directory order is the file system's, so a replay on another host
    compares these; the exact digest stays beside them."""
    term = b'\0' if b'\0' in data else b'\n'
    parts = data.split(term)
    if parts and parts[-1] == b'':
        parts.pop()
    parts.sort()
    return len(parts), hashlib.sha256(b''.join(x + term for x in parts)).hexdigest()


# Cases whose GNU result depends on the host the oracle image ran on: replayed only under the live oracle.
CARD_ONLY = (
    (lambda c: c.get('fs') == 'tmpfs' or c['name'].startswith('order-'),
     'directory order on a named file system (ext4, or tmpfs, blocks past 10,000)'),
    (lambda c: c['name'].startswith('xdev-') and c['name'] != 'xdev-tree', "the oracle container's mounts under /dev"),
    (lambda c: 'depth=10000' in json.dumps(c.get('tree') or {}), 'the 10,000-deep chain'),
    (lambda c: c['name'].startswith(('user-', 'group-')) or '-user' in c['argv'] or '-group' in c['argv'],
     "account names and owners: the image's /etc/passwd and the container's user"),
    (lambda c: any(a == '+' and i > 0 and c['argv'][i - 1] == '{}' for i, a in enumerate(c['argv'])),
     'a batch line holds its paths in directory order (-exec ... {} +)'),
)
# Families whose GNU result on Linux holds nothing of the operating system's, so it is the bar on macOS too.
NOT_ON_MACOS = ('help-', 'version-', 'deep-', 'nofile-', 'blocked-', 'bytes-')


def classify(case):
    """-> (replay, why, macos): "hosted" or "card-only" with the reason, and whether the record is macOS's bar."""
    for test, why in CARD_ONLY:
        if test(case):
            return 'card-only', why, False
    macos = case.get('hosts') != ['linux'] and not case['name'].startswith(NOT_ON_MACOS)
    return 'hosted', '', macos


def gnu_entry(outcome, merged):
    """GNU's outcome as the table keeps it: the status, each stream's exact digest and its records' digest, and
    standard error's text when short."""
    out = bytes.fromhex(outcome[0])
    err = outcome[1].encode('latin-1')
    n, rs = records(out)
    entry = {'status': outcome[2],
             'stdout': {'sha256': hashlib.sha256(out).hexdigest(), 'bytes': len(out), 'records': n,
                        'records_sha256': rs},
             'stderr': {'sha256': hashlib.sha256(err).hexdigest(), 'records_sha256': records(err)[1],
                        'text': outcome[1] if len(err) <= 4096 else None}}
    if merged and len(outcome) > 3:
        m = bytes.fromhex(outcome[3][0])
        entry['merged'] = {'status': outcome[3][1], 'records_sha256': records(m)[1]}
    return entry


def record_head(refs):
    """The table's first line: what made it."""
    commit = os.environ.get('PROWL_RECORD_COMMIT', '')
    if not commit:
        try:
            commit = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True,
                                    timeout=20).stdout.strip()
        except OSError:
            commit = ''
    head = {'record': 1, 'recorded': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'prowl': commit,
            'image': os.environ.get('PROWL_IMAGE', ''), 'libc': ''}
    for prog in PROGS:
        head[prog + '_sha256'] = hashlib.sha256(pathlib.Path(refs[prog]).read_bytes()).hexdigest() if prog in refs else ''
    if os.path.exists(LIBC):
        head['libc'] = libc_line()
    return head


def verdict(case, got, reviews, blocked):
    sha = case_sha(case)
    entry = reviews.get(case['name']) or blocked.get(case['name'])
    kind = 'reviewed' if case['name'] in reviews else 'blocked'
    if got['gnu'] == got['prowl']:
        return 'stale-' + kind if entry else 'agree'
    if entry and entry.get('case_sha256') == sha and entry.get('gnu') == got['gnu'] and entry.get('prowl') == got['prowl']:
        return kind
    return 'stale-' + kind if entry else 'differ'


def libc_line(path=LIBC):
    """The first line the C library prints when run, e.g. `GNU C Library (Ubuntu GLIBC V) stable release version 2.39.`"""
    return subprocess.check_output([path], timeout=20).splitlines()[0].decode()


def pinned(bin_dir):
    pin = tomllib.loads((ROOT / 'prowl-oracle.toml').read_text())['oracle']
    if os.environ.get('PROWL_IN_CONTAINER') != '1':
        refuse('the gate runs in the oracle container (tools/in-container)')
    refs = {}
    for prog in PROGS:
        want = pin[prog + '_sha256']
        if not want:
            refuse('prowl-oracle.toml %s_sha256 is empty: the oracle is not pinned yet' % prog)
        path = pathlib.Path(pin[prog])
        if not path.is_file():
            refuse('no GNU %s at %s' % (prog, path))
        if hashlib.sha256(path.read_bytes()).hexdigest() != want:
            refuse('%s is not the pinned GNU %s' % (path, prog))
        refs[prog] = path
    libc = libc_line()
    if pin['glibc_line'] and libc != pin['glibc_line']:
        refuse('libc identity: ' + libc)
    return refs


def field():
    refs = {}
    for prog, env, name in (('find', 'PROWL_FIELD_FIND', 'gfind'), ('xargs', 'PROWL_FIELD_XARGS', 'gxargs')):
        path = os.environ.get(env) or shutil.which(name) or ''
        if not os.path.isfile(path):
            refuse('no local GNU %s for the field leg (%s, or %s)' % (prog, name, env))
        refs[prog] = pathlib.Path(path)
    return refs


def oracle(cases, refs, bin_dir, out, reviews, blocked, label, record=None):
    counts = dict.fromkeys(('agree', 'reviewed', 'blocked', 'differ', 'stale-reviewed', 'stale-blocked', 'harness'), 0)
    table = None
    if record:
        table = open(record, 'w')
        table.write(json.dumps(record_head(refs), sort_keys=True) + '\n')
    ours = {p: (bin_dir / p).resolve() for p in PROGS}
    for prog in {c['prog'] for c in cases}:
        if not ours[prog].is_file():
            refuse('no prowl %s at %s' % (prog, ours[prog]))
    print('oracle: %s %s against %s, %d cases' % (label, bin_dir, ', '.join(str(refs[p]) for p in sorted(refs)),
                                                  len(cases)), flush=True)
    for case in cases:
        scratch = out / 'work' / case['name']
        got, broken = compare(case, refs[case['prog']], ours[case['prog']], scratch)
        v = 'harness' if broken else verdict(case, got, reviews, blocked)
        counts[v] += 1
        if table:
            replay, why, macos = classify(case)
            line = {'name': case['name'], 'case_sha256': case_sha(case), 'replay': replay, 'why': why, 'macos': macos,
                    'gnu': None if broken or 'gnu' not in got else gnu_entry(got['gnu'], case.get('merged')),
                    'harness': broken}
            table.write(json.dumps(line, sort_keys=True) + '\n')
        if v not in ('agree', 'reviewed', 'blocked'):
            (out / 'diffs').mkdir(exist_ok=True)
            (out / 'diffs' / (case['name'] + '.json')).write_text(json.dumps(
                dict(name=case['name'], verdict=v, why=broken, gnu=got.get('gnu'), prowl=got.get('prowl')), indent=1) + '\n')
            print('%s %s%s' % (v.upper(), case['name'], ' (%s)' % broken if broken else ''), flush=True)
        MKTREE.remove(scratch)
    if table:
        table.close()
    print('oracle: %d cases: %s' % (len(cases), ', '.join('%d %s' % (n, k) for k, n in counts.items())), flush=True)
    return counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--bin', default='target/native')
    ap.add_argument('--only')
    ap.add_argument('--field', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--record', help="also write GNU's outcome of every case compared, as the replay table's rows")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    try:
        cases = load_cases(ROOT / 'tests' / 'cases')
        host = 'linux' if sys.platform.startswith('linux') else 'macos'
        cases = [c for c in cases if not a.only or fnmatch.fnmatchcase(c['name'], a.only)]
        selected, skipped = runnable(cases, host, os.environ)
        for name, why in skipped:
            print('SKIP %s (%s)' % (name, why), flush=True)
        out = ROOT / 'target' / 'oracle'
        MKTREE.remove(out)
        out.mkdir(parents=True)
        if not selected:
            print('oracle: 0 cases: nothing to compare', flush=True)
            (out / 'summary.json').write_text(json.dumps({'cases': 0, 'skipped': len(skipped)}) + '\n')
            return 0
        refs = field() if a.field else pinned(a.bin)
        reviews = json.loads((ROOT / 'tests' / 'divergences.json').read_text())
        blocked = json.loads((ROOT / 'tests' / 'upstream-blocked.json').read_text())
        counts = oracle(selected, refs, ROOT / a.bin, out, reviews, blocked, 'FIELD (non-gating)' if a.field else 'GATE',
                        record=a.record)
    except Refused as e:
        print('oracle: REFUSED: %s' % e, flush=True)
        return 2
    (out / 'summary.json').write_text(json.dumps(dict(counts, cases=len(selected), skipped=len(skipped)),
                                                 sort_keys=True) + '\n')
    if a.field:
        return 0
    return 1 if any(counts[k] for k in ('differ', 'stale-reviewed', 'stale-blocked', 'harness')) else 0


# ---- the harness's own rows, against stand-in programs ----
# A script cannot see the argv[0] it was given (the kernel passes the script's path), so the stand-ins name
# themselves `find` in their own text.
STAND_IN = r'''#!/usr/bin/env python3
import os, sys
mode = %r
args = sys.argv[1:]
if mode == 'touch':
    open('t/new', 'w').close()
if mode == 'argv':
    sys.stdout.buffer.write(b'\0'.join(os.fsencode(a) for a in args))
    sys.exit(0)
if mode == 'cwd':
    print(os.getcwd())
    sys.exit(0)
if mode == 'nofile':
    import resource
    print(resource.getrlimit(resource.RLIMIT_NOFILE)[0])
    sys.exit(0)
for d, dirs, files in os.walk(args[0] if args else '.'):
    for n in dirs + files:
        print(os.path.join(d, n))
sys.stdout.flush()
sys.stderr.write('find: note\n')
sys.exit(3 if mode == 'odd' else 0)
'''


def self_test():
    rows = fails = 0

    def say(ok, what):
        nonlocal rows, fails
        rows += 1
        fails += not ok
        print('oracle-self-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix='oracle-self-test-'))
    try:
        progs = {}
        for mode in ('plain', 'odd', 'touch', 'argv', 'cwd', 'nofile'):
            p = tmp / ('stand-in-' + mode)
            p.write_text(STAND_IN % mode)
            p.chmod(0o755)
            progs[mode] = p
        case = {'name': 'walk-basic', 'prog': 'find', 'argv': ['t'], 'tree': {'gen': 'basic', 'seed': 7}}
        got, broken = compare(case, progs['plain'], progs['plain'], tmp / 's1')
        say(broken is None and got['gnu'] == got['prowl'] and bytes.fromhex(got['gnu'][0]).count(b'\n') == 14
            and verdict(case, got, {}, {}) == 'agree', 'OS1 one tree, both programs: the same program agrees with itself')
        got, broken = compare(case, progs['plain'], progs['odd'], tmp / 's2')
        say(broken is None and verdict(case, got, {}, {}) == 'differ' and got['prowl'][2] == 3,
            'OS2 a different status differs')
        got, broken = compare(case, progs['plain'], progs['touch'], tmp / 's3')
        say(broken == 'prowl changed the tree', 'OS3 a run that changes the tree is a harness failure (%s)' % broken)
        got, _ = compare(case, progs['plain'], progs['odd'], tmp / 's4')
        sha = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        review = {case['name']: dict(rule='status-x', case_sha256=sha, gnu=got['gnu'], prowl=got['prowl'])}
        moved = {case['name']: dict(review[case['name']], prowl=got['gnu'])}
        say(verdict(case, got, review, {}) == 'reviewed' and verdict(case, got, moved, {}) == 'stale-reviewed'
            and verdict(case, dict(got, prowl=got['gnu']), review, {}) == 'stale-reviewed'
            and verdict(case, got, {}, review) == 'blocked',
            'OS4 a review or a blocked row holds only while case and outcomes are exactly its own')
        c2 = {'name': 'argv-bytes', 'prog': 'find', 'argv': [{'hex': 'ff'}, 'x']}
        got, _ = compare(c2, progs['argv'], progs['argv'], tmp / 's5')
        say(bytes.fromhex(got['gnu'][0]) == b'\xff\0x', 'OS5 an argument may be bytes that are not UTF-8')
        c3 = dict(case, name='walk-merged', merged=True)
        got, _ = compare(c3, progs['plain'], progs['plain'], tmp / 's6')
        say(len(got['gnu']) == 4 and bytes.fromhex(got['gnu'][3][0]).endswith(b'find: note\n'),
            'OS6 a merged case also keeps the single-pipe interleaving')
        d = tmp / 'cases'
        d.mkdir()
        (d / 'a.jsonl').write_text(json.dumps(dict(case, name='Walk')) + '\n' + json.dumps(dict(case, name='walk')) + '\n')
        try:
            load_cases(d)
            folded = None
        except Refused as e:
            folded = str(e)
        say(folded is not None and 'letter case' in folded, 'OS7 case names that fold together are refused')
        (d / 'a.jsonl').write_text(json.dumps({'name': 'x', 'prog': 'grep', 'argv': []}) + '\n')
        try:
            load_cases(d)
            bad = None
        except Refused as e:
            bad = str(e)
        say(bad is not None and 'prog' in bad, 'OS8 a case of no known program is refused')
        os.environ.pop('PROWL_IN_CONTAINER', None)
        try:
            pinned(ROOT / 'target' / 'native')
            out_of = None
        except Refused as e:
            out_of = str(e)
        say(out_of is not None and 'container' in out_of, 'OS9 the gate refuses to run outside the oracle container')
        pin = tomllib.loads((ROOT / 'prowl-oracle.toml').read_text())['oracle']
        os.environ['PROWL_IN_CONTAINER'] = '1'
        try:
            pinned(ROOT / 'target' / 'native')
            unpinned = None
        except Refused as e:
            unpinned = str(e)
        finally:
            os.environ.pop('PROWL_IN_CONTAINER', None)
        say(unpinned is not None and (pin['find_sha256'] == '' and 'not pinned yet' in unpinned or pin['find_sha256'] != ''),
            'OS10 while the GNU digests are empty, the gate compares nothing (%s)' % unpinned)
        stub = pathlib.Path(tmp) / 'libc-stand-in'
        stub.write_text('#!/bin/sh\necho "GNU C Library (stand-in 9.1) stable release version 9."\necho "second line"\n')
        stub.chmod(0o755)
        line_of = globals().get('libc_line')
        try:
            got_line = line_of(str(stub)) if line_of else None
        except Exception as e:
            got_line = '%s: %s' % (type(e).__name__, e)
        import inspect
        say(got_line == 'GNU C Library (stand-in 9.1) stable release version 9.' and "'ldd'" not in inspect.getsource(pinned)
            and 'libc_line(' in inspect.getsource(pinned),
            'OS11 the C library\'s identity is the first line the library itself prints, not ldd\'s (%s)' % got_line)
        fake = tmp / 'fake-tmpfs'
        fake.mkdir()
        c4 = {'name': 'order-tmpfs-x', 'prog': 'find', 'argv': ['.'], 'fs': 'tmpfs', 'tree': {'gen': 'basic', 'seed': 7}}
        os.environ['PROWL_TMPFS'] = str(fake)
        try:
            got, broken = compare(c4, progs['cwd'], progs['cwd'], tmp / 's7')
            where = bytes.fromhex(got['gnu'][0]).decode().strip() if got.get('gnu') else ''
        except Exception as e:
            broken, where = '%s: %s' % (type(e).__name__, e), ''
        finally:
            os.environ.pop('PROWL_TMPFS', None)
        left = sorted(str(x.relative_to(fake)) for x in fake.rglob('*'))
        say(broken is None and where.startswith(os.path.realpath(fake)) and not left,
            'OS12 a case with "fs": "tmpfs" runs both programs in a tree built under $PROWL_TMPFS, removed after (%s%s)'
            % (where or broken, '; left ' + ', '.join(left[:3]) if left else ''))
        pick = globals().get('runnable')
        try:
            run, skipped = pick([c4, case], 'linux', {}) if pick else (None, None)
            run2, skipped2 = pick([c4, case], 'linux', {'PROWL_TMPFS': str(fake)}) if pick else (None, None)
        except Exception as e:
            run = skipped = run2 = skipped2 = '%s: %s' % (type(e).__name__, e)
        say(run == [case] and skipped == [('order-tmpfs-x', 'needs PROWL_TMPFS, a tmpfs mount')]
            and run2 == [c4, case] and skipped2 == [],
            'OS13 without $PROWL_TMPFS a tmpfs case is skipped by name and counted, never compared (%s)' % (skipped,))
        locked = {'entries': [{'d': 't'}, {'d': 't/locked', 'mode': '000'}, {'f': 't/locked/f'},
                              {'d': 't/noread', 'mode': '300'}, {'f': 't/noread/f'}, {'f': 't/z'}]}
        c5 = {'name': 'denied-x', 'prog': 'find', 'argv': ['t'], 'tree': locked}
        w = tmp / 's8w'
        try:
            got, broken = compare(c5, progs['plain'], progs['plain'], tmp / 's8')
            w.mkdir()
            make_tree(w, locked)
            seen = (oct(os.lstat(w / 't/locked').st_mode & 0o7777), oct(os.lstat(w / 't/noread').st_mode & 0o7777))
            os.chmod(w / 't/locked', 0o700)
            os.chmod(w / 't/noread', 0o700)
            held = sorted(p.name for p in (w / 't').rglob('f'))
        except Exception as e:
            broken, seen, held = '%s: %s' % (type(e).__name__, e), None, None
        say(broken is None and seen == ('0o0', '0o300') and held == ['f', 'f'],
            'OS14 an entries tree may hold entries in a directory whose mode forbids it: each directory takes its '
            'mode after every entry is made (%s)' % (broken or (seen, held),))
        deep = tmp / 'deep-read'
        deep.mkdir()
        try:
            make_tree(deep, {'entries': [{'d': 't'}, {'d': 't/noexec', 'mode': '600'}, {'f': 't/noexec/f'}]})
            make_tree(deep, {'gen': 'chain', 'seed': 1, 'set': ['depth=3000'], 'at': 'c'})
            seen = read_tree(deep)
            broken = None
        except Exception as e:
            seen, broken = [], '%s: %s' % (type(e).__name__, str(e)[:120])
        chain = [r for r in seen if r[0] == 0 and r[1] == 'c' or r[0] > 0 and r[1] in ('d', 'leaf')]
        noexec = [r for r in seen if r[1] == 'f']
        say(broken is None and len(chain) == 3002 and len(noexec) == 1,
            'OS15 the tree is read one directory at a time, of any depth (a 3,000-deep chain: %d of 3,002 entries), '
            'and an entry it cannot stat is a row, not a failure (%s)' % (len(chain), broken or noexec))
        c6 = {'name': 'nofile-x', 'prog': 'find', 'argv': [], 'nofile': 16}
        try:
            got, broken = compare(c6, progs['nofile'], progs['nofile'], tmp / 'nofile-run')
            limit = bytes.fromhex(got['gnu'][0]).decode().strip()
        except Exception as e:
            broken, limit = '%s: %s' % (type(e).__name__, e), ''
        say(broken is None and limit == '16',
            'OS16 a case\'s "nofile" is the soft RLIMIT_NOFILE both programs start with (%s)' % (broken or limit))
        named = tmp / 'hex-names'
        named.mkdir()
        try:
            make_tree(named, {'entries': [{'d': {'hex': b't/d\xc3\xa9'.hex()}}, {'f': {'hex': b't/d\xc3\xa9/caf\xc3\xa9'.hex()}},
                                          {'l': {'hex': b't/l\xc3\xa9'.hex()}, 'to': {'hex': b'd\xc3\xa9'.hex()}}]})
            made = sorted(os.fsencode(x.relative_to(named)) for x in named.rglob('*'))
            target = os.readlink(os.fsencode(named / 't') + b'/l\xc3\xa9')
            broken = None
        except Exception as e:
            made, target, broken = [], b'', '%s: %s' % (type(e).__name__, e)
        say(broken is None and made == [b't', b't/d\xc3\xa9', b't/d\xc3\xa9/caf\xc3\xa9', b't/l\xc3\xa9']
            and target == b'd\xc3\xa9',
            'OS17 an entries tree names a path or a link target by its bytes, {"hex": ...}, as argv may (%s)'
            % (broken or made))
        plain = {'name': 'walk-basic', 'prog': 'find', 'argv': ['t'], 'tree': {'gen': 'basic', 'seed': 7, 'at': 't'}}
        merged = dict(plain, name='denied-merged', merged=True)
        owners = {'name': 'user-x', 'prog': 'find', 'argv': ['t', '-user', 'root'], 'tree': plain['tree']}
        deep = {'name': 'deep-x', 'prog': 'find', 'argv': ['t'], 'tree': {'gen': 'chain', 'seed': 1, 'set': ['depth=10000']}}
        rec = tmp / 'record.jsonl'
        try:
            kinds = [classify(c) for c in (plain, owners, deep, dict(plain, name='order-x'),
                                           dict(plain, name='xdev-dev'), dict(plain, name='xdev-tree'),
                                           dict(plain, name='bytes-x', hosts=['linux']))]
            bins = tmp / 'rec-bin'
            bins.mkdir()
            (bins / 'find').symlink_to(progs['plain'])
            (tmp / 'rec-out').mkdir()
            oracle([plain, merged, owners], {'find': progs['plain']}, bins, tmp / 'rec-out', {}, {}, 'SELF',
                   record=rec)
            lines = [json.loads(x) for x in rec.read_text().splitlines()]
            head, rows_ = lines[0], {x['name']: x for x in lines[1:]}
            g = rows_['walk-basic']['gnu']
            again, _ = compare(plain, progs['plain'], progs['plain'], tmp / 'rec-check')
            want = records(bytes.fromhex(again['gnu'][0]))
            broken = None
        except Exception as e:
            kinds, head, rows_, g, want, broken = [], {}, {}, {}, None, '%s: %s' % (type(e).__name__, e)
        ok = (broken is None and head.get('record') == 1 and set(head) >= {'recorded', 'prowl', 'image', 'libc'}
              and sorted(rows_) == ['denied-merged', 'user-x', 'walk-basic']
              and [k[0] for k in kinds] == ['hosted', 'card-only', 'card-only', 'card-only', 'card-only', 'hosted',
                                           'hosted']
              and [k[2] for k in kinds] == [True, False, False, False, False, True, False]
              and rows_['user-x']['replay'] == 'card-only' and 'account' in rows_['user-x']['why']
              and g.get('status') == 0 and g['stdout']['records'] == 14
              and (g['stdout']['records'], g['stdout']['records_sha256']) == want
              and g['stderr']['text'] == 'find: note\n'
              and rows_['denied-merged']['gnu']['merged']['status'] == 0
              and rows_['walk-basic']['case_sha256'] == case_sha(plain))
        say(ok, 'OS18 --record writes the table: a header naming what made it, then per case its class (hosted, '
                'card-only and why, macOS or not) and GNU\'s status, stdout and stderr as digests and sorted '
                'records (%s)' % ((broken or (head.get('record'), kinds, sorted(rows_))),))
        linked = tmp / 'linked'
        linked.mkdir()
        try:
            make_tree(linked, {'entries': [{'d': 't'}, {'f': 't/f'}, {'l': 't/l', 'to': 'f'}, {'l': 't/m', 'to': 'no'}]})
            lmodes = [stat.S_IMODE(os.lstat(linked / 't' / n).st_mode) for n in ('l', 'm')]
            broken = None
        except Exception as e:
            lmodes, broken = [], '%s: %s' % (type(e).__name__, e)
        say(broken is None and lmodes == [0o777, 0o777],
            'OS19 a link the harness makes has mode 0777 on every host, as Linux gives every link (%s)'
            % (broken or ' '.join('%o' % m for m in lmodes)))
        batch = classify({'name': 'exec-x', 'prog': 'find', 'argv': ['t', '-exec', 'echo', '{}', '+']})
        each = classify({'name': 'exec-y', 'prog': 'find', 'argv': ['t', '-exec', 'echo', '{}', ';']})
        plus = classify({'name': 'exec-z', 'prog': 'find', 'argv': ['t', '-name', '+']})
        say(batch[0] == 'card-only' and 'batch' in batch[1] and each[0] == 'hosted' and plus[0] == 'hosted',
            'OS20 a case with -exec ... {} + is card-only: a batch line holds its paths in directory order (%s)'
            % ((batch, each, plus),))
    finally:
        MKTREE.remove(tmp)
    print('ORACLE-SELF-TEST rows=%d failed=%d' % (rows, fails))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
