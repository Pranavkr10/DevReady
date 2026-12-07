"""Proof that the database TLS configuration verifies certificates and hostnames.

A throwaway certificate authority is generated per test module (needs the
``cryptography`` dev dependency). No test touches the network beyond 127.0.0.1.

1. Our ``SSLContext`` (from ``build_engine_config``) against a local TLS server:
   trusted cert accepted; wrong hostname and untrusted CA rejected.
2. The PostgreSQL wire handshake (SSLRequest -> 'S' -> TLS), done by hand the
   way asyncpg/libpq do it, against a fake Postgres server.
3. asyncpg itself, through ``create_db_engine`` (skipped if asyncpg is not
   installed in the test environment).
"""

from __future__ import annotations

import asyncio
import ipaddress
import ssl
import struct
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

x509 = pytest.importorskip("cryptography.x509")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402

from app.core.db_url import build_engine_config, build_ssl_context  # noqa: E402

SSL_REQUEST_CODE = 80877103
HANDSHAKE_OK_MESSAGE = "tls-handshake-ok"


# --- throwaway PKI -----------------------------------------------------------


@dataclass(frozen=True)
class Pki:
    ca_cert: Path
    good_cert: Path  # signed by trusted CA, valid for localhost + 127.0.0.1
    good_key: Path
    wrong_host_cert: Path  # signed by trusted CA, valid only for db.example.com
    wrong_host_key: Path
    untrusted_cert: Path  # valid for localhost + 127.0.0.1, signed by an unknown CA
    untrusted_key: Path


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _make_ca(common_name: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(_name(common_name))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _make_leaf(
    ca_key: ec.EllipticCurvePrivateKey,
    ca_cert: x509.Certificate,
    dns_names: list[str],
    ips: list[str],
) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    san = [x509.DNSName(n) for n in dns_names] + [
        x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips
    ]
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(dns_names[0]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def _write(
    path: Path, cert: x509.Certificate, key: ec.EllipticCurvePrivateKey | None = None
) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    if key is not None:
        path.with_suffix(".key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Pki:
    root = tmp_path_factory.mktemp("pki")
    ca_key, ca_cert = _make_ca("DevReady Test CA - DO NOT TRUST")
    other_ca_key, other_ca_cert = _make_ca("Unknown CA")
    good_key, good = _make_leaf(ca_key, ca_cert, ["localhost"], ["127.0.0.1"])
    wrong_key, wrong = _make_leaf(ca_key, ca_cert, ["db.example.com"], [])
    untrusted_key, untrusted = _make_leaf(other_ca_key, other_ca_cert, ["localhost"], ["127.0.0.1"])

    _write(root / "ca.pem", ca_cert)
    _write(root / "good.pem", good, good_key)
    _write(root / "wrong.pem", wrong, wrong_key)
    _write(root / "untrusted.pem", untrusted, untrusted_key)
    return Pki(
        ca_cert=root / "ca.pem",
        good_cert=root / "good.pem",
        good_key=root / "good.key",
        wrong_host_cert=root / "wrong.pem",
        wrong_host_key=root / "wrong.key",
        untrusted_cert=root / "untrusted.pem",
        untrusted_key=root / "untrusted.key",
    )


def _server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)
    return ctx


def _verification_error(exc: BaseException) -> ssl.SSLCertVerificationError | None:
    """Find a certificate verification error anywhere in an exception chain."""
    seen: set[int] = set()
    stack: list[BaseException | None] = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return current
        stack.extend([current.__cause__, current.__context__, getattr(current, "orig", None)])
    return None


# --- 1. plain TLS against our SSLContext -------------------------------------


@pytest.fixture
async def tls_server(pki: Pki) -> AsyncIterator[dict[str, int]]:
    """Three TLS servers on 127.0.0.1: good, wrong-host and untrusted certificates."""

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"ok\n")
        try:
            await writer.drain()
        finally:
            writer.close()

    servers = {}
    for label, cert, key in (
        ("good", pki.good_cert, pki.good_key),
        ("wrong_host", pki.wrong_host_cert, pki.wrong_host_key),
        ("untrusted", pki.untrusted_cert, pki.untrusted_key),
    ):
        servers[label] = await asyncio.start_server(
            handler, "127.0.0.1", 0, ssl=_server_context(cert, key)
        )
    yield {label: s.sockets[0].getsockname()[1] for label, s in servers.items()}
    for server in servers.values():
        server.close()
        await server.wait_closed()


async def _tls_connect(port: int, ctx: ssl.SSLContext, server_hostname: str) -> bytes:
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", port, ssl=ctx, server_hostname=server_hostname
    )
    try:
        return await reader.readline()
    finally:
        writer.close()


