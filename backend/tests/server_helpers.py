"""A local HTTP(S) server for connector tests.

Deliberately a real socket rather than a mocked transport: the properties under
test are "does the request actually go where the guard said" and "does TLS verify
against the *name* while the socket is pinned to an address", and a mock proves
neither. Requests are recorded so a test can assert what was sent — headers,
body and which path.
"""

from __future__ import annotations

import ipaddress
import json
import ssl
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


class RecordedRequest:
    def __init__(self, method: str, path: str, headers: dict[str, str], body: bytes) -> None:
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    def json(self) -> Any:
        return json.loads(self.body or b"null")


Reply = Callable[[RecordedRequest], tuple[int, bytes, dict[str, str]]]


def json_reply(
    payload: Any, status: int = 200, headers: dict[str, str] | None = None
) -> tuple[int, bytes, dict[str, str]]:
    merged = {"content-type": "application/json"}
    merged.update(headers or {})
    return status, json.dumps(payload).encode(), merged


class LocalServer:
    """A tiny HTTP server whose replies a test controls."""

    def __init__(self, reply: Reply, *, tls: ssl.SSLContext | None = None) -> None:
        self.requests: list[RecordedRequest] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _handle(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                recorded = RecordedRequest(
                    self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body
                )
                outer.requests.append(recorded)
                status, payload, headers = reply(recorded)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = do_PUT = do_PATCH = _handle

            def log_message(self, *_args: Any) -> None:
                return  # keep the test output readable

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if tls is not None:
            self._httpd.socket = tls.wrap_socket(self._httpd.socket, server_side=True)
        self.port = self._httpd.server_address[1]
        self.scheme = "https" if tls is not None else "http"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}"

    @property
    def localhost_url(self) -> str:
        """The same server, addressed by name — needed for the TLS test."""
        return f"{self.scheme}://localhost:{self.port}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def self_signed_context(directory: Path) -> tuple[ssl.SSLContext, Path]:
    """A TLS server context whose certificate names **only** ``localhost``.

    The absence of an ``IP:127.0.0.1`` SAN is the point: if the connector let the
    HTTP client verify against the pinned address instead of the name, this
    certificate would fail. Verification passing therefore proves the name was
    presented in SNI and in the certificate check.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / "cert.pem"
    key_path = directory / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return context, cert_path


def temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="tracelab-tls-"))


__all__ = ["LocalServer", "RecordedRequest", "json_reply", "self_signed_context", "temp_dir"]

# Keep the import used so a linter does not guess: the address family is asserted
# by the caller when it checks the pinned connection.
_ = ipaddress
