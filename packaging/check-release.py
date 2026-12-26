#!/usr/bin/env python3
"""Check the release inputs and independently exercise a prowl archive."""

import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

PROGRAMS = ("find", "xargs")
FILES = {
    *PROGRAMS, "BUILD.json", "CHANGELOG.md", "LICENSE", "LICENSE-TRAINING-DATA",
    "README.md", "THIRD-PARTY-NOTICES", "wolf-toolchain.toml",
}
LINUX = "x86_64-unknown-linux-gnu"
MACOS = "aarch64-apple-darwin"


def require(ok, row, why):
    if not ok:
        raise ValueError(f"FAIL {row}: {why}")


def inputs(root):
    config = root / ".github/release.json"
    require(config.is_file(), "release-config", "missing .github/release.json")
    data = json.loads(config.read_text())
    expect = {name: f"target/release/{name}" for name in PROGRAMS}
    require(data["binaries"] == expect and not data.get("version_exemptions"),
            "release-config", "both product binaries must provide an observed version")
    require(data["build"] == ["tools/build", "--release"],
            "release-config", "use the normal release tier for upstream archives")
    require(data.get("extra_files") == ["LICENSE-TRAINING-DATA"],
            "release-config", "keep the training permission in each archive")
    require(data.get("experimental") is True, "release-config", "first release is experimental")
    print("PASS release-config both-binaries experimental release-tier")


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def unpack(archive, target, top):
    require(archive.name == f"{top}.tar.gz", "archive-name", str(archive))
    sidecar = archive.with_name(archive.name + ".sha256")
    digest = sha256(archive)
    require(sidecar.read_text() == f"{digest}  {archive.name}\n", "archive-sha256", str(archive))
    expected = {f"{top}/{name}" for name in FILES}
    seen = set()
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar:
            p = PurePosixPath(m.name)
            require(str(p) == m.name and m.name not in seen, "archive-files", f"invalid member {m.name!r}")
            is_bin = p.name in PROGRAMS
            if m.name == top:
                require(m.isdir() and m.mode == 0o755, "archive-files", "wrong top directory")
            else:
                require(m.name in expected and m.isfile() and 0 < m.size <= 64 * 1024 * 1024,
                        "archive-files", f"invalid member {m.name!r}")
                require(m.mode == (0o755 if is_bin else 0o644), "archive-files", f"wrong mode on {p.name}")
            require((m.uid, m.gid, m.mtime, m.uname, m.gname) == (0, 0, 0, "", ""),
                    "archive-files", f"wrong reproducible metadata on {p.name}")
            seen.add(m.name)
        absent = sorted((expected | {top}) - seen)
        require(not absent, "archive-files", f"missing {absent}")
        tar.extractall(target, filter="data")
    print(f"PASS archive-files exact={len(FILES)} sha256={digest}")
    return target / top


def notice_check(directory, record, host):
    notice = directory / "THIRD-PARTY-NOTICES"
    noted = record.get("notices", {})
    require(sha256(notice) == noted.get("sha256"), "archive-notices", "recorded notice digest differs")
    raw = notice.read_bytes()
    parts = raw.split(b"\n" + b"#" * 100 + b"\n\n")
    count = 3 if host == LINUX else 2
    require(len(parts) == count and parts[0].startswith(b"THIRD-PARTY NOTICES FOR PROWL "),
            "archive-notices", "unexpected notice sections")
    require(bool(parts[1].strip()) and hashlib.sha256(parts[1]).hexdigest() == noted.get("runtime_sha256"),
            "archive-notices", "recorded runtime digest differs")
    if host == LINUX:
        require(parts[2].startswith(b"NOTICES FOR THE C START FILES\n") and b" its copyright file" in parts[2],
                "archive-notices", "missing real Linux C start file notices")
    print(f"PASS archive-notices sections={count - 1}")


