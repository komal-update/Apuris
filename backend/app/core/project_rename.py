"""In-place upgrade of Relay PostgreSQL identifiers to Apuris names."""

from sqlalchemy import create_engine, literal, text
from sqlalchemy.engine import URL, make_url

from app.core.config import Settings

_LEGACY_DATABASE = "relay"
_LEGACY_ROLES = ("relay_owner", "relay_app")


def _legacy_catalog_entries_exist(
    migration_url: URL,
    app_url: URL,
    target_database: str,
    target_owner: str,
    target_app: str,
) -> bool:
    """Avoid requiring cluster-admin access after a database is already upgraded."""
    engine = create_engine(migration_url, pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            old_database = connection.execute(
                text("SELECT EXISTS (SELECT FROM pg_database WHERE datname = :name)"),
                {"name": _LEGACY_DATABASE},
            ).scalar_one()
            old_roles = connection.execute(
                text("SELECT rolname FROM pg_roles WHERE rolname IN (:owner, :app)"),
                {"owner": _LEGACY_ROLES[0], "app": _LEGACY_ROLES[1]},
            ).scalars()
            role_names = set(old_roles)
            legacy_found = bool(
                (target_database != _LEGACY_DATABASE and old_database)
                or (target_owner != _LEGACY_ROLES[0] and _LEGACY_ROLES[0] in role_names)
                or (target_app != _LEGACY_ROLES[1] and _LEGACY_ROLES[1] in role_names)
            )
            if legacy_found:
                return True
    except Exception:
        # If the target role/database is not available yet, use the admin connection
        # below to determine whether this is a first install or an in-place rename.
        return True
    finally:
        engine.dispose()

    # A legacy password may differ from the new environment value. Detect that too so
    # the admin migration can update the role credentials before services start.
    app_engine = create_engine(
        app_url.set(drivername="postgresql+psycopg"), pool_pre_ping=True
    )
    try:
        with app_engine.connect():
            return False
    except Exception:
        return True
    finally:
        app_engine.dispose()


def migrate_legacy_postgres_identifiers(settings: Settings) -> None:
    """Rename the old database and roles without copying or dropping any data.

    This runs before Alembic because a database cannot rename itself and PostgreSQL
    roles are cluster-level objects. If both old and new identifiers already exist,
    stop rather than guess which database contains the user's data.
    """
    migration_url = make_url(settings.migration_database_url)
    app_url = make_url(settings.database_url)
    target_database = migration_url.database
    target_owner = migration_url.username
    target_app = app_url.username or settings.app_db_role
    if not target_database or not target_owner:
        raise ValueError("Database URLs must include a database name and migration user")
    if (
        target_database == _LEGACY_DATABASE
        and target_owner == _LEGACY_ROLES[0]
        and target_app == _LEGACY_ROLES[1]
    ):
        # A host may still be using its existing Relay .env. Keep that connection path
        # working; the Alembic function rename below is independent of DB/role names.
        return
    if not _legacy_catalog_entries_exist(
        migration_url, app_url, target_database, target_owner, target_app
    ):
        return

    admin_url = make_url(settings.postgres_admin_url.get_secret_value())
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            databases = set(
                connection.execute(
                    text("SELECT datname FROM pg_database WHERE datname IN (:old, :new)"),
                    {"old": _LEGACY_DATABASE, "new": target_database},
                ).scalars()
            )
            if (
                target_database != _LEGACY_DATABASE
                and _LEGACY_DATABASE in databases
                and target_database in databases
            ):
                raise RuntimeError(
                    f"Both PostgreSQL databases '{_LEGACY_DATABASE}' and '{target_database}' "
                    "exist. No database was changed; choose the database that contains the "
                    "existing Apuris data before retrying."
                )

            role_names = set(
                connection.execute(
                    text(
                        "SELECT rolname FROM pg_roles "
                        "WHERE rolname IN (:old_owner, :old_app, :new_owner, :new_app)"
                    ),
                    {
                        "old_owner": _LEGACY_ROLES[0],
                        "old_app": _LEGACY_ROLES[1],
                        "new_owner": target_owner,
                        "new_app": target_app,
                    },
                ).scalars()
            )
            for old_role, new_role in zip(
                _LEGACY_ROLES, (target_owner, target_app), strict=True
            ):
                if old_role != new_role and old_role in role_names and new_role in role_names:
                    raise RuntimeError(
                        f"Both PostgreSQL roles '{old_role}' and '{new_role}' exist. "
                        "No roles were changed; resolve the duplicate role before retrying."
                    )

            if target_database != _LEGACY_DATABASE and _LEGACY_DATABASE in databases:
                active = connection.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE datname = :database"),
                    {"database": _LEGACY_DATABASE},
                ).scalar_one()
                if active:
                    raise RuntimeError(
                        f"PostgreSQL database '{_LEGACY_DATABASE}' still has active connections. "
                        "Stop the old Relay services and rerun the Apuris migration."
                    )

                quote = connection.dialect.identifier_preparer.quote
                connection.exec_driver_sql(
                    f"ALTER DATABASE {quote(_LEGACY_DATABASE)} WITH ALLOW_CONNECTIONS false"
                )
                renamed = False
                try:
                    active = connection.execute(
                        text("SELECT count(*) FROM pg_stat_activity WHERE datname = :database"),
                        {"database": _LEGACY_DATABASE},
                    ).scalar_one()
                    if active:
                        raise RuntimeError(
                            f"PostgreSQL database '{_LEGACY_DATABASE}' received a connection "
                            "during the rename. Stop old services and retry."
                        )
                    connection.exec_driver_sql(
                        f"ALTER DATABASE {quote(_LEGACY_DATABASE)} RENAME TO "
                        f"{quote(target_database)}"
                    )
                    renamed = True
                    connection.exec_driver_sql(
                        f"ALTER DATABASE {quote(target_database)} WITH ALLOW_CONNECTIONS true"
                    )
                except Exception:
                    if not renamed:
                        connection.exec_driver_sql(
                            f"ALTER DATABASE {quote(_LEGACY_DATABASE)} "
                            "WITH ALLOW_CONNECTIONS true"
                        )
                    raise

            quote = connection.dialect.identifier_preparer.quote
            for old_role, new_role, password in zip(
                _LEGACY_ROLES,
                (target_owner, target_app),
                (migration_url.password, app_url.password),
                strict=True,
            ):
                if old_role != new_role and old_role in role_names and new_role not in role_names:
                    connection.exec_driver_sql(
                        f"ALTER ROLE {quote(old_role)} RENAME TO {quote(new_role)}"
                    )
                if password is not None and (
                    new_role in role_names or old_role in role_names
                ):
                    password_sql = literal(password).compile(
                        dialect=connection.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                    connection.exec_driver_sql(
                        f"ALTER ROLE {quote(new_role)} PASSWORD {password_sql}"
                    )
    finally:
        engine.dispose()
