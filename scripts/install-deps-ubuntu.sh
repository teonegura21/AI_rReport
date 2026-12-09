#!/usr/bin/env bash
# Install the build dependencies of Alfred's native layer (native/) on Ubuntu
# 24.04: developer machines, CI, and the box.
#
# This file is the single source of truth for the apt package list: the README
# and the CI workflow both call it. Libraries that are not packaged here
# (jsoncons, BLAKE3) are fetched at pinned versions by CMake
# (native/cmake/RrDependencies.cmake), and so is any packaged one that is
# missing (utf8proc, from its git tag).
#
# Usage: sudo scripts/install-deps-ubuntu.sh [--with-clang] [--minimal]
#   --with-clang  also install Clang 20 + clang-tidy/clang-format 20
#                 (the sanitizer, fuzzing and clang-tidy builds need them)
#   --minimal     only the system-only library (OpenSSL) and the toolchain;
#                 everything else is fetched (CI's ci-fetch job)
set -euo pipefail

with_clang=0
minimal=0
for arg in "$@"; do
    case "$arg" in
        --with-clang) with_clang=1 ;;
        --minimal) minimal=1 ;;
        *) echo "unknown argument: $arg" >&2; exit 2 ;;
    esac
done

packages=(
    build-essential cmake ninja-build pkg-config git ca-certificates
    libssl-dev
)

if [[ $minimal -eq 0 ]]; then
    packages+=(nlohmann-json3-dev libutf8proc-dev libgtest-dev libgmock-dev)
fi

if [[ $with_clang -eq 1 ]]; then
    packages+=(clang-20 clang-tidy-20 clang-format-20 libclang-rt-20-dev lld-20)
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends "${packages[@]}"
echo "Installed: ${packages[*]}"