@pytest.mark.asyncio
async def test_trusted_certificate_and_matching_hostname_succeed(
    pki: Pki, tls_server: dict[str, int]
) -> None:
    ctx = build_ssl_context(cafile=str(pki.ca_cert))
    assert await _tls_connect(tls_server["good"], ctx, "localhost") == b"ok\n"
    assert await _tls_connect(tls_server["good"], ctx, "127.0.0.1") == b"ok\n"


@pytest.mark.asyncio
async def test_hostname_mismatch_is_rejected(pki: Pki, tls_server: dict[str, int]) -> None:
    ctx = build_ssl_context(cafile=str(pki.ca_cert))
    # Client expects one host, certificate names another.
    with pytest.raises(ssl.SSLCertVerificationError) as info:
        await _tls_connect(tls_server["good"], ctx, "ep-example.aws.neon.tech")
    assert "hostname mismatch" in info.value.verify_message.lower()
    # Server presents a valid-CA certificate for a different host.
    with pytest.raises(ssl.SSLCertVerificationError) as info:
        await _tls_connect(tls_server["wrong_host"], ctx, "localhost")
    assert "hostname mismatch" in info.value.verify_message.lower()


@pytest.mark.asyncio
async def test_untrusted_ca_is_rejected(pki: Pki, tls_server: dict[str, int]) -> None:
    # Default context = certifi bundle only (what a Neon URL gets).
    with pytest.raises(ssl.SSLCertVerificationError):
        await _tls_connect(tls_server["good"], build_ssl_context(), "localhost")
    # Explicit CA that did not sign the server certificate.
    with pytest.raises(ssl.SSLCertVerificationError):
        await _tls_connect(
            tls_server["untrusted"], build_ssl_context(cafile=str(pki.ca_cert)), "localhost"
        )


@pytest.mark.asyncio
async def test_verify_ca_checks_chain_but_not_hostname(
    pki: Pki, tls_server: dict[str, int]
) -> None:
    ctx = build_ssl_context(check_hostname=False, cafile=str(pki.ca_cert))
    assert await _tls_connect(tls_server["wrong_host"], ctx, "localhost") == b"ok\n"
    with pytest.raises(ssl.SSLCertVerificationError):
        await _tls_connect(tls_server["untrusted"], ctx, "localhost")


@pytest.mark.asyncio
async def test_url_with_sslmode_require_produces_a_verifying_context(
    pki: Pki, tls_server: dict[str, int]
) -> None:
    """sslmode=require is upgraded to full verification (asyncpg has no channel binding)."""
    url = (
        f"postgresql://u:FAKE@localhost/db?sslmode=require&channel_binding=require"
        f"&sslrootcert={pki.ca_cert.as_posix()}"
    )
    ctx = build_engine_config(url).connect_args["ssl"]
    assert await _tls_connect(tls_server["good"], ctx, "localhost") == b"ok\n"
    with pytest.raises(ssl.SSLCertVerificationError):
        await _tls_connect(tls_server["wrong_host"], ctx, "localhost")


# --- 2. PostgreSQL wire handshake (SSLRequest -> 'S' -> TLS) -----------------


def _error_response(code: str, message: str) -> bytes:
    fields = b"".join(
        tag + value.encode() + b"\x00"
        for tag, value in ((b"S", "FATAL"), (b"V", "FATAL"), (b"C", code), (b"M", message))
    )
    body = fields + b"\x00"
    return b"E" + struct.pack("!I", len(body) + 4) + body


