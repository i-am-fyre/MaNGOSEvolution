"""Command line: an interactive menu, or flags for unattended runs (``python main.py --help``)."""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from typing import Dict, List, Optional

import mysql.connector

from .db import MysqlTools, Settings, ToolNotFound, connect, databases
from .engine import Options
from .provision import ProvisionError
from .formats.versions import CORES
from .migration import STEPS
from .realm import realms, update_realmd
from .runner import UI, RunConfig, run

BANNER = r"""
 ____    ____         ____  _____   ______     ___     ______
|_   \  /   _|       |_   \|_   _|.' ___  |  .'   `. .' ____ \
  |   \/   |   ,--.    |   \ | | / .'   \_| /  .-.  \| (___ \_|
  | |\  /| |  `'_\ :   | |\ \| | | |   ____ | |   | | _.____`.
 _| |_\/_| |_ // | |, _| |_\   |_\ `.___]  |\  `-'  /| \____) |
|_____||_____|\'-;__/|_____|\____|`._____.'  `.___.'  \______.'
 ________  ____   ____   ___   _____  _____  _____  _________  _____   ___   ____  _____
|_   __  ||_  _| |_  _|.'   `.|_   _||_   _||_   _||  _   _  ||_   _|.'   `.|_   \|_   _|
  | |_ \_|  \ \   / / /  .-.  \ | |    | |    | |  |_/ | | \_|  | | /  .-.  \ |   \ | |
  |  _| _    \ \ / /  | |   | | | |   _| '    ' |      | |      | | | |   | | | |\ \| |
 _| |__/ |    \ ' /   \  `-'  /_| |__/ |\ \__/ /      _| |_    _| |_\  `-'  /_| |_\   |_
|________|     \_/     `.___.'|________| `.__.'      |_____|  |_____|`.___.'|_____|\____|
"""


def print_banner() -> None:
    os.system("cls" if os.name == "nt" else "clear")
    print(BANNER)


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if not argv:
            return interactive()
        return unattended(parse_args(argv))
    except mysql.connector.Error as exc:
        print(f"\nDatabase error: {exc}\nCheck the login details and that the user may access the databases.")
    except (ToolNotFound, ProvisionError) as exc:
        print(f"\n{exc}")
    except KeyboardInterrupt:
        print("\nCancelled.")
    return 1


# ---------------------------------------------------------------------- interactive


def _ask(prompt: str, default: str) -> str:
    return input(f"{prompt} [default: {default}]: ").strip() or default


def interactive() -> int:
    print_banner()
    while True:
        print("Select one of the following options:")
        for version in range(4):
            available = "" if STEPS[version] else "   (not available yet)"
            print(f"  {version + 1}. M{version} ({CORES[version].client}) to M{version + 1} "
                  f"({CORES[version + 1].client}){available}")
        print("  q. Quit\n")
        choice = input("Enter choice: ").strip().lower()
        if choice == "q":
            print("Bye!")
            return 0
        if choice in ("1", "2", "3", "4"):
            source = int(choice) - 1
            if STEPS[source] is None:
                print(f"\nM{source} to M{source + 1} is not supported yet - sorry!\n")
                continue
            return _interactive_run(source)
        print("\nInvalid choice!\n")


def _interactive_run(source: int) -> int:
    target = source + 1
    print()
    settings = Settings(
        user=_ask("Enter MySQL username", "mangos"),
        password=getpass.getpass("Enter MySQL password [default: mangos]: ") or "mangos",
        host=_ask("Enter MySQL host", "127.0.0.1"),
        port=int(_ask("Enter MySQL port", "3306")),
    )
    source_db = _ask(f"Character database to migrate ({CORES[source].name})", f"character{source}")
    source_world = _ask(f"{CORES[source].name} world database (to recognise renumbered items)", f"mangos{source}")
    world_db = _ask(f"{CORES[target].name} world database (must already be installed)", f"mangos{target}")
    target_db = _ask(f"Name for the new {CORES[target].name} character database", f"character{target}_migrated")

    conn = connect(settings)
    exists = target_db in databases(conn)
    conn.close()
    use_existing = False
    ui = UI(interactive=True)
    if exists:
        if not ui.confirm(f"{target_db} already exists. Migrate into it? (it must be empty)"):
            return 1
        use_existing = True
    backup = ui.confirm(f"Back up {source_db} first?", default=True)
    keep_talents = getattr(STEPS[source], "offers_keep_talents", False) and ui.confirm(
        "Keep the talents that still fit the new talent trees? (default: reset all talents, as Blizzard did)")
    keep_items = ui.confirm(f"Keep items the new expansion removed, by adding them to {world_db}? (default: "
                            "remove them and mail their owners the sell price)")

    config = RunConfig(settings=settings, source_version=source, target_version=target, source_db=source_db,
                       target_db=target_db, world_dbs={source: source_world, target: world_db},
                       use_existing_target=use_existing, backup=backup,
                       options=Options(keep_talents=keep_talents, keep_removed_items=keep_items))
    code = run(config, ui)
    if code == 0 and ui.confirm("\nUpdate the realm database too (account expansion and character counts)?"):
        realmd_db = _ask("Realm database", "realmd")
        conn = connect(settings)
        try:
            for realm_id, name in realms(conn, realmd_db):
                print(f"  {realm_id}. {name}")
            realm_id = int(_ask(f"Realm id the {CORES[target].name} server uses", str(target + 1)))
            raised, rows = update_realmd(conn, MysqlTools(settings), realmd_db, target_db, realm_id, target)
            print(f"Raised the expansion of {raised} accounts; updated {rows} realm character counts.")
        finally:
            conn.close()
    return code


