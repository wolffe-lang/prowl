# Changelog

## 0.1.0 — 2026-12-26

The experimental first release of `find` and `xargs` in wolf. The reference is GNU findutils 4.11.0.
This is not a drop-in replacement for GNU findutils or a claim of full POSIX conformance.

- `xargs` runs commands directly and in order, with default quoting or NUL input and bounded batching.
  It takes `-0`, `-r`, `-E`, `-n`, `-s`, `-t` and `-x`. It refuses `-I`, `-L`, `-p`, parallel execution,
  and command buffers over 131,072 bytes. It also refuses non-UTF-8 input that would have to be passed to a child.
- `find` still needs about 125 bytes per entry while holding the listing of a single very wide directory. On
  file systems that sort by inode it may make one extra stat call per entry in a block of more than 10,000.
  If that directory is readable but not searchable, `find` leaves the entries in listing order instead;
  GNU orders them by inode.
- The Linux x86-64 and macOS arm64 archives carry both executables, the licences, the toolchain pin,
  third-party notices, and a build record. See Installing in the README. Do not put the directory ahead of
  your system `find` and `xargs` unless you intend to replace them for that shell.
- The scaffold: the pinned toolchain (wolf 0.2.45, lupin 0.1.63, wolf-std 20e8daba) and oracle (GNU findutils
  4.11.0), the offline oracle image's recipe and its fetch ladder, the seeded tree builder, the byte harness, and
  CI.
- `find` walks:
  - starting points; `-P`, `-H`, `-L` and `-follow`; `-depth`, `-mindepth`, `-maxdepth`, `-xdev` and `-mount`;
  - the tests `-name`, `-iname`, `-path`, `-ipath`, `-wholename`, `-iwholename`, `-type`, `-xtype`, `-perm`,
    `-user`, `-group`, `-readable`, `-writable`, `-executable`, `-true` and `-false`;
  - the actions `-print`, `-print0`, `-prune`, `-exec … ;` and `-exec … {} +`, the last in GNU's 131,072-byte
    batches;
  - the operators, with GNU's parse errors.
  - It keeps GNU's order for large directories, and its diagnostics, warnings and statuses are in GNU's words.
- The walk holds at most eight directories and reaches every entry relative to its directory: any depth, any
  path length.
- Names that are not UTF-8 are printed and matched as bytes. Where wolf has no call for them yet, they are
  refused by name (wolf-lang#687, wolf-lang#1019). So are the access tests past `PATH_MAX` (wolf-std#191).
- The harness builds trees with entries in unreadable directories, of any depth, and with names given as bytes.
  It reads them back one directory at a time, and can run a case under a descriptor limit.
- The oracle image's package closure, locked from Ubuntu's signed indexes (77 packages), installed by apt from a
  local repository with no network. The inputs ladder asks the archive's pool first, treats a missing file as no
  failure, and asks a failing source last instead of dropping it.
- The oracle pinned: GNU find's and xargs's digests and the C library's own first line, measured from two builds of
  the image with no network and no layer cache, which agree.
- `tools/mktree` names no two entries alike: the default wide tree (1,000,000 files) could not be built, because a
  random stem ending in a hex digit ran into the index after it (#2). The breadth, large and wide trees' digests
  change with it.
- GNU's recorded results, replayed on the hosted runners: a run of the oracle image records each case's outcome
  (`tools/oracle.py --record`, `tools/record-table.py`), and `tools/replay` compares prowl with the table
  (`tests/gnu-record.jsonl`) by status and by each stream's records; order is counted and never gated, a moved
  case is stale, and a host-dependent case is card-only, counted by reason.
- Fixed from the first record: a pattern ending in an unescaped backslash, or in a range a bracket leaves
  unfinished, matches nothing, and a backslash escapes inside brackets; `-perm +MODE` is symbolic and exact, and
  `X` is computed per file type; `-user` and `-group` with no argument; under `-L` a link out of reach for want of
  permission is reported and then printed; the global-option warning names the first word that is not an option,
  and `-d`, `-mount` and `-noleaf` warn too; `-iname` with a slash warns; `-mount` leaves out entries on another
  device.
- Patterns take POSIX's bracket classes in the C locale (`[:alpha:]` and the eleven others), and `[.c.]` and
  `[=c=]` for one byte, as GNU's recorded results answer them: an unknown class, or a class as a range's end,
  matches nothing; a `-` after a class is a member; under `-iname` and `-ipath` a class takes the byte as it is.
- Published differences: `--help`, `--version`, and `-L` past `PATH_MAX`, which GNU stops at.
