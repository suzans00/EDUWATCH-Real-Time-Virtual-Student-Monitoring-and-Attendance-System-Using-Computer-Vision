"""
Self-hosted access without any third-party service.

EDUWatch serves two addresses from the same program:
  • http://localhost:5000          for the computer running EDUWatch
  • https://<this-computer>:5443   for everyone else (Wi-Fi/LAN, or the internet through
                                   router port forwarding). Browsers only allow the camera
                                   and microphone on https, so EDUWatch creates its own
                                   certificate (self-signed) the first time it starts.

PUBLIC_URL (optional) = the address students outside use, e.g. https://203.0.113.7:5443
or https://class.example.com if you own a domain. Invite links and QR codes use it.
"""
import datetime
import ipaddress
import socket
from pathlib import Path

from flask import current_app, request


def lan_ips():
    """IPv4 addresses of this computer on its networks (Wi-Fi, Ethernet), best first."""
    ips = []
    try:
        # The OS picks the interface it would use for the internet; nothing is sent.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(('10.255.255.255', 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    good = [ip for ip in ips if not ip.startswith(('127.', '169.254.'))]
    return good


def https_port(cfg=None):
    cfg = cfg or current_app.config
    return int(cfg['HTTPS_PORT'])


def base_urls(cfg=None):
    """Addresses people can open: public (if configured) first, then LAN https addresses."""
    cfg = cfg or current_app.config
    out = []
    if cfg.get('PUBLIC_URL'):
        out.append(cfg['PUBLIC_URL'].rstrip('/'))
    if cfg.get('HTTPS_ENABLED'):
        for ip in lan_ips():
            out.append(f"https://{ip}:{https_port(cfg)}")
    return out


def public_base():
    """Base address for invite links: PUBLIC_URL, else the address in use if it isn't localhost, else LAN https."""
    cfg = current_app.config
    if cfg.get('PUBLIC_URL'):
        return cfg['PUBLIC_URL'].rstrip('/')
    host = (request.host or '').split(':')[0] if request else ''
    if host and host not in ('localhost', '127.0.0.1', '::1'):
        return request.host_url.rstrip('/')
    urls = base_urls(cfg)
    return urls[0] if urls else request.host_url.rstrip('/')


def public_url(path):
    return public_base() + path


# ---------------------------------------------------------------------------- certificate
def ensure_certificate(cert_dir: Path, extra_hosts=()):
    """
    Create (or refresh) a self-signed certificate valid for localhost, this computer's LAN IPs
    and any extra host names/IPs (PUBLIC_URL). Returns (cert_path, key_path).
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    cert_dir = Path(cert_dir)
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = cert_dir / 'eduwatch.crt', cert_dir / 'eduwatch.key'
    names = {'localhost'} | {h for h in extra_hosts if h}
    ips = {'127.0.0.1', *lan_ips()}
    for h in list(names):
        try:
            ipaddress.ip_address(h)
            ips.add(h)
            names.discard(h)
        except ValueError:
            pass
    want = sorted(names) + sorted(ips)
    if cert_path.exists() and key_path.exists():
        try:
            cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have = set(san.get_values_for_type(x509.DNSName)) | {str(i) for i in san.get_values_for_type(x509.IPAddress)}
            still_valid = cert.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
            if set(want) <= have and still_valid:
                return cert_path, key_path
        except Exception:  # noqa: BLE001 — unreadable certificate: make a new one
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'EDUWatch'),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'EDUWatch (self-hosted)')])
    now = datetime.datetime.now(datetime.timezone.utc)
    alt = [x509.DNSName(n) for n in sorted(names)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in sorted(ips)]
    cert = (x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def host_of(url):
    from urllib.parse import urlparse
    return urlparse(url).hostname if url else None
