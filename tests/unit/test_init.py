"""Tests for `dtk init` project scaffolding (run_init)."""

import pytest

from detectkit.cli.commands.init import run_init
from detectkit.config.metric_config import MetricConfig


@pytest.mark.parametrize(
    "db_type", ["clickhouse", "postgres", "mysql", "mariadb", "duckdb", "sqlite"]
)
def test_init_scaffolds_expected_tree(tmp_path, db_type):
    run_init("demo", str(tmp_path), db_type=db_type)
    root = tmp_path / "demo"

    assert (root / "detectkit_project.yml").is_file()
    assert (root / "profiles.yml").is_file()
    assert (root / "README.md").is_file()
    assert (root / "metrics" / "example_cpu_usage.yml").is_file()
    assert (root / "sql" / ".gitkeep").is_file()
    # incidents/ is scaffolded with an example labels file
    assert (root / "incidents").is_dir()
    assert (root / "incidents" / "example_cpu_usage.yml").is_file()


def test_init_mariadb_profile_validates_and_uses_mysql_shape(tmp_path):
    """MariaDB reuses the MySQL profile shape, just with ``type: mariadb``."""
    from detectkit.config.profile import ProfilesConfig

    run_init("demo", str(tmp_path), db_type="mariadb")
    profiles_path = tmp_path / "demo" / "profiles.yml"
    text = profiles_path.read_text()
    assert "type: mariadb" in text

    config = ProfilesConfig.from_yaml(profiles_path)
    dev = config.get_profile("dev")
    assert dev.type == "mariadb"
    assert dev.get_internal_location() == "detectkit"
    assert dev.get_data_location() == "analytics"


@pytest.mark.parametrize("db_type", ["clickhouse", "postgres", "mysql", "mariadb"])
def test_init_scaffold_carries_commented_duckdb_example(tmp_path, db_type):
    """Every scaffold ships a commented duckdb example, and the file with the
    commented block present still parses."""
    from detectkit.config.profile import ProfilesConfig

    run_init("demo", str(tmp_path), db_type=db_type)
    profiles_path = tmp_path / "demo" / "profiles.yml"
    text = profiles_path.read_text()
    assert "type: duckdb" in text
    # The example is commented out, not an active profile.
    assert all(line.lstrip().startswith("#") for line in text.splitlines() if "duckdb" in line)
    ProfilesConfig.from_yaml(profiles_path)


def test_init_example_metric_is_valid(tmp_path):
    run_init("demo", str(tmp_path), db_type="clickhouse")
    metric_path = tmp_path / "demo" / "metrics" / "example_cpu_usage.yml"
    config = MetricConfig.from_yaml_file(metric_path)
    assert config.name == "example_cpu_usage"


def test_init_example_incidents_file_parses(tmp_path):
    from detectkit.autotune.labels import parse_labels_file

    run_init("demo", str(tmp_path), db_type="clickhouse")
    incidents_path = tmp_path / "demo" / "incidents" / "example_cpu_usage.yml"
    labels = parse_labels_file(incidents_path, interval_seconds=60, metric_name="example_cpu_usage")
    # one interval + one point in the shipped example
    assert len(labels.intervals) == 1
    assert len(labels.points) == 1


def test_init_refuses_existing_directory(tmp_path):
    (tmp_path / "demo").mkdir()
    run_init("demo", str(tmp_path), db_type="clickhouse")
    # nothing scaffolded into the pre-existing dir
    assert not (tmp_path / "demo" / "detectkit_project.yml").exists()


def test_init_server_backends_mark_the_example_query_as_a_placeholder(tmp_path):
    run_init("demo", str(tmp_path), db_type="postgres")
    text = (tmp_path / "demo" / "metrics" / "example_cpu_usage.yml").read_text()
    assert "PLACEHOLDER" in text and "--db-type duckdb" in text


def test_init_duckdb_runs_as_is_and_the_report_shows_the_spike(tmp_path, monkeypatch):
    """Issue #152: `dtk init --db-type duckdb` → `dtk run --report` works with no setup."""
    pytest.importorskip("duckdb")
    import json

    from click.testing import CliRunner

    from detectkit.cli.main import cli
    from detectkit.config.profile import ProfilesConfig

    run_init("demo", str(tmp_path), db_type="duckdb")
    root = tmp_path / "demo"
    profiles = ProfilesConfig.from_yaml(root / "profiles.yml")
    assert profiles.get_profile("dev").type == "duckdb"
    # The other backends stay commented examples.
    assert "# Example ClickHouse profile" in (root / "profiles.yml").read_text()

    monkeypatch.chdir(root)
    monkeypatch.delenv("MATTERMOST_WEBHOOK_URL", raising=False)
    res = CliRunner().invoke(cli, ["run", "--select", "example_cpu_usage", "--report", "--json"])
    assert res.exit_code == 0, res.output
    html = (root / "reports" / "example_cpu_usage.html").read_text()
    assert "example_cpu_usage" in html
    summary = json.loads(res.stdout.strip().splitlines()[-1])
    assert summary["metrics"][0]["status"] == "success"


def test_init_sqlite_runs_as_is_end_to_end_and_resumes(tmp_path, monkeypatch):
    """Issue #133: `dtk init --db-type sqlite` -> `dtk run` (load, detect, alert) with no
    setup and no extra; the series is a recursive CTE in SQLite itself."""
    import json
    import sqlite3

    from click.testing import CliRunner

    from detectkit.cli.main import cli
    from detectkit.config.profile import ProfilesConfig

    run_init("demo", str(tmp_path), db_type="sqlite")
    root = tmp_path / "demo"
    profiles = ProfilesConfig.from_yaml(root / "profiles.yml")
    assert profiles.get_profile("dev").type == "sqlite"
    assert "# Example ClickHouse profile" in (root / "profiles.yml").read_text()

    monkeypatch.chdir(root)
    monkeypatch.delenv("MATTERMOST_WEBHOOK_URL", raising=False)
    args = ["run", "--select", "example_cpu_usage", "--json"]
    res = CliRunner().invoke(cli, args)
    assert res.exit_code == 0, res.output
    summary = json.loads(res.stdout.strip().splitlines()[-1])
    assert summary["metrics"][0]["status"] == "success"

    def counts():
        con = sqlite3.connect(root / "detectkit.sqlite")
        try:
            return {
                t: con.execute(f"SELECT count(*) FROM main.{t}").fetchone()[0]
                for t in ("_dtk_datapoints", "_dtk_detections", "_dtk_alert_states")
            }
        finally:
            con.close()

    first = counts()
    assert first["_dtk_datapoints"] > 300
    assert first["_dtk_detections"] > 100
    con = sqlite3.connect(root / "detectkit.sqlite")
    assert (
        con.execute("SELECT count(*) FROM _dtk_detections WHERE is_anomaly = 1").fetchone()[0] > 0
    )
    con.close()

    # Second run resumes: nothing is duplicated, the run still succeeds.
    res2 = CliRunner().invoke(cli, args)
    assert res2.exit_code == 0, res2.output
    second = counts()
    assert second["_dtk_datapoints"] >= first["_dtk_datapoints"]
    assert second["_dtk_detections"] >= first["_dtk_detections"]
    assert second["_dtk_datapoints"] - first["_dtk_datapoints"] <= 2  # at most a new interval
