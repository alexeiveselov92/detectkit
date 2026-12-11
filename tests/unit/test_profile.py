"""Tests for profile configuration."""

from pathlib import Path
from tempfile import NamedTemporaryFile

import pytest

from detectkit.config.profile import ProfileConfig, ProfilesConfig


class TestProfileConfig:
    """Test ProfileConfig model."""

    def test_clickhouse_profile(self):
        """Test ClickHouse profile configuration."""
        profile = ProfileConfig(
            type="clickhouse",
            host="localhost",
            port=9000,
            user="default",
            password="",
            internal_database="detectk_internal",
            data_database="analytics",
        )

        assert profile.type == "clickhouse"
        assert profile.get_internal_location() == "detectk_internal"
        assert profile.get_data_location() == "analytics"

    def test_postgres_profile(self):
        """Test PostgreSQL profile configuration."""
        profile = ProfileConfig(
            type="postgres",
            host="localhost",
            port=5432,
            user="postgres",
            password="secret",
            internal_schema="detectk",
            data_schema="public",
        )

        assert profile.type == "postgres"
        assert profile.get_internal_location() == "detectk"
        assert profile.get_data_location() == "public"

    def test_invalid_type(self):
        """Test error on invalid database type."""
        with pytest.raises(ValueError, match="Invalid database type"):
            ProfileConfig(
                type="invalid",
                host="localhost",
                port=9000,
            )

    def test_invalid_type_message_lists_mariadb(self):
        """The allowed-types list in the error message includes mariadb."""
        with pytest.raises(ValueError, match="mariadb"):
            ProfileConfig(
                type="invalid",
                host="localhost",
                port=9000,
            )

    def test_invalid_type_message_lists_duckdb(self):
        """The allowed-types list in the error message includes duckdb."""
        with pytest.raises(ValueError, match="duckdb"):
            ProfileConfig(
                type="invalid",
                host="localhost",
                port=9000,
            )

    def test_mariadb_profile(self):
        """MariaDB is a first-class alias of the MySQL profile shape."""
        profile = ProfileConfig(
            type="mariadb",
            host="localhost",
            port=3306,
            internal_database="detectk",
            data_database="analytics",
        )

        assert profile.type == "mariadb"
        assert profile.get_internal_location() == "detectk"
        assert profile.get_data_location() == "analytics"

    def test_duckdb_profile_no_port_required(self):
        """DuckDB is an in-process file DB — no port is required."""
        profile = ProfileConfig(type="duckdb", path="./detectkit.duckdb")

        assert profile.type == "duckdb"
        assert profile.port is None

    def test_duckdb_profile_location_defaults(self):
        """Unset internal_schema/data_schema fall back to DuckDB's own defaults."""
        profile = ProfileConfig(type="duckdb", path="./detectkit.duckdb")

        assert profile.get_internal_location() == "detectkit"
        assert profile.get_data_location() == "main"

    def test_duckdb_profile_location_overrides(self):
        """Explicit internal_schema/data_schema are honored over the defaults."""
        profile = ProfileConfig(
            type="duckdb",
            path="./detectkit.duckdb",
            internal_schema="dtk_internal",
            data_schema="dtk_data",
        )

        assert profile.get_internal_location() == "dtk_internal"
        assert profile.get_data_location() == "dtk_data"

    def test_duckdb_missing_path_raises(self):
        """DuckDB profiles must set 'path' (create_manager() names the field)."""
        profile = ProfileConfig(type="duckdb")

        with pytest.raises(ValueError, match="'path'"):
            profile.create_manager()

    def test_duckdb_ignores_unused_connection_fields(self):
        """host/user/password (always non-empty defaults) don't block a duckdb profile."""
        profile = ProfileConfig(
            type="duckdb",
            path="./detectkit.duckdb",
            host="localhost",
            user="default",
            password="unused",
            database="unused",
        )

        assert profile.type == "duckdb"
        assert profile.path == "./detectkit.duckdb"

    def test_duckdb_create_manager(self, tmp_path):
        """DuckDB manager is built from a profile (real engine, no mocking)."""
        pytest.importorskip("duckdb")

        profile = ProfileConfig(type="duckdb", path=str(tmp_path / "profile_test.duckdb"))

        manager = profile.create_manager()
        try:
            assert type(manager).__name__ == "DuckDBDatabaseManager"
        finally:
            manager.close()

    def test_duckdb_create_manager_dispatch_is_mocked(self, monkeypatch):
        """``create_manager()`` dispatches "duckdb" to DuckDBDatabaseManager.

        Deterministic version of the test above: the manager class itself is
        mocked so this asserts the dispatch (no real driver needed) and the
        exact kwargs passed through.
        """
        import detectkit.database.duckdb_manager as duckdb_mod

        captured: dict = {}

        class FakeDuckDBDatabaseManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(duckdb_mod, "DuckDBDatabaseManager", FakeDuckDBDatabaseManager)

        profile = ProfileConfig(
            type="duckdb",
            path="./detectkit.duckdb",
            settings={"memory_limit": "512MB"},
        )
        manager = profile.create_manager()

        assert isinstance(manager, FakeDuckDBDatabaseManager)
        assert captured["path"] == "./detectkit.duckdb"
        assert captured["internal_schema"] == "detectkit"
        assert captured["data_schema"] == "main"
        assert captured["settings"] == {"memory_limit": "512MB"}
        assert captured["read_only"] is False
        # host/port/user/password/database are not passed through at all.
        assert "host" not in captured
        assert "port" not in captured
        assert "user" not in captured
        assert "password" not in captured

    def test_duckdb_read_only_passes_through(self, monkeypatch):
        """``read_only: true`` in the profile reaches the manager constructor."""
        import detectkit.database.duckdb_manager as duckdb_mod

        captured: dict = {}

        class FakeDuckDBDatabaseManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(duckdb_mod, "DuckDBDatabaseManager", FakeDuckDBDatabaseManager)

        profile = ProfileConfig(type="duckdb", path="./detectkit.duckdb", read_only=True)
        profile.create_manager()

        assert captured["read_only"] is True
        assert "database" not in captured

    def test_non_duckdb_missing_port_raises(self):
        """Every backend except DuckDB requires a port."""
        with pytest.raises(ValueError, match="port is required"):
            ProfileConfig(
                type="clickhouse",
                host="localhost",
                internal_database="detectk_internal",
                data_database="analytics",
            )

    def test_invalid_port(self):
        """Test error on invalid port."""
        with pytest.raises(ValueError, match="Port must be between"):
            ProfileConfig(
                type="clickhouse",
                host="localhost",
                port=99999,
            )

    def test_missing_internal_location(self):
        """Test error when internal location not configured."""
        profile = ProfileConfig(
            type="clickhouse",
            host="localhost",
            port=9000,
            data_database="analytics",
        )

        with pytest.raises(ValueError, match="internal_database must be set"):
            profile.get_internal_location()

    def test_missing_data_location(self):
        """Test error when data location not configured."""
        profile = ProfileConfig(
            type="clickhouse",
            host="localhost",
            port=9000,
            internal_database="detectk_internal",
        )

        with pytest.raises(ValueError, match="data_database must be set"):
            profile.get_data_location()

    @pytest.mark.integration
    def test_create_clickhouse_manager(self):
        """Test creating ClickHouse manager from profile."""
        profile = ProfileConfig(
            type="clickhouse",
            host="localhost",
            port=9000,
            user="default",
            password="",
            internal_database="detectk_internal",
            data_database="analytics",
        )

        try:
            manager = profile.create_manager()
            assert manager is not None
            manager.close()
        except ImportError:
            pytest.skip("ClickHouse driver not installed")
        except Exception as exc:
            pytest.skip(f"ClickHouse server not reachable: {exc}")

    def test_postgres_requires_database(self):
        """PostgreSQL profiles must declare the connect-target database."""
        profile = ProfileConfig(
            type="postgres",
            host="localhost",
            port=5432,
            internal_schema="detectk",
            data_schema="public",
        )

        with pytest.raises(ValueError, match="must set 'database'"):
            profile.create_manager()

    def test_postgres_create_manager(self):
        """PostgreSQL manager is built when a database is provided."""
        profile = ProfileConfig(
            type="postgres",
            host="localhost",
            port=5432,
            database="detectkit",
            internal_schema="detectk",
            data_schema="public",
        )

        try:
            manager = profile.create_manager()
            assert manager is not None
            manager.close()
        except ImportError:
            pytest.skip("psycopg2 not installed")
        except Exception as exc:
            pytest.skip(f"PostgreSQL server not reachable: {exc}")

    def test_mysql_create_manager(self):
        """MySQL manager is built from a profile (no NotImplementedError)."""
        profile = ProfileConfig(
            type="mysql",
            host="localhost",
            port=3306,
            internal_database="detectk",
            data_database="analytics",
        )

        try:
            manager = profile.create_manager()
            assert manager is not None
            manager.close()
        except ImportError:
            pytest.skip("pymysql not installed")
        except Exception as exc:
            pytest.skip(f"MySQL server not reachable: {exc}")

    def test_mariadb_create_manager(self):
        """A ``type: mariadb`` profile dispatches to MySQLDatabaseManager too."""
        profile = ProfileConfig(
            type="mariadb",
            host="localhost",
            port=3306,
            internal_database="detectk",
            data_database="analytics",
        )

        try:
            manager = profile.create_manager()
            assert manager is not None
            assert type(manager).__name__ == "MySQLDatabaseManager"
            manager.close()
        except ImportError:
            pytest.skip("pymysql not installed")
        except Exception as exc:
            pytest.skip(f"MySQL server not reachable: {exc}")

    def test_mariadb_create_manager_dispatch_is_mocked(self, monkeypatch):
        """``create_manager()`` dispatches "mariadb" to MySQLDatabaseManager.

        Deterministic version of the test above: the manager class itself is
        mocked so this asserts the dispatch (no real driver / server needed).
        """
        import detectkit.database.mysql_manager as mysql_mod

        captured: dict = {}

        class FakeMySQLDatabaseManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(mysql_mod, "MySQLDatabaseManager", FakeMySQLDatabaseManager)

        profile = ProfileConfig(
            type="mariadb",
            host="localhost",
            port=3306,
            internal_database="detectk",
            data_database="analytics",
        )
        manager = profile.create_manager()

        assert isinstance(manager, FakeMySQLDatabaseManager)
        assert captured["internal_database"] == "detectk"
        assert captured["data_database"] == "analytics"


