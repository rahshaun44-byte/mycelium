"""Client for the C++ evidence engine's IPC socket (mTLS TLS 1.3 + Ed25519 challenge auth).

One request line per connection, as the engine serves them (src/core/ipc_server.cpp).
Configuration (environment, with the Yoga's defaults):
  QF_ENGINE_HOST=127.0.0.1  QF_ENGINE_PORT=9444
  QF_ENGINE_CERT / QF_ENGINE_KEY / QF_ENGINE_CA   (default ~/.local/share/quantum-flex-mycelium/mtls/client.crt, client.key, ca.crt)
  QF_IPC_SIGNING_KEY  (default ~/quantum-flex/keys/ed25519_private.pem)   QF_IPC_CLIENT_ID=qfx-yoga-local
Authentication failures surface as ConnectionError (an OSError), so callers treat them like an
unreachable engine rather than crashing.
"""

from __future__ import annotations

import importlib.util
import os
import socket
import ssl
from pathlib import Path
from typing import Callable, Mapping

_REPO = Path(__file__).resolve().parent.parent


def _load_auth():
    spec = importlib.util.spec_from_file_location("qf_ipc_auth", _REPO / "scripts" / "qf_ipc_auth.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_engine_sender(env: Mapping[str, str] | None = None) -> Callable[[str], str]:
    env = os.environ if env is None else env
    home = Path.home()
    mtls = home / ".local/share/quantum-flex-mycelium/mtls"
    host = env.get("QF_ENGINE_HOST", "127.0.0.1")
    port = int(env.get("QF_ENGINE_PORT", "9444"))
    cert = env.get("QF_ENGINE_CERT", str(mtls / "client.crt"))
    key = env.get("QF_ENGINE_KEY", str(mtls / "client.key"))
    ca = env.get("QF_ENGINE_CA", str(mtls / "ca.crt"))
    signing_key = env.get("QF_IPC_SIGNING_KEY", str(home / "quantum-flex/keys/ed25519_private.pem"))
    client_id = env.get("QF_IPC_CLIENT_ID", "qfx-yoga-local")
    auth = _load_auth()

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(cafile=ca)
    ctx.load_cert_chain(certfile=cert, keyfile=key)

    def send(line: str, timeout: float = 10.0) -> str:
        if "\n" in line or "\r" in line:
            raise ValueError("engine request must be a single line")
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as tls:
                tls.settimeout(timeout)
                try:
                    auth.authenticate(tls, signing_key, client_id)
                except auth.AuthenticationError as e:
                    raise ConnectionError(f"engine IPC authentication failed: {e}") from e
                tls.sendall(line.encode("utf-8"))
                buf = bytearray()
                while b"\n" not in buf and len(buf) < 8192:
                    chunk = tls.recv(1024)
                    if not chunk:
                        break
                    buf.extend(chunk)
        return buf.decode("utf-8", errors="replace").strip()

    return send
