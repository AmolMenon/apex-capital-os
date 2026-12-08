"""What later stages know about earlier ones: validated outputs only (never raw
model drafts), their ids, the numbers each item may legitimately carry, and a
compact digest used as prompt context."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from diligence import numbers as N
from diligence.schemas import StageOutput, Statement

DIGEST_TEXT_CHARS = 300


def _nums(*texts: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for t in texts:
        out.update(N.numbers_in(t or ""))
    return out


def rounded_forms(v: Decimal) -> set[Decimal]:
    """A computed value and its 2/3 significant-figure roundings ("27.93" -> 27.9, 28;
    0.0667 -> 0.0667, 0.067). Coarser rounding is not accepted: it would let small
    metrics "support" unrelated numbers (e.g. -0.0667 rounding to -0.1 = "10%")."""
    out = {v}
    if v != 0:
        for sig in (2, 3):
            exp = v.adjusted() - sig + 1
            out.add(v.quantize(Decimal(1).scaleb(exp)))
    return out


def _stmt_nums(s: Statement | None) -> set[Decimal]:
    if s is None:
        return set()
    return _nums(s.text, *(q.quote for q in s.evidence))


class RunState:
    def __init__(self, outputs: list[StageOutput]):
        self.outputs = {o.stage: o for o in outputs}
        self.consumer: dict | None = None     # consumer-intelligence snapshot frozen at run start
        self.ledger: dict | None = None       # normalised finance facts frozen at run start (diligence/ledger.py)
        self.numbers_by_id: dict[str, set[Decimal]] = {}
        self.global_numbers: set[Decimal] = set()
        self.seen_segments: set[int] = set()
        for o in outputs:
            self._index(o)

    def add(self, output: StageOutput) -> None:
        self.outputs[output.stage] = output
        self._index(output)

    @property
    def known_ids(self) -> set[str]:
        return set(self.numbers_by_id)

    def _index(self, o: StageOutput) -> None:
        self.seen_segments.update(int(k) for k in o.sources)
        for f in o.findings:
            self.numbers_by_id[f.id] = _stmt_nums(f.statement)
        for f in o.figures:
            self.numbers_by_id[f.id] = {Decimal(str(f.value))}
            self.global_numbers.add(Decimal(str(f.value)))
        for m in o.metrics:
            self.numbers_by_id[m.id] = set()
            if m.value is not None:
                try:
                    v = Decimal(m.value)
                except InvalidOperation:
                    continue
                self.numbers_by_id[m.id] = rounded_forms(v)
                self.global_numbers.update(rounded_forms(v))
        for s in o.market_sizes:
            self.numbers_by_id[s.id] = {Decimal(str(s.value))}
        for c in o.contradictions:
            self.numbers_by_id[c.id] = _nums(c.description, *(q.quote for q in c.evidence))
        for g in o.gaps:
            self.numbers_by_id[g.id] = set()
        for r in o.risks:
            self.numbers_by_id[r.id] = _stmt_nums(r.description)
        for x in o.objections:
            self.numbers_by_id[x.id] = _stmt_nums(x.objection)
        for c in o.competitors:
            self.numbers_by_id[c.id] = _stmt_nums(c.positioning)
        for p in o.people:
            self.numbers_by_id[p.id] = _stmt_nums(p.background)

    # ------------------------------------------------------------------ collections
    def all(self, attr: str) -> list:
        return [x for o in self.outputs.values() for x in getattr(o, attr)]

    def figures(self):
        return self.all("figures")

    def latest_metrics(self):
        for stage in ("financial", "commercial"):
            if stage in self.outputs and self.outputs[stage].metrics:
                return self.outputs[stage].metrics
        return []

    def sources(self) -> dict:
        merged = {}
        for o in self.outputs.values():
            merged.update(o.sources)
        return merged

    def company_name(self) -> str:
        intake = self.outputs.get("intake")
        for p in intake.profile if intake else []:
            if p.field == "company_name" and p.statement.basis != "unavailable":
                return p.statement.text[:120]
        return "Unnamed company"

    # ------------------------------------------------------------------ prompt digest
    def digest(self, *, include_objections: bool = False) -> str:
        lines: list[str] = []

        def clip(t: str) -> str:
            return t if len(t) <= DIGEST_TEXT_CHARS else t[: DIGEST_TEXT_CHARS - 1] + "…"

        for o in self.outputs.values():
            if o.stage == "memo":
                continue
            lines.append(f"## {o.title}")
            for p in o.profile:
                lines.append(f"- profile.{p.field} [{p.statement.basis}]: {clip(p.statement.text)}")
            for f in o.findings:
                lines.append(f"- {f.id} [{f.statement.basis}; {f.signal}; {f.importance}] {clip(f.statement.text)}")
            for f in o.figures:
                lines.append(f"- {f.id} figure {f.metric} {f.period} = {f.value:g} ({f.source_class})")
            for m in o.metrics:
                v = m.value if m.status == "computed" else f"unavailable: {', '.join(m.missing) or m.note}"
                lines.append(f"- {m.id} metric {m.name} {m.period} = {v}  [{m.formula}]")
            for s in o.market_sizes:
                lines.append(f"- {s.id} {s.kind} {s.value:g} {s.currency} {s.geography} ({s.source_type}; {s.basis})")
            for c in o.competitors:
                lines.append(f"- {c.id} competitor {c.name}: {clip(c.positioning.text)}")
            for p in o.people:
                lines.append(f"- {p.id} {p.name} ({p.role}) [{p.background.basis}]: {clip(p.background.text)}")
            for c in o.contradictions:
                lines.append(f"- {c.id} CONTRADICTION: {clip(c.description)}")
            for g in o.gaps:
                lines.append(f"- {g.id} GAP{' (critical)' if g.critical else ''}: {clip(g.item)}")
            for r in o.risks:
                lines.append(f"- {r.id} RISK {r.severity}/{r.likelihood} {r.category}: {clip(r.title)}")
            if include_objections:
                for x in o.objections:
                    lines.append(f"- {x.id} OBJECTION ({x.severity}) on {x.target_id}: {clip(x.objection.text)}")
        return "\n".join(lines) or "(no earlier stages)"