class TestProfilesConfig:
    """Test ProfilesConfig model."""

    def test_single_profile(self):
        """Test configuration with single profile."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                )
            },
            default_profile="dev",
        )

        assert "dev" in config.profiles
        assert config.default_profile == "dev"

    def test_multiple_profiles(self):
        """Test configuration with multiple profiles."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
                "prod": ProfileConfig(
                    type="clickhouse",
                    host="prod.example.com",
                    port=9000,
                    user="prod_user",
                    password="secret",
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
            },
            default_profile="dev",
        )

        assert len(config.profiles) == 2
        assert "dev" in config.profiles
        assert "prod" in config.profiles

    def test_invalid_default_profile(self):
        """Test error when default profile doesn't exist."""
        with pytest.raises(ValueError, match="default_profile 'missing' not found"):
            ProfilesConfig(
                profiles={
                    "dev": ProfileConfig(
                        type="clickhouse",
                        host="localhost",
                        port=9000,
                        internal_database="detectk_internal",
                        data_database="analytics",
                    )
                },
                default_profile="missing",
            )

    def test_get_profile_by_name(self):
        """Test getting profile by name."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
                "prod": ProfileConfig(
                    type="clickhouse",
                    host="prod.example.com",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
            },
            default_profile="dev",
        )

        profile = config.get_profile("prod")
        assert profile.host == "prod.example.com"

    def test_get_default_profile(self):
        """Test getting default profile."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
            },
            default_profile="dev",
        )

        profile = config.get_profile()
        assert profile.host == "localhost"

    def test_get_profile_no_default(self):
        """Test error when getting profile without default set."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
            }
        )

        with pytest.raises(ValueError, match="No profile name specified"):
            config.get_profile()

    def test_get_missing_profile(self):
        """Test error when getting non-existent profile."""
        config = ProfilesConfig(
            profiles={
                "dev": ProfileConfig(
                    type="clickhouse",
                    host="localhost",
                    port=9000,
                    internal_database="detectk_internal",
                    data_database="analytics",
                ),
            },
            default_profile="dev",
        )

        with pytest.raises(ValueError, match="Profile 'missing' not found"):
            config.get_profile("missing")

    def test_from_yaml(self):
        """Test loading profiles from YAML file."""
        yaml_content = """
