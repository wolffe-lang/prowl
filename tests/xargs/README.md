# The ordered xargs oracle transport

The active command is sequential first light, not the complete option surface. The transport and
native witness are checked independently before the verified GNU corpus is replayed on both compiler
tiers. `-I` and `-L` observations remain explicit later-stage rows, not candidate passes.

## Committed observation

`gnu-record.jsonl` is the byte-identical GNU 4.11.0 result with one provenance header and 1,194
observations. SHA-256: `7d9be918441ed6d3f4a7d4675b01cd19092322bd2f7e426b4f6ede3ab485bcec`.
Source commit: `3685ca25e1ea24b8a905bc1777443e1f51edd6ee`. Recorded UTC:
`2026-12-12T22:37:05.100359+00:00`. The header records immutable image, binary, libc, helper,
transport, environment and case identities. All nine source inputs matched, all five observation
phases ended with status zero, and every row was checked against returned raw streams and framed
child vectors. The record is not candidate output and must never be refreshed from prowl.

`x-line-posix2024`, using `-L1` and `a b\nc d\n`, records exactly these child vectors in order:
`["./xprobe", "ok", "a", "b"]`, `["./xprobe", "ok", "c", "d"]`. GNU splits each logical line into
words, not one whole-line argument. The `-L` and `-I` rows belong to a later implementation stage.
This is behavioral evidence, not a performance result; no peak-RSS measurement was returned.

## Inputs and comparison

`cases.jsonl` has 24 hand inputs and 1,170 generated inputs. Regenerate with
`python3 -I tools/xargs-oracle.py generate`; `generate --check` refuses stale generation.
The generated alphabet, in order, is `a`, space, tab, newline, apostrophe, double quote, backslash,
and NUL. All strings of length zero through three are tested in default and NUL modes with `-n2`.
The hand inputs include argument counting, byte limits, EOF markers, replacement, the 2024 POSIX
`-L` wording, child stdin, both streams and child exit statuses.

A row contains the name, the arguments following argv[0], and stdin as lowercase hexadecimal bytes.
Arguments are UTF-8 text or an object with a `hex` field. Initial arguments cannot contain NUL.
The harness runs a direct argument vector, never a shell, with fixed `SHELL=/bin/sh`, C locale,
controlled PATH and fresh scratch home/tmp directories. The environment is recorded in the header;
it does not inherit the caller's shell variables. Relative environment paths keep its byte length
independent of a runner's workspace path.

`tests/helpers/xprobe.c` is a small test-only witness. Before its action it appends one binary frame:

- eight bytes `XARGV1` followed by two zero bytes;
- invocation index and argc as big-endian unsigned 32-bit values;
- for every argument, including argv[0], a big-endian unsigned 32-bit length followed by those bytes.

Empty arguments, duplicate arguments, newlines and non-UTF-8 bytes are unambiguous. Indices start at
zero. Malformed, truncated or out-of-order frames fail. This protocol is sequential only: it is not
a concurrent append protocol. The helper can return a specified status, emit fixed stdout/stderr,
check stdin EOF, or disable core dumps and terminate itself with SIGTERM. It never sends a signal
to another process. Its all-byte and append tests run independently of any xargs parser.

Comparison preserves the order and multiplicity of commands, arguments and stdout bytes. Status
and raw stderr are exact too. Stderr additionally carries an ordered list of diagnostic classes
and the exact segment bytes, retaining the operand and number, rather than accepting any text in
the same class. Unknown diagnostic segments refuse observation/replay. No host normalization has
been introduced: a future host-dependent message needs a named rule and an observed witness first.
The witness's fixed stderr is distinguished from xargs diagnostics. Trace text is not used as argv.

## Observation and replay

Inside the pinned oracle image, after building and testing the witness:

```
sh tools/build-xprobe
python3 -I ci/xargs-oracle-test.py --helper target/helpers/xprobe
python3 -I tools/xargs-oracle.py record --helper target/helpers/xprobe \
  --commit FULL_SOURCE_COMMIT --out target/xargs/gnu-record.jsonl
```

`PROWL_IN_CONTAINER=1` and an immutable `PROWL_IMAGE` id are required. The recorder verifies the
GNU binary digest, version and loaded libc identity against `prowl-oracle.toml` before observing a
row. It never reads GNU source. The header includes the source commit, UTC time, image, binary and
runtime identities, witness source/binary digests, transport/normalizer digest, environment and case
corpus digest. Each row includes its own case digest. Publication is atomic after every row validates.
A failed observation keeps raw evidence but does not replace a valid table with a partial one.

After the real table is available, replay is explicitly invoked as:

```
python3 -I tools/xargs-oracle.py replay --helper target/helpers/xprobe \
  --table PATH_TO_GNU_TABLE --bin-root target
```

This runs **both** `target/native/xargs` and `target/release/xargs`. A missing executable/table,
zero cases, stale input/helper/normalizer, duplicate JSON field, missing/extra/misordered row,
malformed result or different oracle identity refuses the replay. All four comparisons must hold.
There is no empty-table success and no fallback to find's sorted-record replay.
Raw stdout, stderr, argument logs and differences stay under `target/xargs/`; both hosted jobs retain
that directory. Changing the comparator or helper invalidates old observations.

## Active checks

The planner job runs `ci/xargs-oracle-test.py`, the generated-input check and memory-bound controls.
Linux and macOS run `sh tools/check-xargs`: it builds the witness, runs independent core/native-helper
controls and a positive direct-execution fixture on both compiled paths, then replays 1,192 first-light
GNU cases per tier. The two later-option rows print their unmeasured reason. The full 1,194-row X1
entry point above still requires the later options; it is not the first-light gate.

`ci/xargs-supplemental.py` additionally checks 41 recorded option/stream boundaries. Its GNU table
has SHA-256 `bb1fb5be5ff287bb2f422caee8e1a1398340037aa97c7154c39ec42c83617e7f` and 42 lines, with
source `f156d8ef08fb7850e2909cb90ac521d6b29ce3ae`. All five capture phases ended 0; every raw stream,
vector and provenance field was verified. The frozen generator is `ci/xargs-supplemental-cases.py`.
There are 39 portable equality rows per tier. Non-UTF-8 execution and a huge `-s` request are separate
named dependency witnesses: their exact refusals, zero invalid-batch calls and prior completed calls
are checked, but GNU equality is explicitly NOT MEASURED. A Linux host-limit number is never copied
into a Mac golden or into production. GNU accepts huge `-n` counts without the predicted overflow
failure and `-x` alone still size-splits; these observed outcomes, not the initial assumptions, are
the regression answers.

Contract integration includes mixed child-failure precedence, named byte refusals and utility lookup;
end-to-end rows consume actual find `-print0` output over unusual UTF-8 names. Hosted memory leaves
check both tiers separately; the README describes their Linux cap and finite-input Mac mechanism.

The core controls cover argument order/position, command boundaries, duplicates, stream order,
status/signal distinction, frame corruption, stale records, diagnostic operands, and deliberately
wrong measurements. Measurement controls validate arithmetic only; no speed or memory claim about
xargs follows from them. Workflow controls ensure neither operating-system leg drops the transport,
neither compiler tier is omitted, and the local gate contains the new leaf.
