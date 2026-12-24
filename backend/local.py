"""Launch the private Windows development instance from the project root."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".tools"
DATA = TOOLS / "mysql-data"
BIN = TOOLS / "mysql/bin/mysqld.exe"
CONFIG = TOOLS / "farm-local.json"
BOOT = TOOLS / "farm-init.sql"
PORT = 3387


def start():
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    import pymysql

    if not DATA.exists():
        subprocess.run(
            [BIN, "--no-defaults", "--initialize-insecure", f"--datadir={DATA}"],
            check=True,
        )
    if not CONFIG.exists():
        if (DATA / "farm_advice").exists():
            raise RuntimeError(
                "Restore .tools/farm-local.json for this existing database"
            )
        cfg = {k: secrets.token_hex(32) for k in ("root", "password", "expert")}
        CONFIG.write_text(json.dumps(cfg))
        (TOOLS / "expert-key.txt").write_text(cfg["expert"])
        BOOT.write_text(
            f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{cfg['root']}';\n"
            "CREATE DATABASE IF NOT EXISTS farm_advice CHARACTER SET utf8mb4;\n"
            f"CREATE USER IF NOT EXISTS 'farm'@'127.0.0.1' IDENTIFIED BY '{cfg['password']}';\n"
            "GRANT SELECT,INSERT,UPDATE,CREATE ON farm_advice.* TO 'farm'@'127.0.0.1';\n"
        )
    config = json.loads(CONFIG.read_text())
    args = [
        BIN,
        "--no-defaults",
        f"--datadir={DATA}",
        "--bind-address=127.0.0.1",
        f"--port={PORT}",
        "--mysqlx=OFF",
        "--skip-name-resolve",
        "--console",
    ]
    if BOOT.exists():
        args.append(f"--init-file={BOOT}")
    proc = None
    for _ in range(60):
        try:
            with pymysql.connect(
                host="127.0.0.1",
                port=PORT,
                user="farm",
                password=config["password"],
                database="farm_advice",
            ):
                break
        except pymysql.OperationalError as exc:
            if exc.args[0] != 2003:
                raise
            if proc is None:
                with (TOOLS / "mysql.log").open("ab") as log:
                    proc = subprocess.Popen(args, stdout=log, stderr=log)
            if proc.poll() is not None:
                raise RuntimeError("See .tools/mysql.log")
            time.sleep(1)
    else:
        raise RuntimeError("Database did not start")
    BOOT.unlink(missing_ok=True)
    os.environ.update(
        MYSQL_PORT=str(PORT),
        MYSQL_PASSWORD=config["password"],
        EXPERT_KEY=config["expert"],
    )
    sys.path.insert(0, str(ROOT))
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=os.getenv("FARM_BIND", "127.0.0.1"),
        port=int(os.getenv("FARM_PORT", "8765")),
        access_log=False,
    )


if __name__ == "__main__":
    start()
