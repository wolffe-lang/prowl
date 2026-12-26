# prowl

`find` and `xargs` in [wolf](https://github.com/wolffe-lang/wolf-lang), compared byte for byte with GNU
findutils 4.11.0.

## Status

`find` walks, with the options, tests, actions and operators its `--help` lists, and is compared with GNU's on
every row of `tests/cases/`. `xargs` implements sequential first light: default and NUL input,
bounded batching, direct execution and child statuses, with `-0 -r -E -n -s -t -x`.
Its [ordered oracle transport](tests/xargs/README.md) replays verified GNU observations on both
compiled tiers. This is not the complete POSIX option surface: `-I`, `-L` and `-p` remain refused.

## Installing

The [release page](https://github.com/wolffe-lang/prowl/releases) has experimental
archives for Linux x86-64 (glibc) and macOS arm64. Verify the `.sha256` file before
extracting. Run `./find` and `./xargs` from the extracted directory, or invoke
them by their full paths. The two names are also used by the system commands;
do not put the directory first on `PATH` unless you mean to replace them.
The archives include `THIRD-PARTY-NOTICES` and `BUILD.json`.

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

## xargs

Input is streamed through a reusable 64 KiB buffer. Default parsing decodes xargs quotes and escapes,
not shell syntax; `-0` instead preserves every non-NUL byte literally, including empty items. Initial
command arguments repeat for each call. Without a utility, `echo` is found through PATH and invoked
directly. Ordinary children receive null stdin and inherit stdout/stderr; each is reaped before the
next starts. No shell expands item data.

`-n` limits added arguments, `-s` counts command and argument bytes including terminating NULs,
`-r` suppresses an empty invocation, and `-E` recognizes a decoded EOF marker. In NUL mode GNU's
ignored-EOF warning is retained. `-t` renders each command before execution. GNU's observed `-x`
behavior is preserved: strict count/size failure applies with an explicit argument-count constraint;
`-x` alone still size-splits.

Successful calls return 0. Ordinary child failures produce 123; exit 255 stops dispatch with 124;
signal death stops with 125. Cannot invoke/find produce 126/127; input/parser/assembly failures
produce 1. Prior completed calls are retained when a later batch is refused.

This first-light build supports a command buffer of at most 131072 bytes and explicitly refuses
larger `-s` requests. This is a bounded supported envelope, **not** discovery of ARG_MAX or exact raw
environment/stack accounting. The host-limits dependency remains open ([wolf-std#190]); the recorded
large-`-s` GNU result is retained as a dependency witness, not a portable golden or a claimed match.
An input, utility or initial argument that is not UTF-8 is refused by name with status 1: the entire
invalid batch makes no call ([wolf-lang#1019]). GNU's byte-execution outcome remains its witness.
`-I`, `-L`, `-p`, later GNU conveniences, long aliases and parallelism are refused by name. Help and
version remain prowl's own text. No complete POSIX/GNU conformance or cross-platform speed claim is made.

`tools/check-xargs` checks ordered child vectors, exact status/stdout/stderr and diagnostic segments
on native and release, plus actual find `-print0` to xargs `-0` over unusual UTF-8 names. It never
uses find's sorted-record comparison for xargs. The two later-option observations and the two named
dependency witnesses are counted explicitly, not hidden as passing GNU equality.

[wolf-std#190]: https://github.com/wolffe-lang/wolf-std/issues/190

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

## Memory

`find` keeps what must outlast an entry in a few flat lists of bytes and integers that it empties and refills in
place: the path, the listings of the directories on the current path (their names end to end, with each name's
start, its kind and its place in the printing order), the held directories, and each `-exec … {} +` batch.
Everything else made for an entry, and each directory's listing while it is read, is made inside a region that is
freed when the entry, or the reading of the listing, is done. So the walk's memory is that of the listings on the
current path, as GNU's is, and does not grow with the rest of the tree.

`tools/memory.py` holds this in CI, on both tiers, on Linux and macOS: each row runs `find` over a tree at two
sizes, reads the peak resident memory through `/usr/bin/time` from a small parent, and lets it grow by at most the
row's bound.

| row | command | sizes | bound |
|---|---|---|---|
| `mem-flat-walk` | `find T` | 20,000 and 200,000 entries | 1 MiB |
| `mem-flat-print0` | `find T -type f -print0` | same | 1 MiB |
| `mem-flat-perm` | `find T -perm -u+x` | same | 1 MiB |
| `mem-flat-exec` | `find T -type f -exec true {} +` | same | 2 MiB |
| `mem-chain-step` | `find T` | 1,000 and 5,000 levels | 2 MiB |
| `mem-wide-entry` | `find T` | 10,000 and 100,000 in one directory | 200 bytes an added entry |

On Linux (x86_64, in the oracle image) the flat rows grow by at most 0.6 MiB, the chain by about 1.2 MiB, and one
directory by about 125 bytes an added entry; before, the flat walk grew by about 700 bytes an entry.

On macOS the job runs every size halved (`tools/memory.py --half`): 10,000 and 100,000 entries, 500 and 2,500
levels, 5,000 and 50,000 in one directory, with the same bounds. There a chain of 5,000 levels takes over a minute
to build and longer to remove, and the full sizes added more than four minutes to the job. At half size the flat
rows catch a walk that keeps more than about 12 bytes an entry (about 6 at full size) and the chain one that keeps
more than about 1 KiB a level (about 512 bytes); the wide row's bound is per entry, so it catches the same at
either size.

A directory's listing is read as the runtime answers it, one row of bytes per entry (`src/dirlist/`), not through
the standard library's `fs.entries_at`, which builds a second list per entry and so more than doubles what a large
directory costs while it is held. That call is outside the standard library's documented surface: its shape is
held by the toolchain pin and checked against `fs.entries_at`, entry by entry, by `src/dirlist_test.lu`, and prowl
goes back to the documented listing once there is one that does not make a list per entry ([wolf-std#187]). One
directory of a million entries still costs about 125 bytes an entry while its listing is held, where GNU's whole
walk of it peaks at 31 MiB.

[wolf-std#187]: https://github.com/wolffe-lang/wolf-std/issues/187

For xargs, `tools/xargs-memory.py` uses a small native launcher under the same `/usr/bin/time`
measurement mechanism. Default and NUL streams grow from 8 to 128 MiB on Linux; peak growth must
stay within 2 MiB. An oversized unbroken item must fail with zero calls, within 1 MiB peak growth.
The constant-size sink's counters and ordered byte digest are independently checked against full
argv framing, and prove the expected work was consumed. A separate finite-prefix producer keeps
EOF unavailable: rejection must finish first, with the producer's broken pipe recorded.

Linux's measured children have a 256 MiB address-space cap. macOS uses the existing time parent and
finite half-size 4/64 MiB fixtures, with the same growth bars; **there is no enforced RLIMIT_AS cap
on macOS**. The finite input bounds the memory plant's possible retained data. Parent/tree and helper
peaks, a helper floor, faults and CPU/wall samples are retained; the maximum measured peak is gated
consistently. A same-image GNU comparison additionally requires peak <= 2 * GNU + 8 MiB on each
compiled tier. A Mac absolute reading is never compared to a GNU number from another system.
Replacement memory is explicitly not measured until `-I` is implemented.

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
    python3 -I tools/memory.py --bin-root target   # peak memory as the tree grows, both tiers
    python3 -I tools/mktree-test.py
    python3 -I tools/oracle.py --self-test
    python3 -I tools/xargs-oracle.py generate --check  # frozen input manifest
    sh tools/check-xargs               # ordered GNU replay and integration, both tiers
    python3 -I tools/xargs-memory.py   # first-light peak growth, both tiers
    tools/in-container tools/gate      # every leaf, in the oracle image

The release tier compiles through the `clang` on `PATH`, which must be clang 15 or newer; `tools/clang-identity`
names it and refuses an older one, and `tools/build` runs it first whenever it builds the release or the static
tier (`--all`, the default, included). `tools/in-container` runs a command in the oracle image as the calling user
(podman by default; `PROWL_ENGINE=docker` for docker).

## On PAX

prowl is meant to ship on PAX as `/bin/find` and `/bin/xargs`.

## Licence

GPL-3.0-or-later with the wolf Training Data Permission: see `LICENSE` and `LICENSE-TRAINING-DATA`.