profiles:
  dev:
    type: clickhouse
    host: localhost
    port: 9000
    user: default
    password: ""
    internal_database: detectk_internal
    data_database: analytics
  prod:
    type: clickhouse
    host: prod.example.com
    port: 9000
    user: prod_user
    password: secret
    internal_database: detectk_internal
    data_database: analytics
default_profile: dev
        """

        with NamedTemporaryFile(mode="w", suffix=".yml", delete=False) as f:
            f.write(yaml_content)
            temp_path = Path(f.name)

        try:
            config = ProfilesConfig.from_yaml(temp_path)

            assert len(config.profiles) == 2
            assert config.default_profile == "dev"
            assert config.profiles["dev"].host == "localhost"
            assert config.profiles["prod"].host == "prod.example.com"
        finally:
            temp_path.unlink()

    def test_from_yaml_missing_file(self):
        """Test error when YAML file doesn't exist."""
        with pytest.raises(FileNotFoundError):
            ProfilesConfig.from_yaml(Path("/nonexistent/profiles.yml"))

    def test_from_yaml_empty_file(self):
        """Test error when YAML file is empty."""
        with NamedTemporaryFile(mode="w", suffix=".yml", delete=False) as f:
            f.write("")
            temp_path = Path(f.name)

        try:
            with pytest.raises(ValueError, match="Profiles file is empty"):
                ProfilesConfig.from_yaml(temp_path)
        finally:
            temp_path.unlink()


