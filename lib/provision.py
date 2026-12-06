"""Create an empty character database for the target core from its official database repo.

This follows the core's own InstallDatabases.sh: load Character/Setup/characterLoadDB.sql,
then apply the .sql files directly inside Character/Updates/<OLDRELEASE> and
Character/Updates/<RELEASE>, in name order.  The update scripts check db_version
themselves, so re-applying one is harmless.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from .db import MysqlTools, q
from .formats.versions import DATABASE_REPOS

SETUP_FILE = Path("Character") / "Setup" / "characterLoadDB.sql"


class ProvisionError(RuntimeError):
    pass


def ensure_repo(version: int, repo_dir: str = "migrate", repo_path: Optional[str] = None,
                update: bool = True, log=print) -> Path:
    """Return a local copy of the core's database repo, cloning or updating it as needed."""
    if repo_path:
        path = Path(repo_path)
    else:
        path = Path(repo_dir) / f"m{version}db"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            log(f"Downloading {DATABASE_REPOS[version]} ...")
            _git(["clone", "--depth", "1", DATABASE_REPOS[version], str(path)])
        elif update and (path / ".git").exists():
            try:
                _git(["-C", str(path), "pull", "--ff-only"])
            except ProvisionError as exc:
                log(f"  could not update {path} ({exc}); using it as it is")
    if not (path / SETUP_FILE).exists():
        raise ProvisionError(f"{path} does not look like a MaNGOS database repo (no {SETUP_FILE})")
    return path


def repo_revision(path: Path) -> str:
    try:
        return _git(["-C", str(path), "rev-parse", "--short", "HEAD"]).strip()
    except ProvisionError:
        return "unknown"


def _git(args: List[str]) -> str:
    try:
        result = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ProvisionError("git is not installed") from exc
    if result.returncode != 0:
        raise ProvisionError(result.stderr.decode("utf-8", "replace").strip())
    return result.stdout.decode("utf-8", "replace")


def release_folders(repo: Path) -> Tuple[str, str]:
    """The OLDRELEASE and RELEASE folders the official installer applies."""
    script = repo / "InstallDatabases.sh"
    if script.exists():
        text = script.read_text(encoding="utf-8", errors="replace")
        old = re.search(r'^OLDRELEASE="?([^"\s]+)"?', text, re.M)
        new = re.search(r'^RELEASE="?([^"\s]+)"?', text, re.M)
        if old and new:
            return old.group(1), new.group(1)
    releases = sorted((p.name for p in (repo / "Character" / "Updates").glob("Rel*") if p.is_dir()),
                      key=lambda name: int(re.sub(r"\D", "", name) or 0))
    if len(releases) < 2:
        raise ProvisionError(f"cannot tell which update folders to apply in {repo}")
    return releases[-2], releases[-1]


def update_files(repo: Path) -> List[Path]:
    files: List[Path] = []
    for folder in release_folders(repo):
        files += sorted((repo / "Character" / "Updates" / folder).glob("*.sql"))
    return files


def create_character_database(conn, tools: MysqlTools, name: str, repo: Path, log=print) -> None:
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE {q(name)}")
    cur.close()
    log(f"Created database {name}; loading {SETUP_FILE.as_posix()} ...")
    tools.run_sql_file(name, repo / SETUP_FILE)
    for path in update_files(repo):
        log(f"  applying {path.parent.name}/{path.name}")
        tools.run_sql_file(name, path)
