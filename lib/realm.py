"""Optional: let the shared realm (account) database know about the migrated characters.

All MaNGOS cores share one realmd database, so accounts do not need migrating.  Two things
may need updating: the expansion an account may play (account.expansion: 0 = 1.12,
1 = 2.4.3, 2 = 3.3.5a ...) and the per-realm character counts shown in the realm list.
"""
from __future__ import annotations

from typing import List, Tuple

from .backup import backup_database
from .db import MysqlTools, q, query


def realms(conn, realmd_db: str) -> List[Tuple[int, str]]:
    return [(int(i), n) for i, n in query(conn, f"SELECT id, name FROM {q(realmd_db)}.realmlist ORDER BY id")]


def update_realmd(conn, tools: MysqlTools, realmd_db: str, chars_db: str, realm_id: int, expansion: int,
                  backup_dir: str = "backup", log=print) -> Tuple[int, int]:
    """Raise account.expansion for owners of migrated characters and refresh realmcharacters.

    Returns (accounts whose expansion was raised, realmcharacters rows written).
    """
    backup_database(tools, realmd_db, backup_dir, log)
    cur = conn.cursor()
    cur.execute(
        f"UPDATE {q(realmd_db)}.account SET expansion = %s "
        f"WHERE expansion < %s AND id IN (SELECT DISTINCT account FROM {q(chars_db)}.characters)",
        (expansion, expansion))
    raised = cur.rowcount
    cur.execute(
        f"INSERT INTO {q(realmd_db)}.realmcharacters (realmid, acctid, numchars) "
        f"SELECT %s, account, LEAST(COUNT(*), 255) FROM {q(chars_db)}.characters GROUP BY account "
        "ON DUPLICATE KEY UPDATE numchars = VALUES(numchars)",
        (realm_id,))
    written = cur.rowcount
    conn.commit()
    cur.close()
    return raised, written