class TestSourceOnlyProfiles:
    """Snowflake — a source-only profile type (valid as a hybrid source, refused
    as state)."""

    def test_snowflake_type_accepted(self):
        profile = ProfileConfig(type="snowflake", account="a", user="u", password="p")
        assert profile.type == "snowflake"

    def test_invalid_type_message_lists_snowflake(self):
        """The allowed-types list in the error message includes snowflake."""
        with pytest.raises(ValueError, match="snowflake"):
            ProfileConfig(type="invalid", host="localhost", port=9000)

    def test_no_port_required(self):
        """Snowflake connects by account — no port needed."""
        profile = ProfileConfig(type="snowflake", account="a", user="u", password="p")
        assert profile.port is None

    def test_account_missing_raises(self):
        with pytest.raises(ValueError, match="account"):
            ProfileConfig(type="snowflake", user="u", password="p")

    def test_user_not_explicit_raises(self):
        """The generic `user` default must not silently reach the driver."""
        with pytest.raises(ValueError, match="explicitly"):
            ProfileConfig(type="snowflake", account="a", password="p")

    def test_no_auth_method_raises(self):
        with pytest.raises(ValueError, match="password.*private_key_path|private_key_path"):
            ProfileConfig(type="snowflake", account="a", user="u")

    def test_private_key_path_satisfies_auth(self):
        profile = ProfileConfig(type="snowflake", account="a", user="u", private_key_path="/k.pem")
        assert profile.private_key_path == "/k.pem"

    def test_schema_yaml_alias(self):
        """The YAML key `schema` maps to the `schema_name` field."""
        profile = ProfileConfig.model_validate(
            {
                "type": "snowflake",
                "account": "a",
                "user": "u",
                "password": "p",
                "schema": "analytics",
            }
        )
        assert profile.schema_name == "analytics"

    def test_create_manager_refuses_source_only(self):
        """Snowflake cannot hold state — create_manager() names the state types."""
        profile = ProfileConfig(type="snowflake", account="a", user="u", password="p")
        with pytest.raises(ValueError, match="source-only") as exc:
            profile.create_manager()
        # The error steers the user to a state-capable backend.
        assert "duckdb" in str(exc.value)
        assert "clickhouse" in str(exc.value)

    def test_create_source_manager_dispatch_is_mocked(self, monkeypatch):
        """``create_source_manager()`` dispatches "snowflake" to
        SnowflakeSourceManager with the exact kwargs forwarded."""
        import detectkit.database.snowflake_manager as snow_mod

        captured: dict = {}

        class FakeSnowflakeSourceManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(snow_mod, "SnowflakeSourceManager", FakeSnowflakeSourceManager)

        profile = ProfileConfig(
            type="snowflake",
            account="myorg-acct",
            user="svc",
            password="",  # empty -> forwarded as None
            private_key_path="/k.pem",
            private_key_passphrase="pp",
            warehouse="WH",
            database="DB",
            role="R",
            settings={"QUERY_TAG": "dtk"},
        )
        # Set schema via the alias to prove it forwards from schema_name.
        profile.schema_name = "analytics"

        manager = profile.create_source_manager()

        assert isinstance(manager, FakeSnowflakeSourceManager)
        assert captured["account"] == "myorg-acct"
        assert captured["user"] == "svc"
        assert captured["password"] is None  # empty string -> None
        assert captured["private_key_path"] == "/k.pem"
        assert captured["private_key_passphrase"] == "pp"
        assert captured["warehouse"] == "WH"
        assert captured["database"] == "DB"
        assert captured["schema"] == "analytics"
        assert captured["role"] == "R"
        assert captured["settings"] == {"QUERY_TAG": "dtk"}

    def test_create_source_manager_full_backend_routes_to_create_manager(self, monkeypatch):
        """A full backend's create_source_manager() routes through create_manager()."""
        profile = ProfileConfig(type="duckdb", path="./detectkit.duckdb")

        sentinel = object()
        called: dict = {}

        def _fake_create_manager(self, ensure_locations=True):
            called["hit"] = True
            return sentinel

        monkeypatch.setattr(ProfileConfig, "create_manager", _fake_create_manager)

        assert profile.create_source_manager() is sentinel
        assert called.get("hit") is True

    def test_profiles_config_create_source_manager_resolves_by_name(self, monkeypatch):
        """ProfilesConfig.create_source_manager(name) resolves the named profile."""
        import detectkit.database.snowflake_manager as snow_mod

        captured: dict = {}

        class FakeSnowflakeSourceManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(snow_mod, "SnowflakeSourceManager", FakeSnowflakeSourceManager)

        config = ProfilesConfig(
            profiles={
                "state": ProfileConfig(type="duckdb", path="./s.duckdb"),
                "warehouse": ProfileConfig(type="snowflake", account="a", user="u", password="p"),
            }
        )

        manager = config.create_source_manager("warehouse")
        assert isinstance(manager, FakeSnowflakeSourceManager)
        assert captured["account"] == "a"


