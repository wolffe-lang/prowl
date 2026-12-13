#!/bin/sh
# Pack the evidence roots that exist, even if an earlier test failed.
# The upload action sees only the archive name, never the fixture filenames.
set -eu
archive=$1
source_dir=$2
shift 2

rm -f -- "$archive"
for root do
    shift
    if [ -d "$source_dir/$root" ]; then
        set -- "$@" "$root"
    fi
done
if [ "$#" -eq 0 ]; then
    printf '%s\n' 'No evidence directories to archive.'
    exit 0
fi

# Do not expose a partial archive if tar fails. On macOS do not synthesize
# AppleDouble members alongside the actual test files.
stage=$(mktemp "$archive.XXXXXX")
trap 'rm -f -- "$stage"' 0
trap 'exit 1' HUP INT TERM
COPYFILE_DISABLE=1 tar -czf "$stage" -C "$source_dir" -- "$@"
mv -f -- "$stage" "$archive"
