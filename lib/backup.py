"""Back up a database with mysqldump before anything is migrated."""
from __future__ import annotations

import time
from pathlib import Path

from .db import MysqlTools


def backup_database(tools: MysqlTools, database: str, backup_dir: str = "backup", log=print) -> Path:
    folder = Path(backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{database}-{time.strftime('%Y%m%d-%H%M%S')}.sql"
    log(f"Backing up {database} to {path} ...")
    try:
        tools.dump_database(database, path)
    except Exception:
        if path.exists():
            path.unlink()
        raise
    if path.stat().st_size == 0:
        path.unlink()
        raise RuntimeError(f"mysqldump wrote an empty backup of {database}")
    return path
