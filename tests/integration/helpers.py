"""Shared setup for the integration tests (they need a real MySQL/MariaDB server).

Environment:
    MEVO_TEST_DB=1                 enable the integration tests
    MEVO_DB_HOST / _PORT / _USER / _PASSWORD   server login (default 127.0.0.1:3306 mangos/mangos)
    MEVO_DB_REPO_0 .. _4           local copies of mangoszero/database .. mangosfour/database
                                   (default: cloned into ./migrate); a step's test is skipped
                                   unless the repos it needs are given
    MEVO_WORLD_0 .. _4             world databases (default mangos0 .. mangos4; only read)
    MEVO_MYSQL_BIN                 folder with mysql/mysqldump if they are not on PATH
    MEVO_KEEP=1                    keep the test databases for inspection

Every database the tests create starts with ``mevo_test_``, and only those are dropped.
"""
import os
import time

import pytest

from lib.db import MysqlTools, Settings, connect, databases, q, schema
from lib.provision import create_character_database, ensure_repo

PREFIX = "mevo_test_"

requires_db = pytest.mark.skipif(not os.environ.get("MEVO_TEST_DB"), reason="set MEVO_TEST_DB=1 to run")


def settings() -> Settings:
    return Settings(
        host=os.environ.get("MEVO_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("MEVO_DB_PORT", "3306")),
        user=os.environ.get("MEVO_DB_USER", "mangos"),
        password=os.environ.get("MEVO_DB_PASSWORD", "mangos"),
        bin_dir=os.environ.get("MEVO_MYSQL_BIN"),
    )


def repo(version: int):
    return ensure_repo(version, repo_path=os.environ.get(f"MEVO_DB_REPO_{version}"), update=False, log=lambda *_: None)


def world_db(version: int) -> str:
    return os.environ.get(f"MEVO_WORLD_{version}", f"mangos{version}")


def new_name(kind: str) -> str:
    return f"{PREFIX}{kind}_{time.strftime('%H%M%S')}_{os.getpid()}"


def create_db(version: int, name: str) -> None:
    assert name.startswith(PREFIX)
    s = settings()
    conn = connect(s)
    try:
        create_character_database(conn, MysqlTools(s), name, repo(version), log=lambda *_: None)
    finally:
        conn.close()


def drop_db(name: str) -> None:
    assert name.startswith(PREFIX), "the tests only ever drop their own databases"
    if os.environ.get("MEVO_KEEP"):
        return
    conn = connect(settings())
    try:
        if name in databases(conn):
            cur = conn.cursor()
            cur.execute(f"DROP DATABASE {q(name)}")
            cur.close()
    finally:
        conn.close()


_TEXT = ("char", "varchar", "text", "tinytext", "mediumtext", "longtext", "blob", "longblob")


class Inserter:
    """Insert rows giving only the interesting columns; other NOT NULL columns get 0 or ''."""

    def __init__(self, conn, database: str):
        self.conn = conn
        self.database = database
        self.schema = schema(conn, database)

    def __call__(self, table: str, **values):
        row = dict(values)
        for col in self.schema[table]:
            if col.name in row or col.nullable or col.default is not None or "auto_increment" in col.extra:
                continue
            row[col.name] = "" if col.type.lower().startswith(_TEXT) else 0
        names = list(row)
        cur = self.conn.cursor()
        cur.execute(f"INSERT INTO {q(self.database)}.{q(table)} ({', '.join(q(n) for n in names)}) "
                    f"VALUES ({', '.join(['%s'] * len(names))})", [row[n] for n in names])
        cur.close()