@pytest.fixture
async def fake_postgres(pki: Pki) -> AsyncIterator[dict[str, int]]:
    """Fake Postgres servers that accept SSLRequest, upgrade to TLS, then refuse login.

    Reaching the ErrorResponse proves the TLS handshake (and its certificate
    checks) completed. Labels select which certificate the server presents.
    """

    def make_handler(server_ctx: ssl.SSLContext):
        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                length, code = struct.unpack("!II", await reader.readexactly(8))
                if (length, code) != (8, SSL_REQUEST_CODE):
                    return
                writer.write(b"S")
                await writer.drain()
                await writer.start_tls(server_ctx)
                (startup_length,) = struct.unpack("!I", await reader.readexactly(4))
                await reader.readexactly(startup_length - 4)
                writer.write(_error_response("28000", HANDSHAKE_OK_MESSAGE))
                await writer.drain()
            except (OSError, asyncio.IncompleteReadError, ssl.SSLError):
                pass  # client aborted the handshake (expected for rejected certs)
            finally:
                writer.close()

        return handler

    servers = {}
    for label, cert, key in (
        ("good", pki.good_cert, pki.good_key),
        ("wrong_host", pki.wrong_host_cert, pki.wrong_host_key),
        ("untrusted", pki.untrusted_cert, pki.untrusted_key),
    ):
        servers[label] = await asyncio.start_server(
            make_handler(_server_context(cert, key)), "127.0.0.1", 0
        )
    yield {label: s.sockets[0].getsockname()[1] for label, s in servers.items()}
    for server in servers.values():
        server.close()
        await server.wait_closed()


async def _postgres_tls_handshake(port: int, ctx: ssl.SSLContext, hostname: str) -> bytes:
    """Client side of the libpq/asyncpg SSL negotiation."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(struct.pack("!II", 8, SSL_REQUEST_CODE))
        await writer.drain()
        assert await reader.readexactly(1) == b"S"
        await writer.start_tls(ctx, server_hostname=hostname)
        params = b"user\x00u\x00database\x00db\x00\x00"
        writer.write(struct.pack("!II", len(params) + 8, 196608) + params)
        await writer.drain()
        return await reader.read(1024)
    finally:
        writer.close()


@pytest.mark.asyncio
async def test_postgres_ssl_negotiation_succeeds_with_valid_certificate(
    pki: Pki, fake_postgres: dict[str, int]
) -> None:
    ctx = build_engine_config(
        f"postgresql://u:FAKE@127.0.0.1/db?sslmode=verify-full&sslrootcert={pki.ca_cert.as_posix()}"
    ).connect_args["ssl"]
    reply = await _postgres_tls_handshake(fake_postgres["good"], ctx, "127.0.0.1")
    assert reply.startswith(b"E") and HANDSHAKE_OK_MESSAGE.encode() in reply


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["wrong_host", "untrusted"])
async def test_postgres_ssl_negotiation_rejects_bad_certificates(
    pki: Pki, fake_postgres: dict[str, int], label: str
) -> None:
    ctx = build_ssl_context(cafile=str(pki.ca_cert))
    with pytest.raises(ssl.SSLCertVerificationError):
        await _postgres_tls_handshake(fake_postgres[label], ctx, "127.0.0.1")


# --- 3. asyncpg through create_db_engine (runs where asyncpg is installed) ---


@pytest.fixture
def asyncpg_available() -> Iterator[None]:
    pytest.importorskip("asyncpg")
    yield


@pytest.mark.asyncio
async def test_asyncpg_engine_completes_tls_with_valid_certificate(
    asyncpg_available: None, pki: Pki, fake_postgres: dict[str, int]
) -> None:
    from app.core.database import create_db_engine

    port = fake_postgres["good"]
    engine = create_db_engine(
        f"postgresql://u:FAKE@127.0.0.1:{port}/db"
        f"?sslmode=require&channel_binding=require&sslrootcert={pki.ca_cert.as_posix()}",
        connect_timeout_seconds=5,
    )
    try:
        with pytest.raises(Exception) as info:
            async with engine.connect():
                pass
        # The fake server's login refusal arrived over TLS: handshake succeeded.
        assert HANDSHAKE_OK_MESSAGE in str(info.value)
        assert _verification_error(info.value) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["wrong_host", "untrusted"])
async def test_asyncpg_engine_rejects_bad_certificates(
    asyncpg_available: None, pki: Pki, fake_postgres: dict[str, int], label: str
) -> None:
    from app.core.database import create_db_engine

    port = fake_postgres[label]
    engine = create_db_engine(
        f"postgresql://u:FAKE@127.0.0.1:{port}/db"
        f"?sslmode=require&sslrootcert={pki.ca_cert.as_posix()}",
        connect_timeout_seconds=5,
    )
    try:
        with pytest.raises(Exception) as info:
            async with engine.connect():
                pass
        assert _verification_error(info.value) is not None, repr(info.value)
        assert HANDSHAKE_OK_MESSAGE not in str(info.value)
    finally:
        await engine.dispose()
