"""IC report generation agent: builds every section of an IC report version (or regenerates one section) on the
durable job queue, so generation survives process restarts and inherits leases, retries and cancellation.

The report's evidence pack and recommendation are fixed when the report version is created; this agent only writes
sections. With generator=llm the model gateway is used (subject to the deal-data authorisation guard); a missing or
failing model marks sections FAILED with the error, never placeholder text. If the job ends without finishing
(attempts exhausted, cancelled), `on_job_terminated` marks a still-generating report failed.
"""
from __future__ import annotations

import json
from typing import Optional

from pydantic import Field

from agent_runtime.agent import Agent
from agent_runtime.schemas import AgentInput, AgentOutput


class ICReportInput(AgentInput):
    report_id: str = Field(pattern=r"^[0-9a-f\-]{36}$")
    section_key: Optional[str] = Field(None, max_length=40)


class ICReportOutput(AgentOutput):
    report_id: str
    status: str
    sections_done: int
    sections_failed: int


class ICReportGenerationAgent(Agent):
    name = "ic_report_generation"
    version = "1.0.0"
    input_model = ICReportInput
    output_model = ICReportOutput
    allowed_tools = frozenset({"generate_ic_report"})
    max_attempts = 3
    user_enqueueable = False  # created only by the IC report API

    def run(self, ctx, inp: ICReportInput) -> ICReportOutput:
        ctx.check_cancelled()
        r = ctx.tool("generate_ic_report", report_id=inp.report_id, section_key=inp.section_key)
        ctx.log("ic_report_summary", status=r["status"], done=r["sections_done"], failed=r["sections_failed"])
        return ICReportOutput(**r)

    def on_job_terminated(self, db, job, status: str) -> None:
        from db.models import ICReport

        try:
            rid = json.loads(job.input_json)["report_id"]
        except (ValueError, KeyError, TypeError):
            return
        r = db.query(ICReport).filter_by(public_id=rid, workspace_id=job.workspace_id).first()
        if r is not None and r.status == "generating":
            r.status = "failed"
            db.commit()
