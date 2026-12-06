"""Database access: connections, schema introspection and the mysql/mysqldump tools."""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set

import mysql.connector


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "mangos"
    password: str = "mangos"
    #: folder containing mysql/mysqldump (or the MariaDB equivalents); found automatically if empty
    bin_dir: Optional[str] = None


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool
    default: Optional[str]
    extra: str


Schema = Dict[str, List[Column]]


def connect(settings: Settings, database: Optional[str] = None):
    return mysql.connector.connect(
        host=settings.host,
        port=settings.port,
        user=settings.user,
        password=settings.password,
        database=database,
        charset="utf8mb4",
        use_unicode=True,
        autocommit=False,
    )


def q(name: str) -> str:
    """Quote an identifier (database, table or column name)."""
    return "`" + name.replace("`", "``") + "`"


def databases(conn) -> Set[str]:
    cur = conn.cursor()
    cur.execute("SHOW DATABASES")
    names = {row[0] for row in cur.fetchall()}
    cur.close()
    return names


def schema(conn, database: str) -> Schema:
    cur = conn.cursor()
    cur.execute(
        "SELECT c.TABLE_NAME, c.COLUMN_NAME, c.COLUMN_TYPE, c.IS_NULLABLE, c.COLUMN_DEFAULT, c.EXTRA "
        "FROM information_schema.COLUMNS c JOIN information_schema.TABLES t "
        "  ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME "
        "WHERE c.TABLE_SCHEMA = %s AND t.TABLE_TYPE = 'BASE TABLE' "
        "ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION",
        (database,),
    )
    result: Schema = {}
    for table, column, ctype, nullable, default, extra in cur.fetchall():
        result.setdefault(table, []).append(Column(column, ctype, nullable == "YES", default, extra or ""))
    cur.close()
    return result


def count_rows(conn, database: str, table: str) -> int:
    cur = conn.cursor()
    cur.execute(f"SELECT COUNT(*) FROM {q(database)}.{q(table)}")
    (count,) = cur.fetchone()
    cur.close()
    return int(count)


def query(conn, sql: str, params=()) -> list:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return rows


class ToolNotFound(RuntimeError):
    pass


class SqlFileError(RuntimeError):
    pass


# Where MySQL/MariaDB command-line tools usually live on Windows.
_WINDOWS_TOOL_DIRS = [
    r"C:\Program Files\MariaDB*\bin",
    r"C:\Program Files\MySQL\MySQL Server*\bin",
    r"C:\Program Files (x86)\MariaDB*\bin",
    r"C:\xampp\mysql\bin",
    r"C:\wamp64\bin\mysql\mysql*\bin",
]


def _option_value(value) -> str:
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


class MysqlTools:
    """Runs the ``mysql`` and ``mysqldump`` command-line clients.

    The credentials go into a temporary option file instead of the command line, so the
    password never shows up in the process list or shell history.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.mysql = self._find(("mysql", "mariadb"))
        self.mysqldump = self._find(("mysqldump", "mariadb-dump"))

    def _find(self, names) -> str:
        candidates: List[str] = []
        if self.settings.bin_dir:
            candidates.append(self.settings.bin_dir)
        candidates.extend(os.environ.get("PATH", "").split(os.pathsep))
        if os.name == "nt":
            for pattern in _WINDOWS_TOOL_DIRS:
                candidates.extend(sorted(glob.glob(pattern), reverse=True))
        for name in names:
            for folder in candidates:
                found = shutil.which(name, path=folder) if folder else None
                if found:
                    return found
        raise ToolNotFound(
            f"Could not find {' or '.join(names)}. Install the MySQL/MariaDB client tools "
            f"or pass --mysql-bin with the folder that contains them.")

    @contextmanager
    def _options_file(self) -> Iterator[str]:
        s = self.settings
        handle = tempfile.NamedTemporaryFile("w", suffix=".cnf", delete=False, encoding="utf-8")
        try:
            handle.write("[client]\n")
            handle.write(f"host={_option_value(s.host)}\n")
            handle.write(f"port={int(s.port)}\n")
            handle.write(f"user={_option_value(s.user)}\n")
            handle.write(f"password={_option_value(s.password)}\n")
            handle.close()
            yield handle.name
        finally:
            handle.close()
            try:
                os.unlink(handle.name)
            except OSError:
                pass

    def run_sql_file(self, database: str, path: Path) -> None:
        with self._options_file() as options, open(path, "rb") as sql:
            result = subprocess.run(
                [self.mysql, f"--defaults-extra-file={options}", "--default-character-set=utf8mb4", database],
                stdin=sql, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()
            raise SqlFileError(f"{path}: {message}")

    def dump_database(self, database: str, out_path: Path) -> None:
        with self._options_file() as options, open(out_path, "wb") as out:
            result = subprocess.run(
                [self.mysqldump, f"--defaults-extra-file={options}", "--single-transaction", "--routines",
                 "--triggers", "--hex-blob", "--default-character-set=utf8mb4", database],
                stdout=out, stderr=subprocess.PIPE)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(f"mysqldump of {database} failed: {message}")
