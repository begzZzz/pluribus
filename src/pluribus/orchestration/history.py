"""Demands on disk (1.0): closing the app loses nothing, and each demand has its own history.

One folder per demand, in the app's data folder: `demanda.json` plus the images as PNG.
The text of requests that were already answered is not kept (it repeats memory files); the
answers, votes, plan and result are. Everything stays on this PC.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import zlib
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from pluribus.files import write_atomic
from pluribus.orchestration.brain import AreaLevel, BrainEntry, BrainIndex
from pluribus.orchestration.consensus import Verdict, Vote, tally
from pluribus.orchestration.feed import team_feed
from pluribus.orchestration.plan import Plan, PlanParse, PlanStep, StepKind
from pluribus.orchestration.sensitive import SensitiveFinding, SensitiveKind, find_sensitive, same_value, sensitive_values
from pluribus.orchestration.session import (
    FINISHED_PHASES, BoardEntry, DemandSession, Package, Phase, Purpose,
)
from pluribus.orchestration.usage import Spent

log = logging.getLogger(__name__)
FORMAT = 1
_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


class HistoryError(RuntimeError):
    pass


@dataclass(frozen=True)
class DemandRecord:
    demand_id: str
    title: str
    created: str
    updated: str
    finished: str        # "" while in progress
    status: str
    automatic: bool
    ias: tuple[str, ...]
    saved_note: str = ""


def new_id(when: datetime) -> str:
    return f"{when:%Y%m%d-%H%M%S}-{os.urandom(2).hex()}"


# ----- session <-> plain data ---------------------------------------------------------------------

def session_to_dict(session: DemandSession) -> dict:
    plan = session.plan
    parse = session.last_plan_parse
    return {
        "demand": session.demand, "team": session.team, "ceo": session.ceo_id, "max_rounds": session.max_rounds,
        "text_only": session.text_only, "by_hand": list(session.by_hand), "revision_author": session._revision_author,
        "phase": session.phase.value, "counter": session._counter, "round": session.round_number,
        "artifact": session.artifact,
        "index": [{"path": e.path, "area": e.area, "title": e.title, "level": e.level.value,
                   "primary": e.is_primary_context} for e in session.index.shareable()],
        "plan": None if plan is None else {
            "summary": plan.summary, "reviewers": list(plan.reviewers), "final": plan.final_step,
            "steps": [{"id": s.step_id, "ia": s.platform_id, "task": s.task, "kind": s.kind.value,
                       "files": list(s.files), "confirm": list(s.confirm_files), "uses": list(s.uses)}
                      for s in plan.steps]},
        "parse": None if parse is None else {"errors": list(parse.errors), "warnings": list(parse.warnings)},
        "packages": [{"id": p.package_id, "purpose": p.purpose.value, "ia": p.platform_id,
                      "text": "" if p.answered else p.text, "files": list(p.files),
                      "findings": [[f.kind.value, f.line, f.masked] for f in p.findings],
                      "step": p.step_id, "round": p.round_number, "approved": p.approved, "released": p.released,
                      "answered": p.answered, "images": list(p.images)} for p in session.packages()],
        "board": [{"purpose": e.purpose.value, "ia": e.platform_id, "text": e.text, "step": e.step_id,
                   "round": e.round_number, "verdict": e.verdict.value if e.verdict else None,
                   "image": e.image_png is not None, "notes": e.notes, "problem": e.problem}
                  for e in session.board],
        "spent": [asdict(entry) for entry in session.spent],
        "advice": list(session.advice) if session.advice else None,
        "selected": session._selected, "pending": session._pending, "results": session._results,
        "guidance": [list(one) for one in session.guidance], "edited": session.edited,
        "image_marks": {key: zlib.crc32(session.image(key)) for key in session.image_ids()},      # one may be replaced
        "images": list(session._images), "extra_images": list(session._extra_images),
        "votes": {str(number): {pid: {"verdict": v.verdict.value, "critiques": list(v.critiques),
                                      "suggestions": list(v.suggestions)} for pid, v in votes.items()}
                  for number, votes in session._votes.items()},
    }


def session_from_dict(data: dict, read_file: Callable[[str], str], images: dict[str, bytes]) -> DemandSession:
    index = BrainIndex(tuple(BrainEntry(e["path"], e["area"], e["title"], AreaLevel(e["level"]), e["primary"])
                             for e in data["index"]))
    session = DemandSession(data["demand"], data["team"], data["ceo"], index, read_file,
                            max_rounds=data["max_rounds"], text_only=data["text_only"],
                            by_hand=tuple(data.get("by_hand", ())))
    session._revision_author = data.get("revision_author")
    session.phase = Phase(data["phase"])
    session._counter, session.round_number = data["counter"], data["round"]
    session.artifact = data["artifact"]
    raw = data["plan"]
    if raw is not None:
        session.plan = Plan(raw["summary"], tuple(
            PlanStep(s["id"], s["ia"], s["task"], StepKind(s["kind"]), tuple(s["files"]), tuple(s["confirm"]),
                     tuple(s["uses"])) for s in raw["steps"]), tuple(raw["reviewers"]), raw["final"])
    if data["parse"] is not None:
        errors = tuple(data["parse"]["errors"])
        session.last_plan_parse = PlanParse(None if errors else session.plan, errors,
                                            tuple(data["parse"]["warnings"]))
    for p in data["packages"]:
        session._packages[p["id"]] = Package(
            p["id"], Purpose(p["purpose"]), p["ia"], p["text"], tuple(p["files"]),
            tuple(SensitiveFinding(SensitiveKind(k), line, masked) for k, line, masked in p["findings"]),
            p["step"], p["round"], p["approved"], p["released"], p["answered"], tuple(p["images"]))
    session._images = {key: images[key] for key in data["images"] if key in images}
    session._extra_images = {key: images[key] for key in data["extra_images"] if key in images}
    for number, e in enumerate(data["board"], start=1):
        session._board.append(BoardEntry(
            number, Purpose(e["purpose"]), e["ia"], e["text"], e["step"], e["round"],
            Verdict(e["verdict"]) if e["verdict"] else None,
            images.get(e["step"]) if e["image"] else None, e["notes"], e["problem"]))
    session.guidance = [(int(at), str(text)) for at, text in data.get("guidance", ())]
    session.edited = data.get("edited") is True
    _restore_warnings(session)
    session.spent = [Spent(**entry) for entry in data.get("spent", ())]     # older demands have none
    session.advice = tuple(data["advice"]) if data.get("advice") else None
    session._selected = {key: list(value) for key, value in data["selected"].items()}
    session._pending = {key: list(value) for key, value in data["pending"].items()}
    session._results = dict(data["results"])
    session._votes = {int(number): {pid: Vote(Verdict(v["verdict"]), tuple(v["critiques"]), tuple(v["suggestions"]))
                                    for pid, v in votes.items()} for number, votes in data["votes"].items()}
    if session.plan is not None and session.round_number in session._votes:
        session.result = tally(session._votes[session.round_number], session.plan.reviewers)
    return session


def _restore_warnings(session: DemandSession) -> None:
    """Which of the user's data was already allowed, and the values that are not stored with the warnings."""
    session._own(*session.wishes)
    packages = session.packages()
    if any(package.findings and package.approved for package in packages):
        session._cleared |= {same_value(value) for value in sensitive_values(session.demand)}
    for package in packages:
        if package.findings and not package.answered:
            found = find_sensitive(package.text)
            if package.purpose in (Purpose.REVIEW, Purpose.REVISION):     # older versions also stopped for what an IA made up
                found = session.stops(package.text)
            session._packages[package.package_id] = replace(package, findings=found)


