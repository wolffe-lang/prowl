# prowl oracle inputs

This branch holds unmodified third-party releases that prowl's oracle image is built from. They are kept here as
build inputs because they have no other durable source. They are not part of prowl and are not covered by prowl's
licence: each file keeps its own licence and terms.

| File | Bytes | SHA-256 | What it is |
|---|---|---|---|
| `ubuntu-base-24.04.4-base-amd64.tar.gz` | 29989394 | `c1e67ef7b17a6300e136118bd1dc04725009cb376c1aad10abcf8cd453628d58` | Canonical's Ubuntu 24.04.4 base root filesystem, published at `https://cdimage.ubuntu.com/ubuntu-base/releases/24.04.4/release/` |
| `findutils-4.11.0.tar.xz` | 2451424 | `bfd19cb06cc71f3352d567e90284d8cdac02ac89774bbeadf0b533b0c11432fd` | GNU findutils 4.11.0, published at `https://ftp.gnu.org/gnu/findutils/` |
| `findutils-4.11.0.tar.xz.sig` | 833 | `532caaa3173e1bd500db929cd7bc1c9a8769e4607d97a754d57c274fc00f7c5c` | its detached signature, by the key `0CF4E8D871593224842832B888DD9E08C5DDACB9` |
| `gnu-keyring.gpg` | 3894664 | `4ca09b53f83528ed6b73d2e212f03f659fedc7e16da6369f0ae7b6da5c0acf82` | GNU's keyring, `https://ftp.gnu.org/gnu/gnu-keyring.gpg`, as GNU's mirrors served it on 2026-12-10; GNU replaces that file from time to time, so this copy is kept with the signature it checks |

On prowl's trunk, `ci/oracle-inputs` asks this branch first for these four files, and accepts a file only at
the size and digest pinned in `ci/oracle-inputs.lock` and `prowl-oracle.toml`, whoever serves it. The image build
checks the signature at the signer's fingerprint.

The Ubuntu packages the image installs are not kept here. Each has three sources of its own: the archive's pool,
Launchpad's librarian and the archive's snapshot. Each is held to a size and digest read from an index whose
signature was verified with the archive key that the base tarball carries.
