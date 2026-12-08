"""Unit tests for database URL normalization and connection settings."""

from __future__ import annotations

import ssl

import certifi
import pytest
from pydantic import AliasChoices, SecretStr

from app.core.config import Settings
from app.core.db_url import (
    ASYNC_POSTGRES_DRIVER,
    build_engine_config,
    build_ssl_context,
    resolve_ssl,
)
from app.core.exceptions import ConfigurationError

# Shaped like Neon's Connect-modal strings. The password is a fake placeholder.
FAKE_PASSWORD = "npg_FAKEpassw0rd"
NEON_POOLED = (
    f"postgresql://neondb_owner:{FAKE_PASSWORD}@ep-example-a1b2c3d4-pooler"
    ".ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
)
NEON_DIRECT = NEON_POOLED.replace("-pooler", "")


# --- Neon-shaped URLs --------------------------------------------------------


def test_neon_pooled_url_is_normalized_for_asyncpg() -> None:
    config = build_engine_config(NEON_POOLED)

    assert config.url.drivername == ASYNC_POSTGRES_DRIVER
    assert config.url.host == "ep-example-a1b2c3d4-pooler.ap-southeast-1.aws.neon.tech"
    assert config.url.database == "neondb"
    assert config.url.username == "neondb_owner"
    # libpq-only parameters removed; only SQLAlchemy's own cache switch remains.
    assert dict(config.url.query) == {"prepared_statement_cache_size": "0"}
    assert config.ssl_mode == "verify-full"


def test_neon_ssl_context_verifies_certificate_and_hostname() -> None:
    ctx = build_engine_config(NEON_POOLED).connect_args["ssl"]

    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    # The certifi CA bundle is loaded (Mozilla roots, includes ISRG / Let's Encrypt).
    assert ctx.cert_store_stats()["x509_ca"] > 50


def test_transaction_pooler_safe_asyncpg_settings() -> None:
    args = build_engine_config(NEON_POOLED).connect_args

    assert args["statement_cache_size"] == 0
    names = {args["prepared_statement_name_func"]() for _ in range(100)}
    assert len(names) == 100 and all(n.startswith("__asyncpg_") for n in names)
    assert args["timeout"] == 10.0
    # Startup parameters are rejected by PgBouncer in transaction mode.
    assert "server_settings" not in args
    assert "channel_binding" not in args and "sslmode" not in args


def test_direct_url_gets_the_same_tls_policy() -> None:
    config = build_engine_config(NEON_DIRECT)
    assert config.url.host.startswith("ep-example-a1b2c3d4.")
    assert config.connect_args["ssl"].check_hostname is True


def test_pool_and_timeout_settings_are_applied() -> None:
    config = build_engine_config(
        NEON_POOLED,
        pool_size=3,
        max_overflow=2,
        pool_recycle_seconds=120,
        connect_timeout_seconds=7.5,
        echo=True,
    )
    assert config.engine_kwargs == {
        "echo": True,
        "pool_pre_ping": True,
        "pool_size": 3,
        "max_overflow": 2,
        "pool_recycle": 120,
    }
    assert config.connect_args["timeout"] == 7.5


def test_connect_timeout_in_url_overrides_default() -> None:
    url = NEON_POOLED + "&connect_timeout=15"
    assert build_engine_config(url).connect_args["timeout"] == 15.0
    with pytest.raises(ConfigurationError):
        build_engine_config(NEON_POOLED + "&connect_timeout=soon")


# --- secrets never leak ------------------------------------------------------


def test_safe_url_masks_password() -> None:
    config = build_engine_config(NEON_POOLED)
    assert FAKE_PASSWORD not in config.safe_url
    assert "***" in config.safe_url
    assert FAKE_PASSWORD not in repr(config.url)


