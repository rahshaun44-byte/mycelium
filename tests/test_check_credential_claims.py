import subprocess, sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_credential_claims.py"


def run(tmp_path, text):
    f = tmp_path / "doc.md"
    f.write_text(text)
    return subprocess.run([sys.executable, str(SCRIPT), str(f)], capture_output=True, text=True)


def test_blocks_the_original_claim(tmp_path):
    r = run(tmp_path, "**Lead Researcher:** R. Chambers | Associate of ISC2, CEH\n")
    assert r.returncode == 1 and "BLOCKED" in r.stdout


def test_blocks_other_certs(tmp_path):
    for claim in ["CISSP holder", "CompTIA Security+ certified", "Certified Ethical Hacker", "OSCP"]:
        assert run(tmp_path, claim + "\n").returncode == 1, claim


def test_clean_text_passes(tmp_path):
    assert run(tmp_path, "Built a home lab with 20+ services; B.S. CS expected 2027.\n").returncode == 0


def test_no_false_positive_on_words(tmp_path):
    assert run(tmp_path, "checkout, cehck typo, Seceh, ceiling\n").returncode == 0


def test_marker_allows_describing_a_requirement(tmp_path):
    text = "Job posting asks for CompTIA A+ (requirement, not held) qf-allow-credential-mention\n"
    assert run(tmp_path, text).returncode == 0


def test_agency_cisa_is_not_a_claim(tmp_path):
    assert run(tmp_path, "G7 / CISA PQC Joint Guidance\n").returncode == 0


def test_binary_files_are_skipped(tmp_path):
    f = tmp_path / "img.png"
    f.write_bytes(b"\x89PNG\x00\x00CEH\x00")
    r = subprocess.run([sys.executable, str(SCRIPT), str(f)], capture_output=True, text=True)
    assert r.returncode == 0
