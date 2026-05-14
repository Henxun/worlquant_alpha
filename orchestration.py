from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

from .governance import SubmissionGovernor
from .history import JsonlRunHistory


class AutomationOrchestrator:
    def __init__(self, *, workflow: Any, history: JsonlRunHistory, governor: SubmissionGovernor | None = None) -> None:
        self.workflow = workflow
        self.history = history
        self.governor = governor or SubmissionGovernor()

    def run_cycle(
        self,
        *,
        thesis: str,
        submit_policy: str,
        manual_fields: list[str] | None = None,
        dataset_id: str | None = None,
        max_candidates: int | None = None,
        max_submissions: int | None = None,
    ) -> dict[str, Any]:
        phases: list[str] = []
        discovered_candidates, preview_warnings, preview_degraded = self.workflow.preview_candidates(
            thesis=thesis,
            manual_fields=manual_fields,
            dataset_id=dataset_id,
            max_candidates=max_candidates,
        )
        phases.append("discover")

        workflow_result = self.workflow.run(
            thesis=thesis,
            manual_fields=manual_fields,
            dataset_id=dataset_id,
            max_candidates=max_candidates,
            submit_qualified=False,
        )
        phases.append("evaluate")

        governed_candidates = self.governor.apply(
            candidates=[asdict(candidate) for candidate in workflow_result.candidates],
            client=self.workflow.client,
            submit_policy=submit_policy,
            max_submissions=max_submissions,
        )

        payload = {
            "thesis": thesis,
            "submit_policy": submit_policy,
            "preview_degraded": preview_degraded,
            "preview_warnings": preview_warnings,
            "discovered_candidates": [_normalize_preview_candidate(candidate) for candidate in discovered_candidates],
            "candidates": governed_candidates,
        }
        phases.append("record")
        payload["phases"] = phases
        self.history.append(payload)
        return payload


def _normalize_preview_candidate(candidate: Any) -> Any:
    if is_dataclass(candidate):
        return asdict(candidate)
    return candidate