@pytest.mark.parametrize(
    "bad_url",
    [
        f"mysql://u:{FAKE_PASSWORD}@host/db",
        f"postgresql+psycopg2://u:{FAKE_PASSWORD}@host/db",
        f"postgresql://u:{FAKE_PASSWORD}@host/db?sslmode=bogus",
        f"postgresql://u:{FAKE_PASSWORD}@host/db?application_name=x&options=y",
        f"sqlite:///./{FAKE_PASSWORD}.db",
        "not a url at all " + FAKE_PASSWORD,
        "",
    ],
)
def test_configuration_errors_never_include_the_password(bad_url: str) -> None:
    with pytest.raises(ConfigurationError) as info:
        build_engine_config(bad_url)
    assert FAKE_PASSWORD not in str(info.value)


def test_unknown_query_parameters_are_named() -> None:
    with pytest.raises(ConfigurationError) as info:
        build_engine_config("postgresql://u:p@host/db?application_name=x&options=y")
    assert "application_name" in str(info.value) and "options" in str(info.value)


def _settings_env_names() -> set[str]:
    """Every environment variable name Settings reads: field names and their aliases."""
    names: set[str] = set()
    for field_name, field in Settings.model_fields.items():
        names.add(field_name)
        alias = field.validation_alias
        if isinstance(alias, str):
            names.add(alias)
        elif isinstance(alias, AliasChoices):
            names.update(choice for choice in alias.choices if isinstance(choice, str))
    return names


