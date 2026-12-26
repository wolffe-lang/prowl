#!/usr/bin/env python3
"""Tests for the exact release file list and notice identities."""

import hashlib
import io
import runpy
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = runpy.run_path(str(ROOT / "packaging/check-release.py"))
LINUX = CHECK["LINUX"]
TOP = f"prowl-0.1.0-{LINUX}"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.archive = self.directory / f"{TOP}.tar.gz"

    def pack(self, missing=None, extra=None):
        files = CHECK["FILES"] - {missing} | ({extra} if extra else set())
        with tarfile.open(self.archive, "w:gz") as tar:
            top = tarfile.TarInfo(TOP)
            top.type = tarfile.DIRTYPE
            top.mode = 0o755
            tar.addfile(top)
            for name in sorted(files):
                info = tarfile.TarInfo(f"{TOP}/{name}")
                info.mode = 0o755 if name in CHECK["PROGRAMS"] else 0o644
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.archive.with_name(self.archive.name + ".sha256").write_text(f"{digest}  {self.archive.name}\n")

    def test_exact_archive(self):
        self.pack()
        self.assertEqual(CHECK["unpack"](self.archive, self.directory, TOP), self.directory / TOP)

    def test_missing_notices_fail_even_with_matching_sidecar(self):
        self.pack(missing="THIRD-PARTY-NOTICES")
        with self.assertRaisesRegex(ValueError, "FAIL archive-files: missing.*THIRD-PARTY-NOTICES"):
            CHECK["unpack"](self.archive, self.directory, TOP)

    def test_extra_alias_fails_even_with_matching_sidecar(self):
        self.pack(extra="gfind")
        with self.assertRaisesRegex(ValueError, "FAIL archive-files: invalid member.*gfind"):
            CHECK["unpack"](self.archive, self.directory, TOP)

    def test_notices_must_match_build_record(self):
        runtime = b"fixture runtime text"
        linux = b"NOTICES FOR THE C START FILES\npackage, its copyright file"
        sep = b"\n" + b"#" * 100 + b"\n\n"
        raw = sep.join((b"THIRD-PARTY NOTICES FOR PROWL 0.1.0\n", runtime, linux))
        notice = self.directory / "THIRD-PARTY-NOTICES"
        notice.write_bytes(raw)
        recorded = {"notices": {"sha256": hashlib.sha256(raw).hexdigest(),
                                "runtime_sha256": hashlib.sha256(runtime).hexdigest()}}
        CHECK["notice_check"](self.directory, recorded, LINUX)
        notice.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "FAIL archive-notices: recorded notice digest differs"):
            CHECK["notice_check"](self.directory, recorded, LINUX)


if __name__ == "__main__":
    unittest.main(verbosity=2)
