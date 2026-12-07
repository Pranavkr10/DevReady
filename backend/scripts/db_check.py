"""Read-only database check: connection, TLS, server version and schema state.

Run from the backend/ directory:

    python scripts/db_check.py              # runtime URL (DATABASE_URL, Neon: pooled)
    python scripts/db_check.py --migration  # migration URL (DATABASE_URL_UNPOOLED)

It never prints the URL, the user name or the password. It changes nothing:
no DDL, no writes. Exit codes: 0 = OK, 1 = schema not at head or drift,
2 = connection or TLS problem.
"""

from __future__ import annotations

import argparse
import asyncio
import ssl
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.migration import MigrationContext  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402
from sqlalchemy.engine import Connection  # noqa: E402

import app.models  # noqa: E402,F401  (registers all tables)
from app.core.config import settings  # noqa: E402
from app.core.database import Base, create_db_engine  # noqa: E402
from app.core.db_url import build_engine_config  # noqa: E402

EXPECTED_HEAD = "0005_job_normalization_metadata"


def _schema_state(connection: Connection) -> dict[str, Any]:
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    revision = context.get_current_revision()
    tables = sorted(set(inspect(connection).get_table_names()) - {"alembic_version"})
    drift = compare_metadata(context, Base.metadata) if revision else []
    return {"revision": revision, "tables": tables, "drift": drift}


def _tls_details(driver_connection: Any) -> dict[str, Any] | None:
    # asyncpg keeps its transport private; this is a diagnostic read only.
    transport = getattr(driver_connection, "_transport", None)
    ssl_object = transport.get_extra_info("ssl_object") if transport else None
    if ssl_object is None:
        return None
    cert = ssl_object.getpeercert() or {}
    subject = dict(item[0] for item in cert.get("subject", ()))
    issuer = dict(item[0] for item in cert.get("issuer", ()))
    return {
        "version": ssl_object.version(),
        "cipher": (ssl_object.cipher() or ("?",))[0],
        "server_hostname": ssl_object.server_hostname,
        "peer_subject_cn": subject.get("commonName", "?"),
        "peer_issuer": issuer.get("organizationName") or issuer.get("commonName", "?"),
        "peer_not_after": cert.get("notAfter", "?"),
        "certificate_verified": bool(cert),  # getpeercert() is empty unless verified
    }


async def run_check(raw_url: str, *, label: str) -> int:
    config = build_engine_config(raw_url)
    host = config.url.host or "-"
    print(f"Target ({label}): {config.dialect_name}, host={host}, database={config.url.database}")
    if config.dialect_name == "postgresql":
        print(f"  pooled connection: {'yes' if '-pooler' in host else 'no'}")
        context = config.connect_args.get("ssl")
        if isinstance(context, ssl.SSLContext):
            print(
                f"  TLS policy: {config.ssl_mode} (verify_mode=CERT_REQUIRED: "
                f"{context.verify_mode == ssl.CERT_REQUIRED}, check_hostname: "
                f"{context.check_hostname})"
            )
        else:
            print(f"  TLS policy: {config.ssl_mode or 'driver default'}")

    engine = create_db_engine(
        raw_url, connect_timeout_seconds=settings.DATABASE_CONNECT_TIMEOUT_SECONDS
    )
    try:
        async with engine.connect() as connection:
            if config.dialect_name == "postgresql":
                server_version = (await connection.execute(text("SHOW server_version"))).scalar()
                print(f"  server version: PostgreSQL {server_version}")
                raw = await connection.get_raw_connection()
                tls = _tls_details(raw.driver_connection)
                if tls is None:
                    print("  TLS: NOT IN USE")
                    if config.ssl_mode in ("verify-full", "verify-ca"):
                        return 2
                else:
                    print(
                        f"  TLS: {tls['version']}, cipher {tls['cipher']}, "
                        f"SNI/hostname {tls['server_hostname']}"
                    )
                    print(
                        f"  certificate: CN={tls['peer_subject_cn']}, issuer={tls['peer_issuer']}, "
                        f"expires {tls['peer_not_after']}, verified={tls['certificate_verified']}"
                    )
            else:
                version = (await connection.execute(text("SELECT sqlite_version()"))).scalar()
                print(f"  server version: SQLite {version}")
            state = await connection.run_sync(_schema_state)
    except Exception as exc:  # noqa: BLE001  (report any connection failure plainly)
        # Exception text from drivers does not include the password.
        print(f"  CONNECTION FAILED: {type(exc).__name__}: {exc}")
        return 2
    finally:
        await engine.dispose()

    print(f"  alembic revision: {state['revision'] or 'none'} (expected {EXPECTED_HEAD})")
    print(f"  tables ({len(state['tables'])}): {', '.join(state['tables']) or '-'}")
    if state["drift"]:
        print(f"  SCHEMA DRIFT ({len(state['drift'])} difference(s)):")
        for diff in state["drift"]:
            print(f"    {diff}")
        return 1
    if state["revision"] != EXPECTED_HEAD:
        if state["tables"] and state["revision"] is None:
            print(
                "  Tables exist without an Alembic version: see docs/database.md before migrating."
            )
        return 1
    print("  schema: at head, no drift")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--migration",
        action="store_true",
        help="check the migration URL (DATABASE_URL_UNPOOLED) instead of DATABASE_URL",
    )
    args = parser.parse_args()
    if args.migration:
        url, label = settings.migration_database_url(), "migration URL"
    else:
        url, label = settings.DATABASE_URL.get_secret_value(), "DATABASE_URL"
    return asyncio.run(run_check(url, label=label))


if __name__ == "__main__":
    raise SystemExit(main())
