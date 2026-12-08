"""Diligence specialists and the integrated workflow (Phase 4).

* One reusable specialist per stage (`diligence_<stage>`), each with typed
  input/output (StageInput -> StageOutput). Standalone, a specialist analyses the
  decision's documents; given a run_id it also receives that run's validated
  earlier stages. Specialists never write.
* `diligence_workflow` (system agent, started by the diligence API) runs the ten
  stages in order on the durable job queue, checkpointing each validated stage
  output (insert-only). A retried or recovered job resumes after the last
  completed stage; budgets, leases, cancellation and the LLM ledger come from the
  agent runtime.
"""
from __future__ import annotations

from typing import Optional

from pydantic import Field

from agent_runtime.agent import Agent
from agent_runtime.schemas import AgentInput, AgentOutput
from diligence.engine import StageEngine
from diligence.playbook import STAGE_ORDER, load_playbook
from diligence.schemas import StageInput, StageOutput
from diligence.state import RunState

READ_TOOLS = frozenset({"search_documents", "get_segment", "diligence_run", "scan_documents",
                        "document_segments"})


class DiligenceSpecialist(Agent):
    version = "1.0.0"
    input_model = StageInput
    output_model = StageOutput
    allowed_tools = READ_TOOLS
    stage: str = ""

    def run(self, ctx, inp: StageInput) -> StageOutput:
        playbook = load_playbook(inp.playbook_id)
        prior: list[StageOutput] = []
        if inp.run_id:
            run = ctx.tool("diligence_run", run_id=inp.run_id)
            playbook = load_playbook(run["playbook_id"])
            before = STAGE_ORDER[: STAGE_ORDER.index(self.stage)]
            prior = [StageOutput.model_validate(o) for s, o in run["stages"].items() if s in before]
        ctx.check_cancelled()
        return StageEngine(llm=ctx.llm, tool=ctx.tool, playbook=playbook, state=RunState(prior)).run(self.stage)


def _specialist(stage: str) -> type[DiligenceSpecialist]:
    return type(f"Diligence{stage.title().replace('_', '')}Agent", (DiligenceSpecialist,),
                {"name": f"diligence_{stage}", "stage": stage})


SPECIALISTS = [_specialist(s) for s in STAGE_ORDER]


class DiligenceWorkflowInput(AgentInput):
    run_id: str = Field(pattern=r"^[0-9a-f\-]{36}$")


class DiligenceWorkflowOutput(AgentOutput):
    run_id: str
    stages_completed: list[str]
    recommendation: Optional[str] = None
    model_recommendation: Optional[str] = None


class DiligenceWorkflowAgent(Agent):
    name = "diligence_workflow"
    version = "1.0.0"
    input_model = DiligenceWorkflowInput
    output_model = DiligenceWorkflowOutput
    allowed_tools = READ_TOOLS | {"diligence_save_stage", "diligence_update_run"}
    max_attempts = 3
    user_enqueueable = False   # started through /api/v2/decisions/{id}/diligence-runs

    def run(self, ctx, inp: DiligenceWorkflowInput) -> DiligenceWorkflowOutput:
        run = ctx.tool("diligence_run", run_id=inp.run_id)
        playbook = load_playbook(run["playbook_id"])
        state = RunState([StageOutput.model_validate(o) for o in run["stages"].values()])
        state.consumer = run.get("consumer")
        state.ledger = run.get("ledger")
        ctx.tool("diligence_update_run", run_id=inp.run_id, status="running")
        for seq, stage in enumerate(STAGE_ORDER, start=1):
            if stage in state.outputs:
                continue   # checkpoint from an earlier attempt
            ctx.check_cancelled()
            ctx.tool("diligence_update_run", run_id=inp.run_id, current_stage=stage)
            out = StageEngine(llm=ctx.llm, tool=ctx.tool, playbook=playbook, state=state).run(stage)
            ctx.tool("diligence_save_stage", run_id=inp.run_id, stage=stage, seq=seq,
                     output=out.model_dump(mode="json"), model=out.model)
            state.add(out)
            ctx.log("diligence_stage_completed", stage=stage, findings=len(out.findings),
                    statements_rejected=out.validation.statements_rejected, refs_rejected=out.validation.refs_rejected)
        memo = state.outputs["memo"].memo
        ctx.tool("diligence_update_run", run_id=inp.run_id, status="succeeded", current_stage=None,
                 recommendation=memo.recommendation, company_name=memo.company[:200])
        return DiligenceWorkflowOutput(run_id=inp.run_id, stages_completed=list(state.outputs),
                                       recommendation=memo.recommendation,
                                       model_recommendation=memo.model_recommendation,
                                       notes=[f"{len(state.sources())} cited source segments"])

    def on_job_terminated(self, db, job, status: str) -> None:
        import json

        from diligence import store

        try:
            run_id = json.loads(job.input_json)["run_id"]
            run = store.get_run(db, run_id, workspace_id=job.workspace_id)
        except (ValueError, KeyError, TypeError, store.RunNotFound):
            return
        if run.status in ("queued", "running") and run.job_id == job.id:
            store.update_run(db, run, actor=f"job:{job.public_id}",
                             status="cancelled" if status == "cancelled" else "failed",
                             error_code=(job.error_code or "WORKFLOW_FAILED")[:60])
