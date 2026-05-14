from __future__ import annotations

from typing import Any


class SubmissionGovernor:
    def apply(
        self,
        *,
        candidates: list[dict[str, Any]],
        client: Any,
        submit_policy: str,
        max_submissions: int | None,
    ) -> list[dict[str, Any]]:
        if submit_policy == "dry_run":
            for candidate in candidates:
                candidate["governance_reason"] = "dry_run_policy"
            return candidates

        submissions = 0
        for candidate in candidates:
            if not candidate.get("qualified"):
                candidate.setdefault("governance_reason", "not_qualified")
                continue
            if max_submissions is not None and submissions >= max_submissions:
                candidate["governance_reason"] = "submission_cap_reached"
                continue
            alpha_id = candidate.get("alpha_id")
            if not alpha_id:
                candidate["governance_reason"] = "missing_alpha_id"
                continue
            submission = client.submit_alpha(alpha_id)
            candidate["submission_status"] = submission.get("status", "submitted")
            candidate["governance_reason"] = "submitted_by_policy"
            submissions += 1
        return candidates
