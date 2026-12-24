from contextlib import contextmanager
import os
from pathlib import Path

import pymysql


@contextmanager
def transaction():
    connection = pymysql.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "farm"),
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE", "farm_advice"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=4,
        read_timeout=10,
        write_timeout=10,
    )
    try:
        with connection.cursor() as cursor:
            yield cursor
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize():
    with transaction() as cursor:
        cursor.execute(Path(__file__).with_name("schema.sql").read_text())
        for name in ["accounts.sql", "advice.sql"]:
            for statement in Path(__file__).with_name(name).read_text().split(";"):
                if statement.strip():
                    cursor.execute(statement)


def event(db, case, kind, actor=None, **details):
    import json

    db.execute(
        "INSERT INTO case_events(case_id,kind,at_time,expert_id,detail) VALUES (%s,%s,UTC_TIMESTAMP(6),%s,%s)",
        (case, kind, actor, json.dumps(details)),
    )
