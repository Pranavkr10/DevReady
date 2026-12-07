"""Turn a configured database URL into SQLAlchemy async engine arguments.

Why this exists: managed Postgres providers (Neon included) hand out libpq-style
URLs such as ``postgresql://user:pw@host/db?sslmode=require&channel_binding=require``.
SQLAlchemy passes URL query parameters to asyncpg as keyword arguments, and asyncpg
has no ``sslmode`` or ``channel_binding`` keyword, so that URL fails to connect as-is.

``build_engine_config()`` converts such a URL into:

- driver ``postgresql+asyncpg``;
- an explicit ``ssl.SSLContext`` built from ``sslmode`` / ``sslrootcert``. Remote
  hosts get full verification (CA chain and hostname) unless ``sslmode=disable``
  or ``verify-ca`` says otherwise. ``require``/``prefer``/``allow`` are upgraded
  to full verification on purpose: asyncpg cannot do channel binding, and
  certificate verification is what stops a man in the middle instead;
- transaction-pooler-safe asyncpg settings: no statement cache, unique prepared
  statement names, and no startup parameters (``server_settings``), because
  PgBouncer in transaction mode rejects unsupported startup options;
- a connect timeout (covers serverless cold starts).

Nothing here logs or returns the password: use ``EngineConfig.safe_url``.
"""

from __future__ import annotations

import ssl
import uuid
from dataclasses import dataclass, field
from typing import Any

import certifi
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.core.exceptions import ConfigurationError

ASYNC_POSTGRES_DRIVER = "postgresql+asyncpg"
ASYNC_SQLITE_DRIVER = "sqlite+aiosqlite"

