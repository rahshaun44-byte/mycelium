#!/usr/bin/env bash
# Build build_check/libquantumflex_core_v2.so from the committed KaRaMeL C sources so that it
# reproduces the pinned SHA-256 in src/core/generated_v2/libquantumflex_core_v2.so.sha256.
#
# The pin (d93ad416..., also bound in the QF-A6 hardware-binding receipt) was produced by
# scripts/verify_formal_core_v2.sh on the Yoga, which passes the source to gcc by its absolute
# path. gcc records that path in the library's symbol table, so the bytes only reproduce when the
# source is compiled from that same path with the same gcc build. This script recreates exactly
# that: it stages the sources at CANONICAL_DIR, checks the toolchain, compiles with the same flags,
# and fails closed unless the result matches the pin. It does not re-run F*/KaRaMeL.
set -euo pipefail

WORKSPACE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_DIR="${WORKSPACE}/src/core/generated_v2"
BUILD_DIR="${WORKSPACE}/build_check"
CANONICAL_DIR="/home/quant/mycelium/src/core/generated_v2"
PINNED_GCC_PKG="15.2.0-16ubuntu1"
KRML_INC="${KRML_INCLUDEDIR:-${WORKSPACE}/third_party/krml/include}"
KRML_MIN="${KRML_MINIMALDIR:-${WORKSPACE}/third_party/krml/dist/minimal}"
PIN="$(tr -d '[:space:]' < "${SRC_DIR}/libquantumflex_core_v2.so.sha256")"

have_pkg="$(dpkg-query -W -f='${Version}' gcc-15 2>/dev/null || echo none)"
echo "[*] gcc: $(gcc --version | head -1) (gcc-15 package: ${have_pkg})"
if [[ "${have_pkg}" != "${PINNED_GCC_PKG}" ]]; then
    echo "[!] TOOLCHAIN_DRIFT: pin was built with gcc-15 ${PINNED_GCC_PKG}, this host has ${have_pkg}." >&2
    echo "    The library cannot reproduce the pin. Re-pin deliberately (and re-issue QF-A6) or use the pinned toolchain." >&2
    exit 3
fi

if [[ "$(cd "${SRC_DIR}" && pwd -P)" != "${CANONICAL_DIR}" ]]; then
    if [[ -d "${CANONICAL_DIR}" ]]; then
        # Another checkout already lives at the canonical path (e.g. the Yoga's main repo).
        # Never overwrite it: use it only if its sources are byte-identical to ours.
        for f in QuantumFlex_Core_v2.c QuantumFlex_Core_v2.h; do
            if ! cmp -s "${SRC_DIR}/${f}" "${CANONICAL_DIR}/${f}"; then
                echo "[!] CANONICAL_PATH_CONFLICT: ${CANONICAL_DIR}/${f} differs from ${SRC_DIR}/${f}; refusing to overwrite." >&2
                exit 5
            fi
        done
    else
        mkdir -p "${CANONICAL_DIR}"
        cp "${SRC_DIR}/QuantumFlex_Core_v2.c" "${SRC_DIR}/QuantumFlex_Core_v2.h" "${CANONICAL_DIR}/"
    fi
fi

TMP="$(mktemp -d)"; trap 'rm -rf "${TMP}"' EXIT
mkdir -p "${BUILD_DIR}"
gcc -c -fPIC \
    -I"${CANONICAL_DIR}" \
    -isystem "${KRML_INC}" \
    -isystem "${KRML_MIN}" \
    -D_DEFAULT_SOURCE -D_GNU_SOURCE \
    -Wall -Wextra -Werror -pedantic -std=c11 \
    "${CANONICAL_DIR}/QuantumFlex_Core_v2.c" \
    -o "${TMP}/QuantumFlex_Core_v2.o"
gcc -shared -fPIC -Wl,-z,relro,-z,now "${TMP}/QuantumFlex_Core_v2.o" -o "${TMP}/libquantumflex_core_v2.so"

GOT="$(sha256sum "${TMP}/libquantumflex_core_v2.so" | awk '{print $1}')"
if [[ "${GOT}" != "${PIN}" ]]; then
    echo "[!] FAIL_CLOSED_HASH_MISMATCH: built ${GOT} != pinned ${PIN}" >&2
    exit 4
fi
install -m 0700 "${TMP}/libquantumflex_core_v2.so" "${BUILD_DIR}/libquantumflex_core_v2.so.new"
mv -f "${BUILD_DIR}/libquantumflex_core_v2.so.new" "${BUILD_DIR}/libquantumflex_core_v2.so"
echo "[+] Reproduced pinned library ${PIN}"
