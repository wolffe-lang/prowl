# prowl

`find` and `xargs` in [wolf](https://github.com/wolffe-lang/wolf-lang), compared byte for byte with GNU
findutils 4.11.0.

## Status

`find` walks, with the options, tests, actions and operators its `--help` lists, and is compared with GNU's on
every row of `tests/cases/`. `xargs` answers `--help` and `--version` and refuses everything else by name.

## find

- **The walk.** Each starting point as given; `-P` (the default), `-H`, `-L` and `-follow`; pre-order, or
  post-order under `-depth`; `-mindepth`, `-maxdepth`, `-xdev` and `-mount`. `-xdev` prints a mount point and does
  not enter it; `-mount` leaves out every entry on another device than its starting point's, as POSIX.1-2024 has
  it and GNU's 4.11.0 does. A directory is read through a
  descriptor, and every entry below a starting point is reached relative to its directory, so neither depth nor
  path length bounds the walk. At most eight directories are held open at once; a chain of 3,000 directories
  walks under a limit of 16 descriptors. Under `-L`, link cycles and directory cycles are reported as GNU reports
  them, and the looping entry is not printed.
- **Order.** Entries come in the order the file system lists them, as GNU's do, with one exception that GNU
  makes too: a directory's listing is taken in blocks of 100,000 entries, and a block of more than 10,000 entries
  comes in ascending inode order on file systems that sort (ext4 and overlay, measured; tmpfs does not). The
  decision is made for each directory by the file system it is on. A file system type that was never measured is
  treated as one that sorts.
- **Messages.** Diagnostics are GNU's words, with standard output flushed before each, and the status is 1 after
  any. Warnings are on when standard input is a terminal or under `-warn`, as GNU's are.
- **Where wolf cannot yet do what GNU does, prowl refuses by name** (status 1) instead of answering differently:
  - a name that is not UTF-8, wherever the expression needs more than the listing: its record, following it as a
    link, entering it as a directory, or passing it to a command ([wolf-lang#687], [wolf-lang#1019]). Printing
    and matching such names work.
  - `-readable`, `-writable` and `-executable` on an entry whose path is longer than `PATH_MAX`
    ([wolf-std#191]).

  Each of these rows keeps GNU's outcome as its witness in `tests/upstream-blocked.json`.
- **Where prowl differs from GNU on purpose**, each difference is published with both outcomes in
  `tests/divergences.json`:
  - `--help` and `--version` print prowl's own text;
  - under `-L`, GNU stops at a path of `PATH_MAX` bytes with `File name too long` and status 1, so it never
    reaches an entry deeper than that; prowl reaches it, as both do without `-L`.

[wolf-lang#687]: https://github.com/wolffe-lang/wolf-lang/issues/687
[wolf-lang#1019]: https://github.com/wolffe-lang/wolf-lang/issues/1019
[wolf-std#191]: https://github.com/wolffe-lang/wolf-std/issues/191

## How it is checked

The oracle is GNU findutils 4.11.0, built from its release tarball by `configure` and `make` only, as an
unprivileged user, in an Ubuntu 24.04 image that is built with no network at all (`ci/oracle.Containerfile`).
Every input of that image is held by digest: Canonical's root filesystem tarball, each package of a lock file
(`ci/oracle-inputs.lock`), and findutils' tarball, accepted on its published sha256, with its signature checked
at the signer's fingerprint (`prowl-oracle.toml`). `ci/oracle-inputs` fetches them through a ladder of sources,
each attempt bounded, so no job waits on a package archive. The root filesystem tarball and GNU's files, which have
no other durable source, are also kept unmodified on this repository's `oracle-inputs` branch, asked first for
them. The packages are not kept there: each has three sources of its own (the archive's pool, Launchpad's
librarian and the archive's snapshot), and each is held to a digest read from a signed index. The package closure is resolved by hand from Ubuntu's
signed package indexes alone (`ci/oracle-lock`): each index is verified against the archive key that the root
filesystem tarball carries, and each package's size and digest are read from it, so no working mirror and no apt
are needed. The lock is committed with the closure's index entries (`ci/oracle-inputs.packages`), from which apt
installs it inside the image build, offline, and the installed versions are compared with the locked ones.
`ci/oracle-lock --check` anchors a committed lock again later, through the archive's snapshot for any version
since superseded.

`tools/oracle` runs each case of `tests/cases/` through both programs on one tree instance, one after the
other, so the host's directory order is the same for both, with `LC_ALL=C`. It compares standard output,
standard error, the exit status and, where a case asks, the interleaving of both in one pipe. A difference is
either fixed or published by name in `tests/divergences.json`; a row that a missing feature of wolf blocks is
kept in `tests/upstream-blocked.json` with GNU's outcome as its witness. `tools/mktree` builds the test trees
from a seed, the same on every host.

The hosted runners have no oracle image, so they replay GNU's results instead. A run of the image records, for
each case, GNU's exit status and its two streams (`tools/oracle.py --record`; `tools/record-table.py` assembles
`tests/gnu-record.jsonl`, naming the image and the commit). `tools/replay` runs prowl over the same cases and
compares the status, and each stream as a set of lines. Directory order is each file system's own, so the order
is the live oracle's to check, and the replay only counts it. A case whose result depends on the host the image
ran on (file system order, mounts, accounts, the 10,000-deep chain, and a `-exec … {} +` batch line, whose paths
come in directory order) is card-only: marked as such in the table or by the class rules at the head, and
counted by reason, never run, on a runner. The harness gives every link it makes mode 0777, as Linux does, so
the trees are the same on macOS.

## Clean room

prowl is written from POSIX.1-2024's `find` and `xargs`, the findutils manual and `--help`, and black-box runs
of the pinned build. No source of GNU findutils, gnulib, busybox, toybox, any BSD `find` or `xargs`, or `fd` is
read.

## Building and testing

    tools/fetch-toolchain              # the pinned wolf, lupin and std, by digest
    tools/build                        # target/native/ and target/release/, each with find and xargs
    tools/check-test                   # unit tests: checked machine, native, lupin
    tools/check-fmt
    python3 -I tools/check-programs    # both programs on every tier built
    python3 -I tools/mktree-test.py
    python3 -I tools/oracle.py --self-test
    tools/in-container tools/gate      # every leaf, in the oracle image

The release tier compiles through the `clang` on `PATH`, which must be clang 15 or newer; `tools/clang-identity`
names it and refuses an older one. `tools/in-container` runs a command in the oracle image as the calling user
(podman by default; `PROWL_ENGINE=docker` for docker).

## On PAX

prowl is meant to ship on PAX as `/bin/find` and `/bin/xargs`.

## Licence

GPL-3.0-or-later with the wolf Training Data Permission: see `LICENSE` and `LICENSE-TRAINING-DATA`.
