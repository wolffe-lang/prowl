# Carried from wolffe-lang/molt 81fa259f tools/lib-fetch.sh; own code.
# lib-fetch.sh — sourced; the toolchain's downloads.
#
# fetch_url URL OUT downloads URL to OUT. It retries through an error of any
# kind (GitHub has answered a release download with HTTP 618, which curl's
# --retry alone does not count as transient) and is bounded in time. A
# download that fails for good prints `FETCH-FAILURE <url> curl-exit=<n>` on
# stderr and returns 2. The archive is still accepted only on its pinned
# sha256, so a retried download is never trusted for being retried.
# $FETCH_RETRY_DELAY is the seconds between retries (default 5).

# fetch_url_argv URL OUT: the command, one word a line, so a row reads what runs.
fetch_url_argv() {
    printf '%s\n' curl -fsSL --retry 3 --retry-all-errors --retry-delay "${FETCH_RETRY_DELAY:-5}" \
        --connect-timeout 30 --max-time 600 -o "$2" "$1"
}

fetch_url() {
    _fu_rc=0
    # shellcheck disable=SC2046
    set -- "$1" "$2" $(fetch_url_argv "$1" "$2")
    _fu_url=$1
    shift 2
    "$@" || _fu_rc=$?
    if [ "$_fu_rc" -ne 0 ]; then
        echo "FETCH-FAILURE $_fu_url curl-exit=$_fu_rc" >&2
        return 2
    fi
}