_POSTGRES_ALIASES = frozenset({"postgres", "postgresql", "postgresql+asyncpg"})
_LIBPQ_SSL_MODES = frozenset({"disable", "allow", "prefer", "require", "verify-ca", "verify-full"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Query parameters this module understands and removes from the URL.
_HANDLED_PARAMS = frozenset({"sslmode", "sslrootcert", "channel_binding", "connect_timeout"})


@dataclass(frozen=True)
class EngineConfig:
    """Everything ``create_async_engine`` needs, derived from one URL."""

    url: URL
    connect_args: dict[str, Any] = field(default_factory=dict)
    engine_kwargs: dict[str, Any] = field(default_factory=dict)
    ssl_mode: str | None = None
    """Effective TLS policy: 'verify-full', 'verify-ca', 'disable', or None (driver default)."""

    @property
    def dialect_name(self) -> str:
        return self.url.get_backend_name()

    @property
    def safe_url(self) -> str:
        """The URL with the password masked, for logs and error messages."""
        return self.url.render_as_string(hide_password=True)


def build_engine_config(
    raw_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 5,
    pool_recycle_seconds: int = 300,
    connect_timeout_seconds: float = 10.0,
    echo: bool = False,
) -> EngineConfig:
    """Normalize ``raw_url`` and build engine arguments for it.

    Raises:
        ConfigurationError: empty or unparsable URL, unsupported driver, unknown
            ``sslmode``, or query parameters asyncpg would reject. Messages never
            include the password.
    """
    url = _parse(raw_url)
    backend = url.drivername

    if backend == ASYNC_SQLITE_DRIVER:
        return EngineConfig(url=url, engine_kwargs={"echo": echo})
    if backend == "sqlite":
        raise ConfigurationError(
            "DATABASE_URL uses the synchronous 'sqlite' driver; use 'sqlite+aiosqlite://'."
        )
    if backend not in _POSTGRES_ALIASES:
        raise ConfigurationError(
            f"Unsupported database driver {backend!r}. Use 'postgresql+asyncpg' "
            f"(or a plain 'postgresql://' URL) or '{ASYNC_SQLITE_DRIVER}'."
        )

    query = {key: _single(value) for key, value in url.query.items()}
    unknown = sorted(set(query) - _HANDLED_PARAMS)
    if unknown:
        raise ConfigurationError(
            "Unsupported query parameter(s) in the database URL: "
            f"{', '.join(unknown)}. Supported: {', '.join(sorted(_HANDLED_PARAMS))}."
        )

    timeout = connect_timeout_seconds
    if "connect_timeout" in query:
        try:
            timeout = float(query["connect_timeout"])
        except ValueError as exc:
            raise ConfigurationError(
                "connect_timeout in the database URL must be a number."
            ) from exc

    ssl_value, ssl_mode = resolve_ssl(
        query.get("sslmode"),
        root_cert=query.get("sslrootcert"),
        host=url.host,
    )
    # channel_binding is dropped on purpose: asyncpg does not support it, and the
    # verify-full context above provides the man-in-the-middle protection instead.

    connect_args: dict[str, Any] = {
        "statement_cache_size": 0,
        "prepared_statement_name_func": _unique_statement_name,
        "timeout": timeout,
    }
    if ssl_value is not None:
        connect_args["ssl"] = ssl_value

    normalized = url.set(
        drivername=ASYNC_POSTGRES_DRIVER,
        query={"prepared_statement_cache_size": "0"},
    )
    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "pool_pre_ping": True,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_recycle": pool_recycle_seconds,
    }
    return EngineConfig(
        url=normalized,
        connect_args=connect_args,
        engine_kwargs=engine_kwargs,
        ssl_mode=ssl_mode,
    )


def resolve_ssl(
    sslmode: str | None,
    *,
    root_cert: str | None,
    host: str | None,
) -> tuple[ssl.SSLContext | bool | None, str | None]:
    """Map a libpq ``sslmode`` to the value asyncpg's ``ssl`` argument expects.

    Returns ``(ssl_value, effective_mode)``:

    - ``disable`` -> ``False`` (no TLS).
    - ``verify-ca`` -> context that verifies the CA chain but not the hostname.
    - ``allow``/``prefer``/``require``/``verify-full`` -> full verification.
    - absent on a remote host -> full verification (secure default).
    - absent on localhost / a Unix socket -> ``None`` (asyncpg's own default),
      so a local Postgres without TLS keeps working.
    """
    mode = sslmode.strip().lower() if sslmode else None
    if mode is not None and mode not in _LIBPQ_SSL_MODES:
        raise ConfigurationError(
            f"Unsupported sslmode {sslmode!r}. Use one of: {', '.join(sorted(_LIBPQ_SSL_MODES))}."
        )
    if mode == "disable":
        return False, "disable"
    if mode is None and (host is None or host in _LOOPBACK_HOSTS):
        return None, None
    if mode == "verify-ca":
        return build_ssl_context(check_hostname=False, cafile=root_cert), "verify-ca"
    return build_ssl_context(check_hostname=True, cafile=root_cert), "verify-full"


def build_ssl_context(*, check_hostname: bool = True, cafile: str | None = None) -> ssl.SSLContext:
    """A TLS 1.2+ client context that requires a valid certificate.

    Trusts ``cafile`` when given (libpq ``sslrootcert``), otherwise certifi's
    Mozilla CA bundle, so verification behaves the same on Windows, macOS and
    slim Linux containers that lack a system CA store.
    """
    context = ssl.create_default_context(
        ssl.Purpose.SERVER_AUTH,
        cafile=cafile or certifi.where(),
    )
    context.check_hostname = check_hostname
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _parse(raw_url: str) -> URL:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise ConfigurationError("DATABASE_URL is empty.")
    try:
        return make_url(cleaned)
    except ArgumentError:
        # Never echo the raw value: it may contain a password.
        raise ConfigurationError("DATABASE_URL could not be parsed as a database URL.") from None


def _single(value: str | tuple[str, ...]) -> str:
    """URL query values can repeat; the last one wins, as in libpq."""
    if isinstance(value, tuple):
        return value[-1]
    return value


def _unique_statement_name() -> str:
    # Unique names avoid "prepared statement already exists" errors when a
    # transaction-mode pooler hands this client a different server connection.
    return f"__asyncpg_{uuid.uuid4().hex}__"
