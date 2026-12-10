# Changelog

## Unreleased — 0.1.0

- The scaffold: the pinned toolchain (wolf 0.2.45, lupin 0.1.63, wolf-std 20e8daba) and oracle (GNU findutils
  4.11.0), the offline oracle image's recipe and its fetch ladder, the seeded tree builder, the byte harness, and
  CI. `find` and `xargs` answer `--help` and `--version`; neither does anything else yet.
- The oracle image's package closure, locked from Ubuntu's signed indexes (77 packages), installed by apt from a
  local repository with no network. The inputs ladder asks the archive's pool first, treats a missing file as no
  failure, and asks a failing source last instead of dropping it.
- The oracle pinned: GNU find's and xargs's digests and the C library's own first line, measured from two builds of
  the image with no network and no layer cache, which agree.
- `tools/mktree` names no two entries alike: the default wide tree (1,000,000 files) could not be built, because a
  random stem ending in a hex digit ran into the index after it (#2). The breadth, large and wide trees' digests
  change with it.