# ---------------------------------------------------------------------- unattended


def parse_args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="Move a MaNGOS character database to the next expansion's core. "
                    "Run without arguments for the interactive menu.")
    p.add_argument("--from", dest="source", type=int, required=True, choices=range(0, 4),
                   help="core of the source database (0 = MaNGOS Zero ... 3 = MaNGOS Three)")
    p.add_argument("--to", dest="target", type=int, required=True, choices=range(1, 5),
                   help="core to migrate to (1 = MaNGOS One ... 4 = MaNGOS Four)")
    p.add_argument("--source-chars", required=True, help="character database to migrate (only read)")
    p.add_argument("--target-chars", required=True, help="character database to create for the new core")
    p.add_argument("--world", action="append", default=[], metavar="[VERSION=]DB",
                   help="world database of the target core (default mangos<version>); "
                        "repeat as 1=mangos1 2=mangos2 when migrating several steps")
    p.add_argument("--source-world", help="world database of the source core, used to recognise items "
                                          "that were renumbered (default mangos<version>)")
    p.add_argument("--use-existing", action="store_true",
                   help="migrate into an existing, empty character database instead of creating one")
    p.add_argument("--db-repo", action="append", default=[], metavar="VERSION=PATH",
                   help="local copy of a core's official database repo (otherwise cloned into ./migrate)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=3306)
    p.add_argument("--user", default="mangos")
    p.add_argument("--password", help="MySQL password (or set MANGOS_EVO_PASSWORD; asked for if neither)")
    p.add_argument("--mysql-bin", help="folder containing mysql and mysqldump")
    p.add_argument("--no-backup", action="store_true", help="skip the mysqldump backup of the source")
    p.add_argument("--dry-run", action="store_true", help="only run the pre-flight checks and write the report")
    p.add_argument("--yes", action="store_true", help="continue after pre-flight warnings without asking")
    p.add_argument("--ignore-online", action="store_true",
                   help="continue although characters are flagged online (stale flag after a crash)")
    p.add_argument("--allow-broken-items", action="store_true", help="leave out items with corrupt data")
    p.add_argument("--highest-title-only", action="store_true",
                   help="grant only the title of the highest PvP rank (default: every rank up to it)")
    p.add_argument("--keep-talents", action="store_true",
                   help="keep the talents that still fit the new talent trees and refund the rest "
                        "(default: reset all talents)")
    p.add_argument("--keep-removed-items", action="store_true",
                   help="keep items the new core removed by copying their templates from the source world "
                        "database into the target world database (default: remove them and mail the owner "
                        "the sell price)")
    p.add_argument("--realmd", help="after migrating, update this realm database (accounts, character counts)")
    p.add_argument("--realm-id", type=int, help="realmlist id of the new core's realm (with --realmd)")
    p.add_argument("--no-progress", action="store_true", help="no progress bars")
    args = p.parse_args(argv)
    if args.target <= args.source:
        p.error("--to must be higher than --from")
    if args.realmd and args.realm_id is None:
        p.error("--realmd needs --realm-id")
    return args


def _pairs(values: List[str], default_key: Optional[int], what: str) -> Dict[int, str]:
    result: Dict[int, str] = {}
    for value in values:
        if "=" in value:
            key, _, val = value.partition("=")
            result[int(key)] = val
        elif default_key is not None:
            result[default_key] = value
        else:
            raise SystemExit(f"{what} needs VERSION=VALUE when migrating several steps")
    return result


def _can_prompt() -> bool:
    """Whether someone can answer a question on the console.

    On Windows the null device (input from NUL, as schedulers and some tools start programs)
    also counts as a terminal for isatty(), and getpass() then waits for an answer forever.
    """
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    import ctypes
    import msvcrt
    try:
        mode = ctypes.c_uint32()
        return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()),
                                                          ctypes.byref(mode)))
    except (OSError, ValueError, AttributeError):
        return False


def unattended(args: argparse.Namespace) -> int:
    password = args.password or os.environ.get("MANGOS_EVO_PASSWORD")
    can_prompt = _can_prompt()
    if password is None:
        if can_prompt:
            password = getpass.getpass("MySQL password: ")
        else:
            print("No MySQL password given (--password or MANGOS_EVO_PASSWORD); trying the default \"mangos\".")
            password = "mangos"
    settings = Settings(host=args.host, port=args.port, user=args.user, password=password, bin_dir=args.mysql_bin)
    single = args.target if args.target - args.source == 1 else None
    world_dbs = _pairs(args.world, single, "--world")
    if args.source_world:
        world_dbs[args.source] = args.source_world
    config = RunConfig(
        settings=settings, source_version=args.source, target_version=args.target,
        source_db=args.source_chars, target_db=args.target_chars,
        world_dbs=world_dbs,
        use_existing_target=args.use_existing,
        repo_paths=_pairs(args.db_repo, single, "--db-repo"),
        backup=not args.no_backup, dry_run=args.dry_run,
        options=Options(all_rank_titles=not args.highest_title_only, ignore_online=args.ignore_online,
                        allow_broken_items=args.allow_broken_items, keep_talents=args.keep_talents,
                        keep_removed_items=args.keep_removed_items, progress=not args.no_progress),
    )
    ui = UI(interactive=can_prompt, assume_yes=args.yes)
    code = run(config, ui)
    if code == 0 and args.realmd and not args.dry_run:
        conn = connect(settings)
        try:
            raised, rows = update_realmd(conn, MysqlTools(settings), args.realmd, args.target_chars,
                                         args.realm_id, args.target)
            print(f"Raised the expansion of {raised} accounts; updated {rows} realm character counts.")
        finally:
            conn.close()
    return code