# ----- the folder -----------------------------------------------------------------------------------

class DemandStore:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    def save(self, demand_id: str, session: DemandSession, created: str, now: datetime, status: str,
             automatic: bool, finished: str = "", saved_note: str = "") -> None:
        if not _ID.match(demand_id):
            raise HistoryError("Identificador de demanda inválido.")
        folder = self.folder / demand_id
        folder.mkdir(parents=True, exist_ok=True)
        for image_id in session.image_ids():
            target = folder / f"imagem-{image_id}.png"
            png = session.image(image_id)
            if not target.exists() or target.stat().st_size != len(png) or target.read_bytes() != png:     # may be replaced
                write_atomic(target, png, ".imagem-")
        used = dict.fromkeys(session.team[p.platform_id] for p in session.packages() if p.released)
        first = session.demand.strip().splitlines()[0]
        data = {"format": FORMAT, "title": first if len(first) <= 90 else first[:89].rstrip() + "…",
                "created": created, "updated": now.isoformat(timespec="seconds"), "finished": finished,
                "status": status, "automatic": automatic, "ias": list(used), "saved_note": saved_note,
                "session": session_to_dict(session)}
        write_atomic(folder / "demanda.json", json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"), ".demanda-")

    def _read(self, demand_id: str) -> dict:
        if not _ID.match(demand_id or ""):
            raise HistoryError("Demanda desconhecida.")
        try:
            data = json.loads((self.folder / demand_id / "demanda.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HistoryError("Não foi possível ler esta demanda.") from None
        if type(data) is not dict or data.get("format") != FORMAT:
            raise HistoryError("Esta demanda foi salva por outra versão do Pluribus.")
        return data

    def record(self, demand_id: str) -> DemandRecord:
        data = self._read(demand_id)
        if any(type(data.get(key)) is not str for key in ("created", "updated", "finished", "status", "saved_note")):
            raise HistoryError("Os dados desta demanda estão incompletos.")
        try:
            return DemandRecord(demand_id, str(data["title"]), data["created"], data["updated"], data["finished"],
                                data["status"], data["automatic"] is True, tuple(data["ias"]), data["saved_note"])
        except (KeyError, TypeError):
            raise HistoryError("Os dados desta demanda estão incompletos.") from None

    def list(self, limit: int = 100) -> tuple[DemandRecord, ...]:
        """Newest first. A damaged demand is skipped, never deleted."""
        if not self.folder.is_dir():
            return ()
        records = []
        for path in self.folder.iterdir():
            if _ID.match(path.name):
                try:
                    records.append(self.record(path.name))
                except HistoryError:
                    log.warning("Demanda ilegível no histórico: %s", path.name)
        return tuple(sorted(records, key=lambda record: record.updated, reverse=True)[:limit])

    def load(self, demand_id: str, read_file: Callable[[str], str]) -> DemandSession:
        data = self._read(demand_id)
        images = {}
        for path in (self.folder / demand_id).glob("imagem-*.png"):
            images[path.stem.removeprefix("imagem-")] = path.read_bytes()
        try:
            session = session_from_dict(data["session"], read_file, images)
            if session.plan is None and session.phase is not Phase.PLANNING:
                raise ValueError("sem plano")
            if type(session.artifact) not in (str, type(None)) or any(type(r) is not str for r in session._results.values()):
                raise ValueError("entrega que não é texto")
            find_sensitive(session.demand)          # and everything that the screen will read
            team_feed(session)
            return session
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HistoryError("Os dados desta demanda estão danificados.") from None

    def remove(self, demand_id: str) -> None:
        """Out of the list, into the `removidas` folder beside it; nothing is destroyed."""
        self._read(demand_id)
        target = self.folder / "removidas"
        target.mkdir(exist_ok=True)
        shutil.move(str(self.folder / demand_id), target / demand_id)


def is_finished(session: DemandSession) -> bool:
    return session.phase in FINISHED_PHASES
