#!/usr/bin/env python3
"""Exercise the hosted upload paths and archive command with raw fixture names."""
import pathlib
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
FORBIDDEN = frozenset('\n\r":<>|*?')
FIXTURES = ['a space', 'line\nbreak', 'café', "quote'\";$HOME"]
FIXTURES += [f'other{char}name' for char in '\r:<>|*?']
FILES = {
    'tests/checked.json': b'{"status":0}\n',
    'xargs/end-to-end-test/.hidden': b'\x00\xff',
    'xargs/end-to-end-test/native/helper/xprobe': b'\x00argv\x00',
    'xargs/end-to-end-test/release/real-echo/stdout': b'line\nbreak\n',
    **{f'xargs/end-to-end-test/tree/{name}': b'data\n' for name in FIXTURES},
}


def retention(job, artifact):
    # These two jobs use literal paths (or an indented list of literal paths).
    body = re.search(rf'^  {job}:\n(.*?)(?=^  [\w-]+:|\Z)', WORKFLOW, re.M | re.S)[1]
    steps = re.split(r'^      - ', body, flags=re.M)[1:]
    index, = [i for i, step in enumerate(steps)
              if 'uses: actions/upload-artifact@' in step and f'          name: {artifact}\n' in step]
    upload = steps[index]
    assert '        if: ${{ !cancelled() }}\n' in upload
    paths, = re.findall(r'^          path: (.+)$', upload, re.M)
    paths = re.findall(r'^            (\S+)$', upload, re.M) if paths == '|' else [paths]
    assert paths and all(re.fullmatch(r'target/[\w.-]+', path) for path in paths), paths
    prior = steps[index - 1]
    stage = None
    if prior.startswith('name: Archive evidence for upload\n'):
        assert '        if: ${{ !cancelled() }}\n' in prior
        command, = re.findall(r'^        run: (.+)$', prior, re.M)
        stage = shlex.split(command)
        assert stage[:2] == ['sh', 'ci/archive-evidence.sh'], stage
    return paths, stage


def upload_files(workspace, paths):
    files = set()
    for path in paths:
        entry = workspace / path
        if entry.is_file():
            files.add(path)
        elif entry.is_dir():
            files.update(p.relative_to(workspace).as_posix() for p in entry.rglob('*') if p.is_file())
    return files


def check_archive(workspace, archive, roots):
    expected = {name: contents for name, contents in FILES.items() if name.split('/')[0] in roots}
    with tarfile.open(workspace / archive, 'r:gz') as packed:
        members = [member for member in packed if member.isfile()]
        assert len(members) == len(expected), [m.name for m in members]
        assert {m.name: packed.extractfile(m).read() for m in members} == expected
        assert all(m.mode == (0o751 if m.name.endswith('/xprobe') else 0o640) for m in members)


def check_job(job, artifact, roots):
    paths, stage = retention(job, artifact)
    with tempfile.TemporaryDirectory(prefix='prowl-evidence-') as work:
        workspace = pathlib.Path(work)
        for name, data in FILES.items():
            path = workspace / 'target' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o751 if name.endswith('/xprobe') else 0o640)
        if stage:
            (workspace / 'ci').mkdir()
            shutil.copyfile(ROOT / stage[1], workspace / stage[1])
            subprocess.run(stage, cwd=workspace, check=True, timeout=15)
        files = upload_files(workspace, paths)
        bad = sorted(path for path in files if FORBIDDEN.intersection(path))
        if bad:
            for path in bad:
                print(f'FAIL upload-paths-{job} forbidden={path!r}')
            return False

        assert stage, 'retention step did not archive the raw evidence'
        archive = stage[2]
        assert files == {archive} and archive.endswith('.tar.gz'), files
        check_archive(workspace, archive, roots)
        for name, data in FILES.items():
            assert (workspace / 'target' / name).read_bytes() == data, name
        print(f'PASS upload-paths-{job}: single safe archive, all names and bytes retained')

        # Reuse the same output to detect stale uploads as partial evidence disappears.
        for root in reversed(roots):
            shutil.rmtree(workspace / 'target' / root)
            roots = roots[:-1]
            subprocess.run(stage, cwd=workspace, check=True, timeout=15)
            if roots:
                assert upload_files(workspace, paths) == {archive}
                check_archive(workspace, archive, roots)
            else:
                assert not upload_files(workspace, paths)
        print(f'PASS partial-evidence-{job}: available roots retained, no stale empty upload')
    return True


if __name__ == '__main__':
    linux = check_job('linux', 'linux-evidence', ('tests', 'xargs'))
    macos = check_job('macos', 'macos-xargs-evidence', ('xargs',))
    raise SystemExit(not (linux and macos))
