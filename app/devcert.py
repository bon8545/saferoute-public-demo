"""같은 와이파이의 휴대폰에서 접속할 때 쓰는 HTTPS 개발용 자체 서명 인증서를 만든다.

휴대폰 브라우저는 HTTPS 주소에서만 GPS·화면 켜 두기를 허용한다.

    python -m app.devcert                 # 이 PC의 사설 IP를 자동으로 넣는다
    python -m app.devcert 192.168.0.3     # IP를 직접 지정

인증서는 data/cert/에 생기며 .gitignore 대상이다. 공인 인증서가 아니므로 휴대폰에서 처음 접속할 때 경고가 뜬다.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import socket
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from . import config

CERT_DIR = config.ROOT / "data" / "cert"


def lan_ip() -> str:
    """기본 경로로 나가는 인터페이스의 사설 IP (실제로 패킷을 보내지는 않는다)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]


def make(ip: str) -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"SafeRoute dev {ip}")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=90))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(ip)), x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.DNSName("localhost")]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    key_path, cert_path = CERT_DIR / "key.pem", CERT_DIR / "cert.pem"
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(key_path), str(cert_path)


if __name__ == "__main__":
    ip = sys.argv[1] if len(sys.argv) > 1 else lan_ip()
    key_path, cert_path = make(ip)
    print(f"인증서를 만들었습니다 ({ip}, 90일): {cert_path}")
    print("서버 실행:")
    print(f'  python -m uvicorn app.main:app --host 0.0.0.0 --port 8443 --ssl-keyfile "{key_path}" --ssl-certfile "{cert_path}"')
    print(f"휴대폰 주소: https://{ip}:8443")
