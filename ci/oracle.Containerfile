# prowl's oracle image: GNU findutils 4.11.0 built from its tarball in Ubuntu 24.04.4, with no network at all.
# Built only by ci/oracle-image, as `build --network none`, from a context ci/oracle-inputs filled and checked:
#   ubuntu-base-24.04.4-base-amd64.tar.gz   Canonical's root filesystem tarball (no registry pull)
#   debs/ and debs.sums                     the package closure ci/oracle-inputs.lock pins (sha512)
#   gnu/                                    findutils' tarball, its signature and GNU's keyring
# Every digest is checked twice inside the build. findutils is configured and made by an unprivileged user at a
# fixed path (the path reaches the binaries' debug information, so their digests depend on it); its logs are
# deleted unread, and nobody reads its source. The build args come from prowl-oracle.toml.
FROM scratch
ADD ubuntu-base-24.04.4-base-amd64.tar.gz /
COPY debs/ /inputs/debs/
COPY debs.sums /inputs/debs.sums
COPY gnu/ /inputs/gnu/
ARG FINDUTILS_SHA256
ARG SIG_SHA256
ARG SIGNING_FINGERPRINT
RUN set -eu; \
    cd /inputs/debs; \
    for pass in 1 2; do sha512sum -c --quiet ../debs.sums; done; \
    dpkg -i ./*.deb > /inputs/dpkg.log 2>&1 || { echo "the package closure did not install"; exit 1; }; \
    dpkg -l | awk '/^ii/ {print $2 "=" $3}' | sort > /opt/image-packages.txt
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
