"""The five specialists as standalone agents (M6). Each runs on its own and inside the diligence workflow.

* `specialist_deal`, `specialist_financial`, `specialist_market` run their own stages with the stage engine. Given a
  run_id they receive that run's validated earlier stages and frozen snapshots; standalone, they analyse the deal's
  documents. They never write.
* `specialist_consumer` reads the run's frozen consumer-evidence snapshot (it needs a run_id).
* `specialist_investment` needs a run_id: it re-runs the synthesis stages (risks, red team, memo) on top of the run's
  earlier stages and synthesises the other four specialists' reports.

Every specialist returns a SpecialistReport (specialists/schemas.py): items with basis, confidence and citations,
review points, and a log. Tool calls are capped (max_tool_calls) and logged by the agent runtime.
"""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from agent_runtime.agent import Agent
from agent_runtime.errors import ToolError
from agent_runtime.schemas import AgentInput, AgentOutput
from diligence.engine import StageEngine
from diligence.playbook import STAGE_ORDER, load_playbook
from diligence.schemas import StageOutput
from diligence.state import RunState
from specialists import build as SB
from specialists.schemas import SpecialistReport

READ_TOOLS = frozenset({"search_documents", "get_segment", "diligence_run", "scan_documents", "document_segments"})


class SpecialistJobInput(AgentInput):
    playbook_id: str = Field(default="consumer", pattern=r"^[a-z][a-z0-9_]{1,40}$")
    run_id: Optional[str] = Field(default=None, pattern=r"^[0-9a-f\-]{36}$")


class SpecialistJobOutput(AgentOutput):
    report: SpecialistReport


class SpecialistAgent(Agent):
    version = "1.0.0"
    input_model = SpecialistJobInput
    output_model = SpecialistJobOutput
    allowed_tools = READ_TOOLS
    max_tool_calls = 400
    key: str = ""

    def _run_ctx(self, ctx, inp):
        if not inp.run_id:
            return load_playbook(inp.playbook_id), {}, None, None, "standalone"
        run = ctx.tool("diligence_run", run_id=inp.run_id)
        outputs = {s: StageOutput.model_validate(o) for s, o in run["stages"].items()}
        return load_playbook(run["playbook_id"]), outputs, run.get("consumer"), run.get("ledger"), run["run_id"]

    def _stages(self, ctx, playbook, outputs, consumer, ledger, stages) -> dict[str, StageOutput]:
        first = min(STAGE_ORDER.index(s) for s in stages)
        state = RunState([o for s, o in outputs.items() if STAGE_ORDER.index(s) < first])
        state.consumer, state.ledger = consumer, ledger
        mine = {}
        for s in stages:
            ctx.check_cancelled()
            out = StageEngine(llm=ctx.llm, tool=ctx.tool, playbook=playbook, state=state).run(s)
            state.add(out)
            mine[s] = out
            ctx.log("specialist_stage_completed", specialist=self.key, stage=s, findings=len(out.findings))
        return mine

    def run(self, ctx, inp: SpecialistJobInput) -> SpecialistJobOutput:
        playbook, outputs, consumer, ledger, run_id = self._run_ctx(ctx, inp)
        if self.key == "consumer":
            if run_id == "standalone":
                raise ToolError("the consumer specialist reads a diligence run's frozen consumer snapshot: "
                                "give run_id")
            rep = SB._consumer(run_id, consumer)
        elif self.key == "investment":
            if run_id == "standalone":
                raise ToolError("the Investment Analyst synthesises a diligence run: give run_id")
            mine = self._stages(ctx, playbook, outputs, consumer, ledger, SB.CATALOG["investment"]["stages"])
            merged = {**outputs, **mine}
            others = SB.build_reports(run_id, merged, consumer)
            rep = others["investment"]
        else:
            mine = self._stages(ctx, playbook, outputs, consumer, ledger, SB.CATALOG[self.key]["stages"])
            rep = SB._stage_specialist(self.key, run_id, {**outputs, **mine})
        ctx.log("specialist_report", specialist=self.key, status=rep.status, items=len(rep.items),
                review_points=len(rep.review_points), overall_confidence=rep.overall_confidence)
        return SpecialistJobOutput(report=rep, notes=[f"{len(rep.review_points)} review points"])


def _agent(key: str) -> type[SpecialistAgent]:
    return type(f"Specialist{key.title()}Agent", (SpecialistAgent,), {"name": f"specialist_{key}", "key": key})


SPECIALIST_AGENTS = [_agent(k) for k in SB.ORDER]