def sh_readelf(path, option):
    return subprocess.run(["readelf", option, str(path)], check=True,
                          capture_output=True, text=True, timeout=15,
                          env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout


def linux_elf(path, static):
    hdr = sh_readelf(path, "-hW")
    require(re.search(r"(?m)^\s*Class:\s+ELF64\b", hdr) and
            re.search(r"(?m)^\s*Machine:\s+Advanced Micro Devices X86-64\s*$", hdr),
            "archive-linkage", f"{path.name}: expected x86-64 ELF")
    interp = bool(re.search(r"(?m)^\s*INTERP\s", sh_readelf(path, "-lW")))
    needed = re.findall(r"\(NEEDED\).*\[([^\]]+)\]", sh_readelf(path, "-dW"))
    if static:
        require(not interp and not needed, "archive-linkage", f"{path.name}: not a static ELF")
        print(f"PASS static-witness {path.name} PT_INTERP=absent DT_NEEDED=absent (not released)")
    else:
        require(interp and "libc.so.6" in needed,
                "archive-linkage", f"{path.name}: not the expected dynamic GNU ELF: {interp=} {needed=}")
        versions = re.findall(r"\bName: GLIBC_([0-9]+(?:\.[0-9]+)+)\b", sh_readelf(path, "-VW"))
        require(bool(versions), "archive-linkage", f"{path.name}: no GNU libc symbol version found")
        high = max(versions, key=lambda s: tuple(map(int, s.split("."))))
        print(f"PASS archive-linkage {path.name} dynamic DT_NEEDED={','.join(needed)} highest-GLIBC-symbol={high}")


def runtime(directory, scratch, version, record, pipeline=True):
    env = {"HOME": str(scratch), "TMPDIR": str(scratch), "SHELL": "/bin/sh", "LC_ALL": "C",
           "PATH": "/usr/bin:/bin"}

    def invoke(name, *argv, stdin=None):
        return subprocess.run([str(directory / name), *argv], input=stdin,
                              stdin=subprocess.DEVNULL if stdin is None else None,
                              capture_output=True, timeout=15, cwd=scratch, env=env)

    versions = {}
    for name in PROGRAMS:
        got = invoke(name, "--version")
        first = got.stdout.splitlines()[:1]
        expected = f"{name} (prowl) {version}"
        require(got.returncode == 0 and not got.stderr and first == [expected.encode()],
                "archive-version", f"{name}: {got.returncode} {got.stdout!r} {got.stderr!r}")
        versions[name] = expected
    if record is not None:
        require(record.get("version_lines") == versions and record.get("version_exemptions") == {},
                "archive-version", "BUILD records a different version witness")
    print(f"PASS archive-version version={version} both-programs")
    if not pipeline:
        return
    fixture = scratch / "fixture"
    fixture.mkdir()
    (fixture / "a b").touch()
    (fixture / "other").mkdir()
    want = b"fixture/a b\0"
    produced = invoke("find", "fixture", "-type", "f", "-print0")
    require(produced.returncode == 0 and not produced.stderr and produced.stdout == want,
            "archive-pipeline", f"find: {produced.returncode} {produced.stdout!r} {produced.stderr!r}")
    received = invoke("xargs", "-0", "/usr/bin/printf", "%s\\n", stdin=produced.stdout)
    require(received.returncode == 0 and not received.stderr and received.stdout == b"fixture/a b\n",
            "archive-pipeline", f"xargs: {received.returncode} {received.stdout!r} {received.stderr!r}")
    print("PASS archive-pipeline find-print0-to-xargs-0 exact-bytes")


def check(args):
    if args.inputs:
        inputs(args.inputs)
        return
    require(bool(args.version and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version)),
            "archive-version", "supply a numeric version")
    with tempfile.TemporaryDirectory(prefix="prowl-release-") as work:
        scratch = Path(work) / "home"
        scratch.mkdir()
        if args.static_bin:
            d = args.static_bin.resolve()
            for name in PROGRAMS:
                linux_elf(d / name, static=True)
            runtime(d, scratch, args.version, None, pipeline=False)
            return
        require(bool(args.host and args.source and re.fullmatch(r"[0-9a-f]{40}", args.source)),
                "archive-build", "supply the host and exact source SHA")
        directory = unpack(args.archive, Path(work), f"prowl-{args.version}-{args.host}")
        record = json.loads((directory / "BUILD.json").read_text())
        identity = (1, "prowl", args.version, args.host, args.source)
        require(tuple(record.get(k) for k in ("schema", "name", "version", "host", "source_commit")) == identity,
                "archive-build", "BUILD has a different release identity")
        require(record.get("toolchain_sha256") == sha256(directory / "wolf-toolchain.toml"),
                "archive-build", "BUILD has a different toolchain identity")
        notice_check(directory, record, args.host)
        if args.host == LINUX:
            for name in PROGRAMS:
                linux_elf(directory / name, static=False)
        runtime(directory, scratch, args.version, record)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    command = p.add_mutually_exclusive_group(required=True)
    command.add_argument("--inputs", type=Path)
    command.add_argument("--archive", type=Path)
    command.add_argument("--static-bin", type=Path)
    p.add_argument("--version")
    p.add_argument("--host", choices=[LINUX, MACOS])
    p.add_argument("--source")
    try:
        check(p.parse_args())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as e:
        p.exit(1, f"{e}\n")


if __name__ == "__main__":
    main()
