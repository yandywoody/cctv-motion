"""HTTPS certificate helper.

If config.json sets "https": true and gives no "ssl_cert"/"ssl_key", a self-signed
certificate is created once in data/certs/ for localhost, this computer's name,
and all of its current IP addresses. Delete data/certs/ to regenerate it
(e.g. after the server's IP address changes).
"""
import datetime
import ipaddress
import logging
import socket
from pathlib import Path

from . import db

log = logging.getLogger("certs")
CERT_DIR = db.DATA_DIR / "certs"


def _local_ips():
    ips = {"127.0.0.1"}
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # IP of the interface used for outbound traffic (no packet is actually sent)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ips)


def ensure_certificate(cert_path=None, key_path=None):
    if cert_path and key_path:
        cert, key = Path(cert_path), Path(key_path)
        if not cert.exists() or not key.exists():
            raise FileNotFoundError(f"ssl_cert / ssl_key not found: {cert} , {key}")
        return cert, key

    cert, key = CERT_DIR / "server.crt", CERT_DIR / "server.key"
    if cert.exists() and key.exists():
        return cert, key

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    hostname = socket.gethostname()
    ips = _local_ips()
    names = [x509.DNSName("localhost"), x509.DNSName(hostname)]
    names += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, hostname),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CCTV Person Detection"),
    ])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(private_key, hashes.SHA256())
    )
    key.write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    log.info("Created self-signed certificate for: localhost, %s, %s", hostname, ", ".join(ips))
    return cert, key