class TestMotherDuckProfile:
    """MotherDuck rides the DuckDB backend: `path: md:<db>` + motherduck_token."""

    def test_md_path_accepted(self):
        profile = ProfileConfig(type="duckdb", path="md:analytics", motherduck_token="tok")
        assert profile.path == "md:analytics"
        assert profile.motherduck_token == "tok"

    def test_create_manager_threads_token(self, monkeypatch):
        import detectkit.database.duckdb_manager as duck_mod

        captured: dict = {}

        class FakeDuckDBDatabaseManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(duck_mod, "DuckDBDatabaseManager", FakeDuckDBDatabaseManager)

        profile = ProfileConfig(type="duckdb", path="md:analytics", motherduck_token="tok-1")
        manager = profile.create_manager()
        assert isinstance(manager, FakeDuckDBDatabaseManager)
        assert captured["path"] == "md:analytics"
        assert captured["motherduck_token"] == "tok-1"


class TestBigQuerySourceOnlyProfile:
    """BigQuery — the second source-only profile type (valid as a hybrid
    source, refused as state)."""

    def test_bigquery_type_accepted(self):
        profile = ProfileConfig(type="bigquery", project="my-proj")
        assert profile.type == "bigquery"

    def test_invalid_type_message_lists_bigquery(self):
        """The allowed-types list in the error message includes bigquery."""
        with pytest.raises(ValueError, match="bigquery"):
            ProfileConfig(type="invalid", host="localhost", port=9000)

    def test_no_port_required(self):
        """BigQuery connects by project — no port needed."""
        profile = ProfileConfig(type="bigquery", project="my-proj")
        assert profile.port is None

    def test_project_missing_raises(self):
        with pytest.raises(ValueError, match="project"):
            ProfileConfig(type="bigquery")

    def test_no_credentials_is_valid_adc(self):
        """No key file is a valid config — Application Default Credentials."""
        profile = ProfileConfig(type="bigquery", project="my-proj")
        assert profile.credentials_json_path is None

    def test_create_manager_refuses_source_only(self):
        """BigQuery cannot hold state — create_manager() names the state types."""
        profile = ProfileConfig(type="bigquery", project="my-proj")
        with pytest.raises(ValueError, match="source-only") as exc:
            profile.create_manager()
        assert "duckdb" in str(exc.value)
        assert "clickhouse" in str(exc.value)

    def test_create_source_manager_dispatch_is_mocked(self, monkeypatch):
        """``create_source_manager()`` dispatches "bigquery" to
        BigQuerySourceManager with the exact kwargs forwarded."""
        import detectkit.database.bigquery_manager as bq_mod

        captured: dict = {}

        class FakeBigQuerySourceManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(bq_mod, "BigQuerySourceManager", FakeBigQuerySourceManager)

        profile = ProfileConfig(
            type="bigquery",
            project="my-proj",
            credentials_json_path="/sa.json",
            location="EU",
            dataset="analytics",
            api_endpoint="http://localhost:9050",
            settings={"maximum_bytes_billed": 10_000_000},
        )

        manager = profile.create_source_manager()

        assert isinstance(manager, FakeBigQuerySourceManager)
        assert captured["project"] == "my-proj"
        assert captured["credentials_json_path"] == "/sa.json"
        assert captured["location"] == "EU"
        assert captured["dataset"] == "analytics"
        assert captured["api_endpoint"] == "http://localhost:9050"
        assert captured["settings"] == {"maximum_bytes_billed": 10_000_000}

    def test_profiles_config_create_source_manager_resolves_by_name(self, monkeypatch):
        import detectkit.database.bigquery_manager as bq_mod

        captured: dict = {}

        class FakeBigQuerySourceManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(bq_mod, "BigQuerySourceManager", FakeBigQuerySourceManager)

        config = ProfilesConfig(
            profiles={
                "state": ProfileConfig(type="duckdb", path="./s.duckdb"),
                "warehouse": ProfileConfig(type="bigquery", project="my-proj"),
            }
        )

        manager = config.create_source_manager("warehouse")
        assert isinstance(manager, FakeBigQuerySourceManager)
        assert captured["project"] == "my-proj"


