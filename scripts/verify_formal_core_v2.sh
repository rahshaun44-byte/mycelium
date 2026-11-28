#!/usr/bin/env bash
# ==============================================================================
# QuantumFlex Formal Verification Runner v2 (M2–M5 Strengthened Invariant Gate)
# 1. Verifies formal/QuantumFlex_Core_v2.fst via F* 2026.09 + Z3 (0 warnings, 0 admits)
# 2. Extracts C11 source via KaRaMeL into src/core/generated_v2/
# 3. Compiles object, shared library (libquantumflex_core_v2.so), and SHA-256 pin
#    under strict C11 flags (-Wall -Wextra -Werror -pedantic -std=c11)
# 4. Executes 260,600+ M2–M4 invariant, auth, anti-replay & multi-step trace checks
# Preserves A5-sealed formal/QuantumFlex_Core.fst (v1) untouched.
# ==============================================================================
set -euo pipefail

WORKSPACE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_FST="${WORKSPACE}/formal/QuantumFlex_Core_v2.fst"
OUT_DIR="${WORKSPACE}/src/core/generated_v2"
BUILD_DIR="${WORKSPACE}/build_check"

FSTAR_BIN="${FSTAR_BIN:-$(which fstar.exe 2>/dev/null || echo "${HOME}/.local/bin/fstar.exe")}"
KRML_BIN="${KRML_BIN:-$(which krml 2>/dev/null || echo "${HOME}/.local/bin/krml")}"
KRML_INCLUDEDIR="$("${KRML_BIN}" -locate-include 2>/dev/null || echo "${HOME}/.local/fstar/fstar/include/krml")"
KRML_LIBDIR="$("${KRML_BIN}" -locate-krmllib 2>/dev/null || echo "${HOME}/.local/fstar/fstar/lib/krml")"

echo "================================================================================"
echo "QUANTUMFLEX CORE v2 (M2–M5): STRENGTHENED FORMAL VERIFICATION & C11 EXTRACTION"
echo "Target: ${TARGET_FST}"
echo "================================================================================"

mkdir -p "${OUT_DIR}" "${BUILD_DIR}"

echo "[*] Step 1/4: Discharging M2–M4 strengthened formal theorems via F* + Z3..."
OUTPUT=$("${FSTAR_BIN}" -c --odir "${OUT_DIR}" "${TARGET_FST}" 2>&1)
printf '%s\n' "${OUTPUT}" | sed 's/^/    /'
if ! printf '%s\n' "${OUTPUT}" | grep -q "All verification conditions discharged successfully"; then
    echo "[!] FAIL-CLOSED: F* did not confirm complete proof discharge." >&2
    exit 2
fi

echo "[*] Step 2/4: Extracting KaRaMeL intermediate representation & translating to C11..."
"${FSTAR_BIN}" --codegen krml --extract QuantumFlex_Core_v2 --odir "${OUT_DIR}" "${TARGET_FST}" >/dev/null
"${KRML_BIN}" \
    -skip-compilation \
    -tmpdir "${OUT_DIR}" \
    -no-prefix QuantumFlex_Core_v2 \
    -bundle 'QuantumFlex_Core_v2=*' \
    -drop FStar \
    "${OUT_DIR}/QuantumFlex_Core_v2.krml" 2>&1 | sed 's/^/    /'
rm -f "${OUT_DIR}"/*.checked "${OUT_DIR}"/*.krml

echo "[*] Step 3/4: Strict C11 compilation & shared library provenance pin (-Wall -Wextra -Werror -pedantic -std=c11)..."
gcc -c -fPIC \
    -I"${OUT_DIR}" \
    -isystem "${KRML_INCLUDEDIR}" \
    -isystem "${KRML_LIBDIR}/dist/minimal" \
    -D_DEFAULT_SOURCE \
    -D_GNU_SOURCE \
    -Wall -Wextra -Werror -pedantic -std=c11 \
    "${OUT_DIR}/QuantumFlex_Core_v2.c" \
    -o "${OUT_DIR}/QuantumFlex_Core_v2.o"

gcc -shared -fPIC \
    -Wl,-z,relro,-z,now \
    "${OUT_DIR}/QuantumFlex_Core_v2.o" \
    -o "${BUILD_DIR}/libquantumflex_core_v2.so"

sha256sum "${BUILD_DIR}/libquantumflex_core_v2.so" | awk '{print $1}' > "${OUT_DIR}/libquantumflex_core_v2.so.sha256"

gcc \
    -I"${OUT_DIR}" \
    -isystem "${KRML_INCLUDEDIR}" \
    -isystem "${KRML_LIBDIR}/dist/minimal" \
    -D_DEFAULT_SOURCE \
    -D_GNU_SOURCE \
    -Wall -Wextra -Werror -pedantic -std=c11 \
    "${WORKSPACE}/tools/test_verified_core_v2.c" \
    "${OUT_DIR}/QuantumFlex_Core_v2.o" \
    -o "${BUILD_DIR}/test_verified_core_v2"

echo "[*] Step 4/4: Running M2–M4 Extracted C11 Invariant, Auth, Anti-Replay & Trace Suite..."
"${BUILD_DIR}/test_verified_core_v2" | sed 's/^/    /'

echo "================================================================================"
echo "[SUCCESS] QUANTUMFLEX CORE v2 (M2–M5): ALL STRENGTHENED PROOFS & C11 VECTORS PASS"
echo "          Shared Library: ${BUILD_DIR}/libquantumflex_core_v2.so"
echo "          Pinned SHA-256: $(cat "${OUT_DIR}/libquantumflex_core_v2.so.sha256")"
echo "================================================================================"
