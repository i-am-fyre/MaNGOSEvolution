"""Run a migration from start to end: checks, backup, new database, copy, validation, report."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List

from .backup import backup_database
from .db import MysqlTools, Settings, connect, databases, schema
from .engine import (Context, Options, Step, check_target_empty, migrate, plan_tables, prepare_target_session,
                     start_snapshot)
from .formats.versions import CORES
from .migration import steps_between
from .provision import create_character_database, ensure_repo, repo_revision
from .report import Problem, Report, errors
from .validate import check_world_database, describe_version, detect_character_version, postflight


@dataclass
class RunConfig:
    settings: Settings
    source_version: int
    target_version: int
    source_db: str
    target_db: str
    #: world database of each target core, by version (default ``mangos<version>``)
    world_dbs: Dict[int, str] = field(default_factory=dict)
    #: migrate into an existing, empty character database instead of creating one
    use_existing_target: bool = False
    #: local copies of the official database repos, by version (cloned into repo_dir if missing)
    repo_paths: Dict[int, str] = field(default_factory=dict)
    repo_dir: str = "migrate"
    backup: bool = True
    backup_dir: str = "backup"
    report_dir: str = "reports"
    dry_run: bool = False
    options: Options = field(default_factory=Options)


class UI:
    """Console interaction; with ``interactive=False`` questions are answered by ``assume_yes``."""

    def __init__(self, interactive: bool = True, assume_yes: bool = False):
        self.interactive = interactive
        self.assume_yes = assume_yes

    def info(self, text: str = "") -> None:
        print(text)

    def confirm(self, question: str, default: bool = False) -> bool:
        if self.assume_yes:
            return True
        if not self.interactive:
            return default
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not answer else answer in ("y", "yes")


def run(config: RunConfig, ui: UI) -> int:
    """Migrate ``config.source_db`` step by step; returns a process exit code."""
    steps = steps_between(config.source_version, config.target_version)
    missing = [config.source_version + i for i, s in enumerate(steps) if s is None]
    if missing:
        ui.info("Not supported yet: " + ", ".join(f"M{v} to M{v + 1}" for v in missing) + ".")
        return 1
    source_db = config.source_db
    for index, step in enumerate(steps):
        last = index == len(steps) - 1
        target_db = config.target_db if last else f"{config.target_db}_m{step.target_version}"
        code = StepRun(step, config, source_db, target_db, config.use_existing_target and last, ui).run()
        if code != 0 or config.dry_run:
            return code
        source_db = target_db
    return 0


class StepRun:
    def __init__(self, step: Step, cfg: RunConfig, source_db: str, target_db: str, use_existing: bool, ui: UI):
        self.step, self.cfg, self.ui = step, cfg, ui
        self.source_db, self.target_db, self.use_existing = source_db, target_db, use_existing
        s, t = step.source_version, step.target_version
        self.world_db = cfg.world_dbs.get(t, f"mangos{t}")
        self.source_world_db = cfg.world_dbs.get(s, f"mangos{s}")
        self.report = Report(f"MaNGOS Evolution: {CORES[s].label} to {CORES[t].label}")
        self.report.details.update({
            "Source character database": source_db,
            "Target character database": target_db,
            "Target world database": self.world_db,
            "Source world database": self.source_world_db,
        })

    def run(self) -> int:
        s, t = self.step.source_version, self.step.target_version
        self.ui.info(f"\n== {CORES[s].label} -> {CORES[t].label}: {self.source_db} -> {self.target_db}")
        connections = []
        try:
            return self._run(connections)
        finally:
            for conn in connections:
                try:
                    conn.close()
                except Exception:
                    pass

    def _show(self, problems: List[Problem]) -> None:
        for problem in problems:
            self.ui.info(f"  {problem}")

    def _stop(self, outcome: str, code: int = 1) -> int:
        self.report.outcome = outcome
        self.report.finished = time.time()
        path = self.report.write(self.cfg.report_dir, self.step.name)
        self.ui.info(f"\n{outcome[0].upper()}{outcome[1:]}. Report: {path}")
        return code

    def _run(self, connections: list) -> int:
        step, cfg, report, ui = self.step, self.cfg, self.report, self.ui
        t = step.target_version
        admin = connect(cfg.settings)
        connections.append(admin)

        problems = _check_databases(admin, step, self.source_db, self.target_db, self.world_db, self.use_existing)
        report.preflight = problems
        if errors(problems):
            self._show(problems)
            return self._stop("stopped: wrong or missing database")

        source_schema = schema(admin, self.source_db)
        source = connect(cfg.settings)
        connections.append(source)
        start_snapshot(source)
        ctx = Context(source, None, self.source_db, self.target_db, self.world_db, report, cfg.options,
                      source_schema)
        if self.source_world_db in databases(admin) and not check_world_database(
                admin, self.source_world_db, step.source_version):
            ctx.source_world_db = self.source_world_db
        else:
            problems.append(Problem("warning", f"world database `{self.source_world_db}` of "
                                               f"{CORES[step.source_version].label} not found: items that were "
                                               "renumbered in the new core cannot be recognised and are removed"))
        ui.info("Pre-flight checks ...")
        report.preflight = problems + step.prepare(ctx)
        self._show(report.preflight)
        if errors(report.preflight):
            return self._stop("stopped by the pre-flight checks")
        if not report.preflight:
            ui.info("  all checks passed")
        if cfg.dry_run:
            return self._stop("dry run: pre-flight checks only", code=0)
        if any(p.level == "warning" for p in report.preflight) and not ui.confirm("Continue anyway?"):
            return self._stop("cancelled after the pre-flight checks")

        try:
            tools = MysqlTools(cfg.settings)
            if cfg.backup:
                report.details["Backup"] = str(backup_database(tools, self.source_db, cfg.backup_dir, ui.info))
        except Exception as exc:
            ui.info(f"  {exc}")
            return self._stop(f"stopped: the backup failed ({exc})")
        if not self.use_existing:
            try:
                repo = ensure_repo(t, cfg.repo_dir, cfg.repo_paths.get(t), log=ui.info)
                report.details["Database scripts"] = f"{repo} (revision {repo_revision(repo)})"
                create_character_database(admin, tools, self.target_db, repo, log=ui.info)
            except Exception as exc:
                ui.info(f"  {exc}")
                if self.target_db in databases(admin):
                    ui.info(f"The half-created database {self.target_db} can be dropped.")
                return self._stop(f"stopped: could not create {self.target_db} ({exc})")

        ctx.target = connect(cfg.settings, self.target_db)
        connections.append(ctx.target)
        prepare_target_session(ctx.target)
        ctx.target_schema = schema(admin, self.target_db)
        found = detect_character_version(ctx.target_schema)
        if found != t:
            report.preflight.append(Problem("error", f"`{self.target_db}` is {describe_version(found)}, "
                                                     f"not {CORES[t].label}"))
            self._show(report.preflight[-1:])
            return self._stop("stopped: the target database has the wrong version")
        plans = plan_tables(step, source_schema, ctx.target_schema)
        not_empty = check_target_empty(ctx, plans)
        if not_empty:
            report.preflight += not_empty
            self._show(not_empty)
            return self._stop("stopped: the target database is not empty")

        ui.info("Copying tables ...")
        try:
            migrate(step, ctx, plans, log=ui.info)
        except Exception as exc:
            self.ui.info(f"\nMigration failed: {exc}")
            self.ui.info(f"The database {self.target_db} is incomplete; drop it before trying again.")
            return self._stop(f"failed: {exc}", code=2)

        ui.info("Checking the result ...")
        expected = step.expected_orphans(ctx) if hasattr(step, "expected_orphans") else {}
        report.postflight = postflight(ctx, t, expected)
        self._show(report.postflight)
        if errors(report.postflight):
            return self._stop("migrated, but the checks found problems: do not use this database yet", code=2)
        source.rollback()
        return self._stop(f"migrated into {self.target_db}", code=0)


def _check_databases(admin, step: Step, source_db, target_db, world_db, use_existing) -> List[Problem]:
    s, t = step.source_version, step.target_version
    existing = databases(admin)
    problems: List[Problem] = []
    if source_db not in existing:
        problems.append(Problem("error", f"database `{source_db}` does not exist"))
    else:
        found = detect_character_version(schema(admin, source_db))
        if found != s:
            problems.append(Problem("error", f"`{source_db}` is {describe_version(found)}, not a "
                                             f"{CORES[s].label} character database"))
    if world_db not in existing:
        problems.append(Problem("error", f"world database `{world_db}` does not exist; install the "
                                         f"{CORES[t].label} world database first"))
    else:
        problems += check_world_database(admin, world_db, t)
    if use_existing and target_db not in existing:
        problems.append(Problem("error", f"database `{target_db}` does not exist"))
    if not use_existing and target_db in existing:
        problems.append(Problem("error", f"database `{target_db}` already exists. Choose a new name, or "
                                         "migrate into it with --use-existing if it is empty"))
    return problems