class TestTrinoSourceOnlyProfile:
    """Trino — a source-only profile type (valid as a hybrid source, refused as state)."""

    def test_trino_type_accepted_port_defaults(self):
        profile = ProfileConfig(type="trino", host="trino.example", user="dtk")
        assert profile.type == "trino"
        assert profile.port == 8080
        assert profile.is_source_only

    def test_explicit_port_kept(self):
        assert ProfileConfig(type="trino", user="dtk", port=8443).port == 8443

    def test_invalid_type_message_lists_trino(self):
        with pytest.raises(ValueError, match="trino"):
            ProfileConfig(type="invalid", host="localhost", port=9000)

    def test_user_required_explicitly(self):
        with pytest.raises(ValueError, match="user"):
            ProfileConfig(type="trino", host="h")

    def test_bad_scheme_rejected(self):
        with pytest.raises(ValueError, match="http_scheme"):
            ProfileConfig(type="trino", user="u", http_scheme="ftp")

    def test_password_and_jwt_exclusive(self):
        with pytest.raises(ValueError, match="only one"):
            ProfileConfig(type="trino", user="u", password="p", jwt_token="t")

    def test_auth_over_http_rejected(self):
        with pytest.raises(ValueError, match="https"):
            ProfileConfig(type="trino", user="u", password="p", http_scheme="http")
        with pytest.raises(ValueError, match="https"):
            ProfileConfig(type="trino", user="u", jwt_token="t", http_scheme="http")

    def test_create_manager_refuses_source_only(self):
        profile = ProfileConfig(type="trino", user="u")
        with pytest.raises(ValueError, match="source-only") as exc:
            profile.create_manager()
        assert "duckdb" in str(exc.value)

    def test_create_source_manager_dispatch_is_mocked(self, monkeypatch):
        import detectkit.database.trino_manager as trino_mod

        captured: dict = {}

        class FakeTrinoSourceManager:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        monkeypatch.setattr(trino_mod, "TrinoSourceManager", FakeTrinoSourceManager)

        profile = ProfileConfig.model_validate(
            {
                "type": "trino",
                "host": "trino.example",
                "user": "dtk",
                "jwt_token": "tok",
                "catalog": "iceberg",
                "schema": "web",
                "verify": "/ca.pem",
                "settings": {"query_max_run_time": "5m"},
            }
        )
        manager = profile.create_source_manager()

        assert isinstance(manager, FakeTrinoSourceManager)
        assert captured == {
            "host": "trino.example",
            "port": 8080,
            "user": "dtk",
            "password": None,
            "jwt_token": "tok",
            "catalog": "iceberg",
            "schema": "web",
            "http_scheme": None,
            "verify": "/ca.pem",
            "settings": {"query_max_run_time": "5m"},
        }

    def test_profiles_config_create_source_manager_resolves_by_name(self, monkeypatch):
        import detectkit.database.trino_manager as trino_mod

        class FakeTrinoSourceManager:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        monkeypatch.setattr(trino_mod, "TrinoSourceManager", FakeTrinoSourceManager)
        config = ProfilesConfig(
            profiles={
                "state": ProfileConfig(type="duckdb", path="./s.duckdb"),
                "lake": ProfileConfig(type="trino", user="dtk"),
            }
        )
        assert isinstance(config.create_source_manager("lake"), FakeTrinoSourceManager)


