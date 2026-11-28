#!/usr/bin/env bash
set -euo pipefail

WORKSPACE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${WORKSPACE}/build_check"
OUT_DIR="${WORKSPACE}/src/core/generated_v2"

KRML_BIN="${KRML_BIN:-$(which krml 2>/dev/null || echo "${HOME}/.local/bin/krml")}"
KRML_INCLUDEDIR="$("${KRML_BIN}" -locate-include 2>/dev/null || echo "${HOME}/.local/fstar/fstar/include/krml")"
KRML_LIBDIR="$("${KRML_BIN}" -locate-krmllib 2>/dev/null || echo "${HOME}/.local/fstar/fstar/lib/krml")"

mkdir -p "${BUILD_DIR}"

gcc \
    -I"${WORKSPACE}/include" \
    -I"${OUT_DIR}" \
    -isystem "${KRML_INCLUDEDIR}" \
    -isystem "${KRML_LIBDIR}/dist/minimal" \
    -D_DEFAULT_SOURCE -D_GNU_SOURCE \
    -Wall -Wextra -Werror -pedantic -std=c11 -O2 \
    "${WORKSPACE}/tools/test_differential_v2.c" \
    "${WORKSPACE}/src/core/verified_core_v2.c" \
    "${OUT_DIR}/QuantumFlex_Core_v2.o" \
    -o "${BUILD_DIR}/test_differential_v2"

"${BUILD_DIR}/test_differential_v2"