@pytest.fixture
def isolated_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every variable Settings reads from the process environment.

    ``_env_file=None`` only skips ``.env``; Pydantic Settings still reads the
    process environment, which differs between machines (for example after the
    Neon-branch test steps in docs/database.md set DATABASE_URL_UNPOOLED).
    """
    for name in _settings_env_names():
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


@pytest.mark.usefixtures("isolated_settings_env")
def test_settings_hide_database_urls() -> None:
    settings = Settings(
        _env_file=None,
        DATABASE_URL=NEON_POOLED,
        DATABASE_URL_UNPOOLED=NEON_DIRECT,
    )
    assert isinstance(settings.DATABASE_URL, SecretStr)
    assert FAKE_PASSWORD not in repr(settings)
    assert FAKE_PASSWORD not in str(settings.model_dump())
    assert settings.migration_database_url() == NEON_DIRECT


@pytest.mark.usefixtures("isolated_settings_env")
def test_migration_url_aliases_and_fallback() -> None:
    by_neon_name = Settings(_env_file=None, DATABASE_URL_UNPOOLED=NEON_DIRECT)
    by_neutral_name = Settings(_env_file=None, DATABASE_MIGRATION_URL=NEON_DIRECT)
    neither = Settings(_env_file=None, DATABASE_URL=NEON_POOLED)
    assert by_neon_name.migration_database_url() == NEON_DIRECT
    assert by_neutral_name.migration_database_url() == NEON_DIRECT
    assert neither.migration_database_url() == NEON_POOLED


def test_migration_url_aliases_are_read_from_the_environment(
    isolated_settings_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", NEON_POOLED)
    assert Settings(_env_file=None).migration_database_url() == NEON_POOLED
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", NEON_DIRECT)
    assert Settings(_env_file=None).migration_database_url() == NEON_DIRECT
    monkeypatch.delenv("DATABASE_URL_UNPOOLED")
    monkeypatch.setenv("DATABASE_MIGRATION_URL", NEON_DIRECT)
    assert Settings(_env_file=None).migration_database_url() == NEON_DIRECT


OTHER_DIRECT = NEON_DIRECT.replace("ep-example", "ep-other")


def test_migration_url_precedence_unpooled_then_migration_then_url(
    isolated_settings_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Passed directly: DATABASE_URL_UNPOOLED wins over DATABASE_MIGRATION_URL.
    both = Settings(
        _env_file=None,
        DATABASE_URL=NEON_POOLED,
        DATABASE_MIGRATION_URL=OTHER_DIRECT,
        DATABASE_URL_UNPOOLED=NEON_DIRECT,
    )
    assert both.migration_database_url() == NEON_DIRECT

    # From the environment: the same order.
    monkeypatch.setenv("DATABASE_URL", NEON_POOLED)
    monkeypatch.setenv("DATABASE_MIGRATION_URL", OTHER_DIRECT)
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", NEON_DIRECT)
    assert Settings(_env_file=None).migration_database_url() == NEON_DIRECT
    monkeypatch.delenv("DATABASE_URL_UNPOOLED")
    assert Settings(_env_file=None).migration_database_url() == OTHER_DIRECT
    monkeypatch.delenv("DATABASE_MIGRATION_URL")
    assert Settings(_env_file=None).migration_database_url() == NEON_POOLED


@pytest.mark.usefixtures("isolated_settings_env")
def test_default_database_settings() -> None:
    s = Settings(_env_file=None)
    assert s.DATABASE_URL.get_secret_value() == "sqlite+aiosqlite:///./devready.db"
    assert s.DATABASE_MIGRATION_URL is None
    assert (
        s.DATABASE_POOL_SIZE,
        s.DATABASE_MAX_OVERFLOW,
        s.DATABASE_POOL_RECYCLE_SECONDS,
        s.DATABASE_CONNECT_TIMEOUT_SECONDS,
        s.ANALYSIS_STORED_MATCHES,
    ) == (5, 5, 300, 10.0, 50)


# --- driver and sslmode mapping ----------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "postgres://u:p@db.example.com/app",
        "postgresql://u:p@db.example.com/app",
        "postgresql+asyncpg://u:p@db.example.com/app",
    ],
)
def test_postgres_scheme_aliases(url: str) -> None:
    assert build_engine_config(url).url.drivername == ASYNC_POSTGRES_DRIVER


@pytest.mark.parametrize(
    ("sslmode", "check_hostname", "effective"),
    [
        ("allow", True, "verify-full"),
        ("prefer", True, "verify-full"),
        ("require", True, "verify-full"),
        ("verify-full", True, "verify-full"),
        ("VERIFY-FULL", True, "verify-full"),
        ("verify-ca", False, "verify-ca"),
    ],
)
def test_sslmode_mapping_always_verifies_the_certificate(
    sslmode: str, check_hostname: bool, effective: str
) -> None:
    value, mode = resolve_ssl(sslmode, root_cert=None, host="db.example.com")
    assert isinstance(value, ssl.SSLContext)
    assert value.verify_mode == ssl.CERT_REQUIRED
    assert value.check_hostname is check_hostname
    assert mode == effective


def test_sslmode_disable_and_defaults() -> None:
    assert resolve_ssl("disable", root_cert=None, host="db.example.com") == (False, "disable")
    # No sslmode: remote hosts are verified, local ones keep the driver default.
    remote, mode = resolve_ssl(None, root_cert=None, host="db.example.com")
    assert isinstance(remote, ssl.SSLContext) and mode == "verify-full"
    for local in ("localhost", "127.0.0.1", "::1", None):
        assert resolve_ssl(None, root_cert=None, host=local) == (None, None)


def test_sslrootcert_replaces_certifi_bundle() -> None:
    ctx = build_ssl_context(cafile=certifi.where())
    assert ctx.cert_store_stats()["x509_ca"] > 50
    with pytest.raises(FileNotFoundError):
        build_engine_config("postgresql://u:p@db.example.com/app?sslrootcert=/no/such/ca.pem")


def test_disabled_tls_omits_ssl_argument_only_when_unset() -> None:
    assert (
        build_engine_config("postgresql://u:p@db.example.com/app?sslmode=disable").connect_args[
            "ssl"
        ]
        is False
    )
    assert "ssl" not in build_engine_config("postgresql://u:p@localhost/app").connect_args


def test_sqlite_urls() -> None:
    config = build_engine_config("sqlite+aiosqlite:///./devready.db")
    assert config.dialect_name == "sqlite"
    assert config.connect_args == {}
    assert config.engine_kwargs == {"echo": False}
    assert build_engine_config("sqlite+aiosqlite:///:memory:").ssl_mode is None
