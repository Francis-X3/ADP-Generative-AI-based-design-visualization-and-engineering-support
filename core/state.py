"""Versioned project state and call log.

One Project holds everything the agents build (configuration, tree, spec, ...), a timeline of
every change (who, what, why) and a log of every call between agents.
Saved as two files per session:
  design.json  - shared design: every agent (now and later ones) reads and writes this
  log.jsonl    - the orchestrator's decisions and calls, kept apart from the design
No models, no Streamlit, no prompts: other blocks read and write this.
"""
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, field_validator

Status = Literal["draft", "approved", "needs_recheck"]
# The two ways in (generalised 2026-12-13): an assembly of several parts (BOM tree, the user picks one part),
# or one part (no tree: purpose -> spec).
EntryPath = Literal["assembly", "part"]

# Which sections are built from which. A change re-checks everything downstream, however far.
# Target order (A): config -> tree (BOM tree) -> spec (the picked part) -> process -> cad -> fea
# shortcut: "bom" is still v1's method comparison for the picked part; the process specialist
# replaces it in step (e).
# 2026-12-16 (user): CAD before manufacturing. "bom" keeps its name in saved sessions; the app calls it
# Manufacturing: the methods are compared for the approved shape.
NOT_NEEDED = {"spec": {"size_limit", "finish"}}    # missing = no limit / no finish, never asked for

DEPENDS_ON = {"config": [], "tree": ["config"], "spec": ["tree"], "cad": ["spec"], "bom": ["cad"]}


# Functions told about every logged event, e.g. the app's one-line progress display. Set by the app only.
listeners: list[Callable[["Event"], None]] = []


def downstream(section: str) -> list[str]:
    """Every section built on this one, directly or through others (e.g. config -> bom -> spec -> ...)."""
    found = []
    for name, deps in DEPENDS_ON.items():
        if section in deps and name not in found:
            found += [name] + [n for n in downstream(name) if n not in found]
    return found


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Change(BaseModel):
    """One entry on the design timeline."""
    version: int
    section: str
    field: str
    old: Any = None
    new: Any = None
    by: str   # which agent made the change, e.g. "spec_specialist"
    why: str
    at: str


class Event(BaseModel):
    """One call in the info flow, e.g. orchestrator -> bom_specialist."""
    at: str
    caller: str
    callee: str
    action: str
    detail: str = ""


class Project(BaseModel):
    id: str
    path: EntryPath | None = None          # None = not known yet (the orchestrator asks or guesses)
    version: int = 0
    sections: dict[str, dict[str, Any]] = {name: {} for name in DEPENDS_ON}
    status: dict[str, Status] = {name: "draft" for name in DEPENDS_ON}
    timeline: list[Change] = []
    log: list[Event] = []

    @field_validator("path", mode="before")
    @classmethod
    def _old_path(cls, path):            # sessions saved before 2026-12-13 called the assembly path "drone"
        return "assembly" if path == "drone" else path

    def set(self, section: str, field: str, value: Any, by: str, why: str) -> None:
        """Change one value. Never overwrites history: the old value stays on the timeline."""
        if section not in DEPENDS_ON:
            raise ValueError(f"unknown section {section!r}, expected one of {list(DEPENDS_ON)}")
        if not why.strip():
            raise ValueError("every change needs a reason")
        old = self.sections[section].get(field)
        if old == value:
            return
        self.version += 1
        self.sections[section][field] = value
        self.timeline.append(Change(version=self.version, section=section, field=field,
                                    old=old, new=value, by=by, why=why, at=_now()))
        # Changing approved work needs the user's re-approval, and so does everything built on it.
        if self.status[section] == "approved":
            self.status[section] = "needs_recheck"
        for name in downstream(section):
            if self.status[name] != "draft":
                self.status[name] = "needs_recheck"
        self.record(by, "state", "set", f"{section}.{field} = {value!r} ({why})")

    def choose_path(self, path: EntryPath, by: str, why: str) -> None:
        """Which way in this session takes. Logged like every other decision."""
        if path != self.path:
            self.path = path
            self.record(by, "state", "path", f"{path} ({why})")

    def missing(self, section: str) -> list[str]:
        """Fields still marked 'missing'. An empty section counts as missing everything. A field in NOT_NEEDED
        may stay missing: it means 'no limit' (user 2026-12-16: the size limit only when they name a space)."""
        data = self.sections[section]
        if not data:
            return ["everything (nothing written yet)"]
        return [f for f, v in data.items() if isinstance(v, dict) and v.get("status") == "missing"
                and f not in NOT_NEEDED.get(section, ())]

    def approve(self, section: str, by: str = "user") -> None:
        """User approval. Only complete work can be approved, and only after what it is built on."""
        if todo := self.missing(section):
            raise ValueError(f"{section!r} can't be approved, still missing: {', '.join(todo)}")
        waiting = [d for d in DEPENDS_ON[section] if self.status[d] != "approved"]
        if waiting:
            raise ValueError(f"approve {waiting} before {section!r}")
        self.status[section] = "approved"
        self.record(by, "state", "approve", section)

    def record(self, caller: str, callee: str, action: str, detail: str = "") -> None:
        """Add one call to the info-flow log."""
        self.log.append(Event(at=_now(), caller=caller, callee=callee, action=action, detail=detail))
        # Live trace in the app's window: log.jsonl is only saved after a message, so a stuck call was invisible.
        print(f"[{self.id}] {caller} -> {callee} [{action}] {' '.join(detail.split())[:200]}", flush=True)
        for listen in listeners:
            listen(self.log[-1])

    def save(self, root: str = "sessions") -> Path:
        """Two files: design.json is shared by every agent, log.jsonl only records the calls."""
        folder = Path(root) / self.id
        folder.mkdir(parents=True, exist_ok=True)
        # Written whole, then swapped in: the page reads these while a background turn saves (2026-12-14).
        _write(folder / "design.json", self.model_dump_json(indent=2, exclude={"log"}))
        # shortcut: log is rewritten on every save, switch to append-only if it grows to many MB
        _write(folder / "log.jsonl", "".join(e.model_dump_json() + "\n" for e in self.log))
        return folder

    @classmethod
    def load(cls, project_id: str, root: str = "sessions") -> "Project":
        """Every agent loads the same design.json, so they all work on one shared design."""
        folder = Path(root) / project_id
        project = cls.model_validate_json((folder / "design.json").read_text(encoding="utf-8"))
        for name in DEPENDS_ON:                 # a session saved before a stage existed still opens
            project.sections.setdefault(name, {})
            project.status.setdefault(name, "draft")
        log = folder / "log.jsonl"
        if log.exists():
            project.log = [Event.model_validate_json(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return project
