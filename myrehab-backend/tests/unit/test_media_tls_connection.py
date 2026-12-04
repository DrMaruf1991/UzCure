"""Actual TLS handshake verifies hostname while connecting the checked address."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ssl
import tempfile
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.features.plan_generation.infrastructure import media_ingestion as media


def test_pinned_https_connection_performs_a_verified_hostname_handshake(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "video.example")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("video.example")]), critical=False)
            .sign(key, hashes.SHA256()))
    with tempfile.TemporaryDirectory(prefix="uzcure-media-tls-") as folder:
        cert_path, key_path = Path(folder) / "cert.pem", Path(folder) / "key.pem"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass
            def do_GET(self):
                seen.append(self.headers.get("Host"))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert_path, key_path)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original_connect = media.socket.create_connection
        original_context = ssl.create_default_context
        addresses = []
        def connect(address, timeout=None, source_address=None):
            addresses.append(address)
            assert address == ("8.8.8.8", 443)
            return original_connect(("127.0.0.1", server.server_port), timeout, source_address)
        monkeypatch.setattr(media.socket, "create_connection", connect)
        monkeypatch.setattr(media.ssl, "create_default_context", lambda: original_context(cafile=str(cert_path)))
        connection = media._connection("video.example", "8.8.8.8", 2)
        try:
            connection.request("GET", "/")
            assert connection.getresponse().read() == b"ok"
            assert addresses == [("8.8.8.8", 443)]
            assert seen == ["video.example"]
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
