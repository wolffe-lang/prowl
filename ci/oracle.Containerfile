# prowl's oracle image: GNU findutils 4.11.0 built from its tarball in Ubuntu 24.04.4, with no network at all.
# Built only by ci/oracle-image, as `build --network none`, from a context ci/oracle-inputs filled and checked:
#   ubuntu-base-24.04.4-base-amd64.tar.gz   Canonical's root filesystem tarball (no registry pull)
#   repo/ and repo.sums                     a local package repository: Packages is ci/oracle-inputs.packages (the
#                                           closure's stanzas as Ubuntu's signed indexes give them), each package at
#                                           its pool path, their sha512 from the lock's deb lines
#   gnu/                                    findutils' tarball, its signature and GNU's keyring
# Every digest is checked twice inside the build. apt installs the lock's want list from the local repository and
# nothing else (no other source list is read), so apt itself orders the install and checks the closure
# ci/oracle-lock resolved, and names any package it lacks; then every locked version must be the installed one.
# findutils is configured and made by an unprivileged user at a fixed path (the path reaches the binaries' debug
# information, so their digests depend on it); its logs are deleted unread, and nobody reads its source. The
# build args come from prowl-oracle.toml and the lock.
FROM scratch
ADD ubuntu-base-24.04.4-base-amd64.tar.gz /
COPY repo/ /inputs/repo/
COPY repo.sums /inputs/repo.sums
COPY gnu/ /inputs/gnu/
ARG FINDUTILS_SHA256
ARG SIG_SHA256
ARG SIGNING_FINGERPRINT
ARG PACKAGES_SHA256
ARG WANT
RUN set -eu; \
    cd /inputs/repo; \
    for pass in 1 2; do \
        sha512sum -c --quiet ../repo.sums; \
        echo "$PACKAGES_SHA256  Packages" | sha256sum -c --quiet -; \
    done; \
    echo 'deb [trusted=yes] file:/inputs/repo ./' > /inputs/local.list; \
    mkdir /inputs/no-parts; \
    set -- -o Dir::Etc::SourceList=/inputs/local.list -o Dir::Etc::SourceParts=/inputs/no-parts -o Acquire::AllowInsecureRepositories=true; \
    { apt-get "$@" update && DEBIAN_FRONTEND=noninteractive apt-get "$@" install -y --no-install-recommends $WANT; } \
        > /inputs/apt.log 2>&1 || { tail -n 40 /inputs/apt.log; echo "the closure did not install from the local repository (the tail of the install log is above)"; exit 1; }; \
    awk '/^Package:/ {p = $2} /^Version:/ {print p "=" $2}' Packages | sort > /inputs/locked.txt; \
    dpkg-query -W -f '${Package}=${Version}\n' $(cut -d= -f1 /inputs/locked.txt) | sort > /inputs/installed.txt; \
    cmp -s /inputs/locked.txt /inputs/installed.txt \
        || { diff /inputs/locked.txt /inputs/installed.txt; echo "the installed versions are not the locked ones"; exit 1; }; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/cache/apt/archives/*.deb; \
    dpkg-query -W -f '${db:Status-Abbrev} ${Package}=${Version}\n' | awk '$1 == "ii" {print $2}' | sort > /opt/image-packages.txt
RUN set -eu; \
    cd /inputs/gnu; \
    for pass in 1 2; do \
        echo "$FINDUTILS_SHA256  findutils-4.11.0.tar.xz" | sha256sum -c --quiet -; \
        echo "$SIG_SHA256  findutils-4.11.0.tar.xz.sig" | sha256sum -c --quiet -; \
    done; \
    gpgv --status-fd 1 --keyring ./gnu-keyring.gpg findutils-4.11.0.tar.xz.sig findutils-4.11.0.tar.xz 2>/dev/null \
        | grep -q "^\[GNUPG:\] VALIDSIG $SIGNING_FINGERPRINT "; \
    mkdir -p /opt/gnu-build /opt/gnu/bin; \
    chown 65534:65534 /opt/gnu-build; \
    setpriv --reuid=65534 --regid=65534 --clear-groups sh -c '\
        cd /opt/gnu-build && tar -xJf /inputs/gnu/findutils-4.11.0.tar.xz && cd findutils-4.11.0 && \
        ./configure > ../configure.log 2>&1 && make -j"$(nproc)" > ../make.log 2>&1' \
        || { echo "findutils did not configure or build (its logs are not read)"; exit 1; }; \
    install -m 0755 /opt/gnu-build/findutils-4.11.0/find/find /opt/gnu/bin/find; \
    install -m 0755 /opt/gnu-build/findutils-4.11.0/xargs/xargs /opt/gnu/bin/xargs; \
    rm -rf /opt/gnu-build /inputs
ENV LC_ALL=C TZ=UTC SHELL=/bin/sh
WORKDIR /work
