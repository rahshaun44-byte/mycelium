import tempfile
from pathlib import Path
from scripts.qf_client_lead_generator import generate_lead_package


def test_lead_generator_produces_teaser_and_email():
    with tempfile.TemporaryDirectory() as tmp_src, tempfile.TemporaryDirectory() as tmp_out:
        src = Path(tmp_src)
        out = Path(tmp_out)

        (src / "app.py").write_text(
            """
import rsa
import hashlib

key = rsa.generate_private_key()
h = hashlib.sha256()
"""
        )

        res = generate_lead_package(
            target_dir=src,
            client_name="Acme Corp",
            recipient_name="Jane Doe",
            out_dir=out,
        )

        assert res["client"] == "Acme Corp"
        assert int(res["vulnerable_count"]) >= 1

        teaser_path = Path(res["teaser_path"])
        email_path = Path(res["email_path"])

        assert teaser_path.is_file()
        assert email_path.is_file()

        teaser_text = teaser_path.read_text()
        email_text = email_path.read_text()

        assert "Jane Doe" in teaser_text
        assert "Acme Corp" in teaser_text
        assert "https://buy.stripe.com" in email_text
        assert "Rocky" in email_text
