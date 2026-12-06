"""What a migration did, written as Markdown (for people) and JSON (for tools)."""
from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

MAX_EXAMPLES = 20


@dataclass
class Problem:
    level: str          # "error" stops the migration, "warning" needs confirmation
    text: str

    def __str__(self) -> str:
        return f"[{self.level.upper()}] {self.text}"


def errors(problems: List[Problem]) -> List[Problem]:
    return [p for p in problems if p.level == "error"]


@dataclass
class TableResult:
    name: str
    action: str = ""
    reason: str = ""
    read: int = 0
    written: int = 0
    added: int = 0                                   # rows created by the migration itself
    dropped: Counter = field(default_factory=Counter)
    examples: Dict[str, list] = field(default_factory=dict)
    notes: Counter = field(default_factory=Counter)
    columns_dropped: List[str] = field(default_factory=list)
    columns_dropped_why: Dict[str, str] = field(default_factory=dict)
    columns_defaulted: List[str] = field(default_factory=list)
    columns_changed: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "action": self.action, "reason": self.reason, "read": self.read, "written": self.written,
            "added": self.added, "dropped": dict(self.dropped), "examples": self.examples,
            "notes": dict(self.notes), "columns_dropped": self.columns_dropped,
            "columns_dropped_why": self.columns_dropped_why,
            "columns_defaulted": self.columns_defaulted, "columns_changed": self.columns_changed,
        }


class Report:
    def __init__(self, title: str):
        self.title = title
        self.details: Dict[str, str] = {}
        self.preflight: List[Problem] = []
        self.postflight: List[Problem] = []
        self.tables: Dict[str, TableResult] = {}
        self.started = time.time()
        self.finished: Optional[float] = None
        self.outcome = "not run"

    def table(self, name: str) -> TableResult:
        if name not in self.tables:
            self.tables[name] = TableResult(name)
        return self.tables[name]

    def drop(self, table: str, reason: str, key=None) -> None:
        result = self.table(table)
        result.dropped[reason] += 1
        if key is not None:
            examples = result.examples.setdefault(reason, [])
            if len(examples) < MAX_EXAMPLES:
                examples.append(key if isinstance(key, (int, str)) else list(key))

    def note(self, table: str, text: str) -> None:
        self.table(table).notes[text] += 1

    # ------------------------------------------------------------------ output

    def to_dict(self) -> dict:
        return {
            "title": self.title, "outcome": self.outcome, "details": self.details,
            "started": _stamp(self.started), "finished": _stamp(self.finished),
            "preflight": [vars(p) for p in self.preflight],
            "postflight": [vars(p) for p in self.postflight],
            "tables": {name: t.to_dict() for name, t in sorted(self.tables.items())},
        }

    def to_markdown(self) -> str:
        lines = [f"# {self.title}", ""]
        lines.append(f"**Outcome:** {self.outcome}  ")
        for key, value in self.details.items():
            lines.append(f"**{key}:** {value}  ")
        lines.append(f"**Started:** {_stamp(self.started)}  ")
        lines.append(f"**Finished:** {_stamp(self.finished)}")
        lines.append("")

        for heading, problems in (("Pre-flight checks", self.preflight), ("Post-migration checks", self.postflight)):
            lines += [f"## {heading}", ""]
            lines += [f"- {p}" for p in problems] or ["- All checks passed."]
            lines.append("")

        lines += ["## Tables", "", "| Table | Action | Read | Written | Not carried over | Why / notes |",
                  "|---|---|---:|---:|---:|---|"]
        for name, t in sorted(self.tables.items()):
            why = t.reason
            extra = []
            if t.added:
                extra.append(f"{t.added} rows added")
            extra += [f"{text} ({n})" for text, n in t.notes.items()]
            if extra:
                why = "; ".join(([why] if why else []) + extra)
            lines.append(f"| `{name}` | {t.action} | {t.read} | {t.written} | {sum(t.dropped.values())} | {why} |")
        lines.append("")

        dropped = [(n, t) for n, t in sorted(self.tables.items()) if t.dropped]
        if dropped:
            lines += ["## Rows not carried over", ""]
            for name, t in dropped:
                for reason, count in t.dropped.most_common():
                    sample = t.examples.get(reason)
                    sample_text = f" (e.g. {', '.join(map(str, sample[:5]))})" if sample else ""
                    lines.append(f"- `{name}`: {count} - {reason}{sample_text}")
            lines.append("")

        changed = [(n, t) for n, t in sorted(self.tables.items())
                   if t.columns_dropped or t.columns_defaulted or t.columns_changed]
        if changed:
            lines += ["## Column changes", ""]
            for name, t in changed:
                parts = []
                if t.columns_changed:
                    parts.append("converted: " + ", ".join(f"`{c}` ({how})" for c, how in t.columns_changed.items()))
                if t.columns_dropped:
                    parts.append("not in the new core: " + ", ".join(
                        f"`{c}`" + (f" ({t.columns_dropped_why[c]})" if c in t.columns_dropped_why else "")
                        for c in t.columns_dropped))
                if t.columns_defaulted:
                    parts.append("new, left at default: " + ", ".join(f"`{c}`" for c in t.columns_defaulted))
                lines.append(f"- `{name}`: " + "; ".join(parts))
            lines.append("")
        return "\n".join(lines)

    def write(self, folder: str, name: str) -> Path:
        out = Path(folder)
        out.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.started)) + f"-{name}"
        md_path = out / f"{stem}.md"
        md_path.write_text(self.to_markdown(), encoding="utf-8")
        (out / f"{stem}.json").write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        return md_path


def _stamp(moment: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment)) if moment else "-"
