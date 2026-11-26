import tempfile
from pathlib import Path
import json

from scripts.qf_pqc_readiness_sprint import (
    scan_directory_for_crypto,
    build_cbom_and_report,
)


def test_pqc_readiness_scanner_finds_vulnerable_and_compliant():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        # Create a sample source file with classical and PQC crypto
        sample_file = tmp_path / "crypto_module.py"
        sample_file.write_text(
            """
import rsa
from cryptography.hazmat.primitives.asymmetric import ec
import hashlib

# Vulnerable
key = rsa.generate_private_key()
curve = ec.SECP256R1()

# Compliant PQC & Hashes
kem = "ML-KEM-768"
sig = "ML-DSA-65"
h = hashlib.sha256()
aes = "AES-256-GCM"
"""
        )

        findings = scan_directory_for_crypto(tmp_path)
        algs = {f.algorithm for f in findings}
        assert "RSA" in algs
        assert "ECDSA" in algs
        assert "ML-KEM" in algs
        assert "ML-DSA" in algs
        assert "SHA-256" in algs
        assert "AES-256" in algs


def test_build_cbom_and_report_generates_valid_deliverables():
    with tempfile.TemporaryDirectory() as tmp_src, tempfile.TemporaryDirectory() as tmp_out:
        src_path = Path(tmp_src)
        out_path = Path(tmp_out)

        (src_path / "test.cpp").write_text(
            """
#include <openssl/evp.h>
void setup() {
    EVP_PKEY *k = EVP_PKEY_new();
    // PQC ML-KEM
    const char *kem = "ML-KEM-768";
    const char *cipher = "AES-256-GCM";
}
"""
        )

        cbom_file, report_file = build_cbom_and_report(
            target_dir=src_path,
            project_name="Unit Test Target",
            output_dir=out_path,
        )

        assert cbom_file.exists()
        assert report_file.exists()

        data = json.loads(cbom_file.read_text())
        assert data["bomFormat"] == "CycloneDX-CBOM"
        assert data["metadata"]["component"]["name"] == "Unit Test Target"
        assert len(data["cryptoProperties"]) >= 2

        report_text = report_file.read_text()
        assert "Unit Test Target" in report_text
        assert "NIST FIPS 203" in report_text
