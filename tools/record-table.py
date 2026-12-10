#!/usr/bin/env python3
"""Assemble the replay table (`tests/gnu-record.jsonl`) from the per-glob files one run of the oracle image wrote
(`tools/oracle.py --record`, one file per `--only` glob), adding the image's id, which only the host knows.

    tools/record-table.py --image-id ID FILE... > tests/gnu-record.jsonl
    tools/record-table.py --self-test

Every file's first line must name the same run (the commit, the image, the pinned programs' digests and the C
library), and no case may appear twice. The table's first line is that run's, with `image_id` and the number of
rows added; the rows follow sorted by name. Exit 2 on a refusal, naming it.
"""
import argparse, json, pathlib, sys, tempfile

SAME = ('record', 'prowl', 'image', 'find_sha256', 'xargs_sha256', 'libc')


class Refused(Exception):
    pass


def assemble(paths, image_id):
    """-> the table's lines."""
    head, rows = None, {}
    for path in paths:
        lines = [json.loads(x) for x in pathlib.Path(path).read_text().splitlines() if x.strip()]
        if not lines or lines[0].get('record') != 1:
            raise Refused('%s does not start with a record head' % path)
        h = lines[0]
        if head is None:
            head = h
        elif any(h.get(k) != head.get(k) for k in SAME):
            raise Refused('%s names another run: %s' % (path, {k: h.get(k) for k in SAME if h.get(k) != head.get(k)}))
        for row in lines[1:]:
            if row['name'] in rows:
                raise Refused('%s records %s again' % (path, row['name']))
            rows[row['name']] = row
    if head is None:
        raise Refused('no record file given')
    if not image_id:
        raise Refused('the image id is needed: the run inside the image cannot read it')
    head = dict(head, image_id=image_id, rows=len(rows))
    return [json.dumps(head, sort_keys=True)] + [json.dumps(rows[n], sort_keys=True) for n in sorted(rows)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--image-id')
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('files', nargs='*')
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    try:
        out = assemble(a.files, a.image_id)
    except Refused as e:
        print('record-table: REFUSED: %s' % e, file=sys.stderr)
        return 2
    sys.stdout.write('\n'.join(out) + '\n')
    return 0


def self_test():
    rows = fails = 0

    def say(ok, what):
        nonlocal rows, fails
        rows += 1
        fails += not ok
        print('record-table-self-test: %s %s' % ('PASS' if ok else 'FAIL', what), flush=True)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix='record-table-self-test-'))
    try:
        head = {'record': 1, 'prowl': 'c0', 'image': 'img:tag', 'find_sha256': 'f', 'xargs_sha256': 'x', 'libc': 'L',
                'recorded': '2026-12-10T00:00:00Z'}

        def write(name, h, names):
            p = tmp / name
            p.write_text('\n'.join(json.dumps(x) for x in [h] + [{'name': n, 'replay': 'hosted'} for n in names]) + '\n')
            return p

        a1 = write('a.jsonl', head, ['walk-b', 'walk-a'])
        a2 = write('b.jsonl', dict(head, recorded='2026-12-10T00:05:00Z'), ['glob-a'])
        try:
            out = [json.loads(x) for x in assemble([a1, a2], 'sha256:abc')]
            err = None
        except Refused as e:
            out, err = [], str(e)
        say(err is None and out[0].get('image_id') == 'sha256:abc' and out[0].get('rows') == 3
            and [x['name'] for x in out[1:]] == ['glob-a', 'walk-a', 'walk-b'],
            'RT1 the files of one run become one table: its head with the image id and the row count, rows by name (%s)'
            % ((err or [x.get('name') for x in out]),))
        b = write('c.jsonl', dict(head, prowl='c1'), ['exec-a'])
        try:
            assemble([a1, b], 'sha256:abc')
            err = None
        except Refused as e:
            err = str(e)
        say(err is not None and 'another run' in err, 'RT2 a file of another run is refused by name (%s)' % err)
        d = write('d.jsonl', head, ['walk-a'])
        try:
            assemble([a1, d], 'sha256:abc')
            err = None
        except Refused as e:
            err = str(e)
        say(err is not None and 'again' in err, 'RT3 a case recorded twice is refused (%s)' % err)
        try:
            assemble([a1], '')
            err = None
        except Refused as e:
            err = str(e)
        say(err is not None and 'image id' in err, 'RT4 with no image id nothing is written (%s)' % err)
    finally:
        for p in tmp.iterdir():
            p.unlink()
        tmp.rmdir()
    print('RECORD-TABLE-SELF-TEST rows=%d failed=%d' % (rows, fails))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