class TestSourceManagerRunsNoDDL:
    """A full backend used as a hybrid source connects without creating its
    databases/schemas, so a read-only warehouse user works."""

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"type": "clickhouse", "host": "h", "port": 9000, "user": "ro", "password": "p"},
            {
                "type": "postgres",
                "host": "h",
                "port": 5432,
                "user": "ro",
                "password": "p",
                "database": "db",
            },
            {"type": "mysql", "host": "h", "port": 3306, "user": "ro", "password": "p"},
        ],
    )
    def test_full_backend_source_skips_locations(self, monkeypatch, kwargs):
        calls: list = []
        monkeypatch.setattr(
            ProfileConfig,
            "create_manager",
            lambda self, ensure_locations=True: calls.append(ensure_locations) or "mgr",
        )
        assert ProfileConfig(**kwargs).create_source_manager() == "mgr"
        assert calls == [False]

    def test_state_manager_still_creates_locations(self, monkeypatch):
        import detectkit.config.profile as profile_mod

        seen: dict = {}

        class FakeClickHouse:
            def __init__(self, **kw):
                seen.update(kw)

        monkeypatch.setattr(profile_mod, "ClickHouseDatabaseManager", FakeClickHouse)
        profile = ProfileConfig(
            type="clickhouse",
            host="h",
            port=9000,
            user="u",
            password="p",
            internal_database="tech",
            data_database="tech",
        )
        profile.create_manager()
        assert seen["ensure_locations"] is True
        profile.create_source_manager()
        assert seen["ensure_locations"] is False
