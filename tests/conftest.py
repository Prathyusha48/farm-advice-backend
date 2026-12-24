import os, socket, secrets, time, subprocess, uuid, shutil
from pathlib import Path
import pytest, pymysql


def pytest_collection_modifyitems(items):
    for item in items:
        for mark in ("live", "evaluation", "live_llm"):
            if (
                item.get_closest_marker(mark)
                and os.getenv("RUN_" + mark.upper()) != "1"
            ):
                item.add_marker(
                    pytest.mark.skip(reason="requires explicit opt-in: " + mark)
                )


@pytest.fixture(scope="session")
def mysql(tmp_path_factory):
    exe = (
        os.environ.get("TEST_MYSQLD")
        or shutil.which("mysqld")
        or ".tools/mysql/bin/mysqld.exe"
    )
    if not Path(exe).is_file():
        pytest.skip("Set TEST_MYSQLD to a MySQL 8 server executable")
    root = tmp_path_factory.mktemp("mysql")
    args = [
        str(Path(exe).resolve()),
        "--no-defaults",
        "--datadir=" + str(root / "data"),
    ]
    subprocess.run(args + ["--initialize-insecure"], check=True, timeout=100)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    pw = secrets.token_hex(24)
    init = root / "init.sql"
    init.write_text(
        f"""ALTER USER 'root'@'localhost' IDENTIFIED BY '{secrets.token_hex(24)}';
CREATE DATABASE farm_tests CHARACTER SET utf8mb4;
CREATE USER 'tester'@'127.0.0.1' IDENTIFIED BY '{pw}';
GRANT ALL ON farm_tests.* TO 'tester'@'127.0.0.1';
GRANT SHUTDOWN ON *.* TO 'tester'@'127.0.0.1';
"""
    )
    p = subprocess.Popen(
        args
        + [
            "--port=" + str(port),
            "--bind-address=127.0.0.1",
            "--mysqlx=OFF",
            "--init-file=" + init.as_posix(),
            "--console",
            *(["--no-monitor"] if os.name == "nt" else []),
        ],
        stderr=(root / "mysql.log").open("w"),
    )
    with pytest.MonkeyPatch.context() as m:
        try:
            for k, v in dict(
                MYSQL_PORT=str(port),
                MYSQL_DATABASE="farm_tests",
                MYSQL_HOST="127.0.0.1",
                MYSQL_USER="tester",
                MYSQL_PASSWORD=pw,
                WORKER_ENABLED="0",
                EXPERT_KEY=secrets.token_hex(24),
                APPROVAL_LEDGER="",
                REVIEWERS="",
                CHROMA_PATH=str(root / "vectors"),
                PYTHON_DOTENV_DISABLED="1",
            ).items():
                m.setenv(k, v)
            from backend.db import initialize

            for _ in range(150):
                if p.poll() is not None:
                    pytest.fail((root / "mysql.log").read_text()[-900:])
                try:
                    initialize()
                    break
                except pymysql.OperationalError:
                    time.sleep(0.2)
            else:
                pytest.fail("test database startup failed")
            init.unlink()
            yield
        finally:
            if p.poll() is None:
                try:
                    with pymysql.connect(
                        host="127.0.0.1",
                        port=port,
                        user="tester",
                        password=pw,
                        database="farm_tests",
                    ) as connection:
                        connection.cursor().execute("SHUTDOWN")
                    p.wait(15)
                except (pymysql.MySQLError, subprocess.TimeoutExpired):
                    p.terminate()
                    p.wait(15)


@pytest.fixture
def client(mysql, monkeypatch):
    from backend import main, rag
    from backend.db import transaction
    from fastapi.testclient import TestClient

    monkeypatch.setattr(
        rag, "request", lambda *args: pytest.fail("unexpected model call")
    )
    with transaction() as db:
        db.execute("SELECT DATABASE() AS name")
        assert db.fetchone()["name"] == "farm_tests"
        for table in [
            "advice_jobs",
            "case_events",
            "expert_versions",
            "cases",
            "knowledge_versions",
            "farmers",
        ]:
            db.execute("DELETE FROM " + table)
    with TestClient(
        main.app, headers={"Authorization": "Bearer " + str(uuid.uuid4())}
    ) as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def payload():
    return dict(
        submission_id=str(uuid.uuid4()),
        question_text="General record question",
        preferred_language="en",
        crop_type="cotton",
        created_at="2026-01-20T00:00:00Z",
    )


@pytest.fixture
def expert():
    return {"Authorization": "Bearer " + os.environ["EXPERT_KEY"]}
