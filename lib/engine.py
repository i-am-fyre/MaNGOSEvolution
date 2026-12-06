"""The schema-driven copy engine.

The engine reads the tables and columns of the source and the target character database
and copies every table that exists in both, column by column.  A migration step only
describes what is special about its version change (a :class:`Rule` per table), so tables
that did not change need no code at all.

Actions:

* ``copy``     copy the columns both tables share, optionally through a transform
* ``replace``  like copy, but first empty the target table (for tables the new core seeds)
* ``skip``     do not copy (the reason goes into the report)
* ``fold``     not copied as a table; its data was merged into another table by the step
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from tqdm import tqdm

from .db import Schema, count_rows, q
from .report import Problem, Report

COPY, REPLACE, SKIP, FOLD = "copy", "replace", "skip", "fold"
NOT_MIGRATED, NEW_TABLE = "not migrated", "new"

BATCH_ROWS = 1000
BATCH_BYTES = 4 * 1024 * 1024
COMMIT_ROWS = 20000
TEMPORAL_TYPES = ("date", "datetime", "timestamp", "time", "year")


class MigrationError(RuntimeError):
    pass


@dataclass
class Rule:
    action: str = COPY
    reason: str = ""
    #: ``transform(row, ctx)`` returns the row to write (it may change it in place) or None to drop it
    transform: Optional[Callable] = None
    #: target-only columns the transform fills in
    provides: Tuple[str, ...] = ()
    #: source-only columns the transform uses, with what became of them
    consumes: Dict[str, str] = field(default_factory=dict)
    #: columns whose contents the transform rewrites, with how (for the report)
    converts: Dict[str, str] = field(default_factory=dict)
    #: source-only columns left out on purpose, with why (for the report)
    drops: Dict[str, str] = field(default_factory=dict)


@dataclass
class Options:
    #: grant every PvP rank title up to the highest rank reached (False: only the highest)
    all_rank_titles: bool = True
    #: continue although characters are flagged online (the flag can be stale after a crash)
    ignore_online: bool = False
    #: continue although some items have corrupt data (they are left out)
    allow_broken_items: bool = False
    #: keep the talents that fit the new core's talent trees instead of resetting all of them
    keep_talents: bool = False
    #: copy item templates the new world database lacks from the old one (writes to the new
    #: world database) instead of removing those items and refunding their sell price
    keep_removed_items: bool = False
    batch_rows: int = BATCH_ROWS
    progress: bool = True


class Context:
    """Everything a step needs while it runs."""

    def __init__(self, source, target, source_db: str, target_db: str, world_db: str,
                 report: Report, options: Options, source_schema: Schema):
        self.source = source            # connection used for reading (one consistent snapshot)
        self.target = target            # connection used for writing (None until provisioned)
        self.source_db = source_db
        self.target_db = target_db
        self.world_db = world_db        # the target core's world database
        self.source_world_db: Optional[str] = None   # the source core's world database, if installed
        self.report = report
        self.options = options
        self.source_schema = source_schema
        self.target_schema: Schema = {}
        self.state: dict = {}           # data the step prepared
        self.table = ""                 # table currently being copied

    def drop(self, reason: str, key=None) -> None:
        """Record that the current row is not carried over; returns None for ``return ctx.drop(...)``."""
        self.report.drop(self.table, reason, key)
        return None

    def note(self, text: str) -> None:
        self.report.note(self.table, text)

    def src(self, table: str) -> str:
        return f"{q(self.source_db)}.{q(table)}"

    def dst(self, table: str) -> str:
        return f"{q(self.target_db)}.{q(table)}"


class Step:
    """One version change, e.g. MaNGOS Zero -> MaNGOS One. Subclasses fill in ``rules``."""

    source_version: int
    target_version: int
    rules: Dict[str, Rule]

    @property
    def name(self) -> str:
        return f"m{self.source_version}tom{self.target_version}"

    def prepare(self, ctx: Context) -> List[Problem]:
        """Read what the transforms need and check the source; must not write anything."""
        return []

    def finalize(self, ctx: Context) -> None:
        """Runs after all tables are copied (for rows the migration adds itself)."""


@dataclass
class TablePlan:
    table: str
    action: str
    reason: str
    rule: Optional[Rule] = None
    columns: List[str] = field(default_factory=list)          # target columns to insert
    select: List[str] = field(default_factory=list)           # source columns to read
    dropped: List[str] = field(default_factory=list)
    defaulted: List[str] = field(default_factory=list)


def plan_tables(step: Step, source: Schema, target: Schema) -> List[TablePlan]:
    plans = []
    for table in sorted(set(source) | set(target)):
        rule = step.rules.get(table)
        if table not in target:
            if rule and rule.action in (SKIP, FOLD):
                plans.append(TablePlan(table, rule.action, rule.reason, rule))
            else:
                plans.append(TablePlan(table, NOT_MIGRATED, "the new core has no table with this name", rule))
            continue
        if table not in source:
            plans.append(TablePlan(table, NEW_TABLE, "new in this core; left as the official setup created it", rule))
            continue
        rule = rule or Rule()
        if rule.action in (SKIP, FOLD):
            plans.append(TablePlan(table, rule.action, rule.reason, rule))
            continue
        src_cols = [c.name for c in source[table]]
        tgt_cols = [c.name for c in target[table]]
        columns = [c for c in tgt_cols if c in src_cols or c in rule.provides]
        plans.append(TablePlan(
            table, rule.action, rule.reason, rule,
            columns=columns,
            select=src_cols,
            dropped=[c for c in src_cols if c not in tgt_cols and c not in rule.consumes],
            defaulted=[c for c in tgt_cols if c not in columns],
        ))
    return plans


def check_target_empty(ctx: Context, plans: Sequence[TablePlan]) -> List[Problem]:
    problems = []
    for plan in plans:
        if plan.action != COPY:
            continue
        rows = count_rows(ctx.target, ctx.target_db, plan.table)
        if rows:
            problems.append(Problem("error", f"target table `{plan.table}` already has {rows} rows; "
                                             "the target character database must be empty"))
    return problems


def _select_list(ctx: Context, plan: TablePlan) -> str:
    types = {c.name: c.type.lower() for c in ctx.source_schema[plan.table]}
    parts = []
    for name in plan.select:
        if types.get(name, "").startswith(TEMPORAL_TYPES):
            # read dates as text so zero dates ('0000-00-00') survive the round trip
            parts.append(f"CAST({q(name)} AS CHAR) AS {q(name)}")
        else:
            parts.append(q(name))
    return ", ".join(parts)


def _size(values) -> int:
    return sum(len(v) if isinstance(v, (str, bytes, bytearray)) else 8 for v in values)


def copy_table(ctx: Context, plan: TablePlan) -> None:
    result = ctx.report.table(plan.table)
    rule = plan.rule or Rule()
    transform = rule.transform
    ctx.table = plan.table
    total = count_rows(ctx.source, ctx.source_db, plan.table)

    write = ctx.target.cursor()
    if plan.action == REPLACE:
        write.execute(f"DELETE FROM {ctx.dst(plan.table)}")
    insert = (f"INSERT INTO {ctx.dst(plan.table)} ({', '.join(q(c) for c in plan.columns)}) "
              f"VALUES ({', '.join(['%s'] * len(plan.columns))})")

    read = ctx.source.cursor(dictionary=True, buffered=False)
    read.execute(f"SELECT {_select_list(ctx, plan)} FROM {ctx.src(plan.table)}")
    bar = tqdm(total=total, desc=f"  {plan.table}", unit="row", leave=False, disable=not ctx.options.progress)
    batch: list = []
    batch_bytes = 0
    since_commit = 0

    def flush():
        nonlocal batch, batch_bytes, since_commit
        if batch:
            write.executemany(insert, batch)
            result.written += len(batch)
            since_commit += len(batch)
            batch, batch_bytes = [], 0
        if since_commit >= COMMIT_ROWS:
            ctx.target.commit()
            since_commit = 0

    try:
        while True:
            rows = read.fetchmany(ctx.options.batch_rows)
            if not rows:
                break
            for row in rows:
                result.read += 1
                if transform is not None:
                    try:
                        row = transform(row, ctx)
                    except Exception as exc:  # name the row so the problem can be found
                        first = plan.select[0]
                        raise MigrationError(f"{plan.table} row {first}={row.get(first)}: {exc}") from exc
                    if row is None:
                        continue
                values = tuple(row[c] for c in plan.columns)
                batch.append(values)
                batch_bytes += _size(values)
                if len(batch) >= ctx.options.batch_rows or batch_bytes >= BATCH_BYTES:
                    flush()
            bar.update(len(rows))
        flush()
        ctx.target.commit()
    finally:
        bar.close()
        read.close()
        write.close()


def migrate(step: Step, ctx: Context, plans: Sequence[TablePlan], log=print) -> None:
    """Copy every table according to ``plans`` (the step must already be prepared)."""
    for plan in plans:
        result = ctx.report.table(plan.table)
        result.action = plan.action
        result.reason = result.reason or plan.reason
        result.columns_dropped = plan.dropped
        if plan.rule:
            result.columns_dropped_why = {c: why for c, why in plan.rule.drops.items() if c in plan.dropped}
        result.columns_defaulted = plan.defaulted
        if plan.rule:
            result.columns_changed = dict(plan.rule.converts)
            result.columns_changed.update({c: f"used for {what}" for c, what in plan.rule.consumes.items()})
        if plan.action in (COPY, REPLACE):
            copy_table(ctx, plan)
            dropped = sum(result.dropped.values())
            log(f"  {plan.table:<32} {result.written:>9} rows" + (f"  ({dropped} not carried over)" if dropped else ""))
        elif plan.action in (SKIP, FOLD, NOT_MIGRATED):
            if plan.table in ctx.source_schema:
                result.read = count_rows(ctx.source, ctx.source_db, plan.table)
    ctx.table = ""
    step.finalize(ctx)
    ctx.target.commit()


def start_snapshot(conn) -> None:
    """Read the whole source from one consistent point in time."""
    cur = conn.cursor()
    cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
    cur.close()


def prepare_target_session(conn) -> None:
    cur = conn.cursor()
    # strict: refuse values that do not fit instead of silently cutting them;
    # NO_AUTO_VALUE_ON_ZERO: keep ids of 0 instead of generating new ones
    cur.execute("SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION,NO_AUTO_VALUE_ON_ZERO'")
    cur.execute("SET SESSION FOREIGN_KEY_CHECKS = 0")
    cur.close()
