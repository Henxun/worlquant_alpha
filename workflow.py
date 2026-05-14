from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .client import ApiResponseError, AuthenticationError, WorldQuantClient
from .config import WorldQuantConfig
from .generator import AlphaExpressionGenerator, CandidateExpression
from .mining import MiningInputSelector


@dataclass
class CandidateResult:
    expression: str
    template_name: str
    source_field: str
    verification_status: str = "pending"
    simulation_status: str = "pending"
    qualified: bool = False
    submission_status: str = "not_requested"
    alpha_id: str | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


@dataclass
class WorkflowResult:
    config_valid: bool
    authenticated: bool
    degraded: bool
    warnings: list[str]
    candidates: list[CandidateResult]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class WorldQuantWorkflow:
    def __init__(
        self,
        config: WorldQuantConfig,
        *,
        client: WorldQuantClient | None = None,
        generator: AlphaExpressionGenerator | None = None,
        mining_selector: MiningInputSelector | None = None,
    ) -> None:
        self.config = config
        self.client = client or WorldQuantClient(config)
        self.generator = generator or AlphaExpressionGenerator()
        self.mining_selector = mining_selector or MiningInputSelector()

    def validate_credentials(self, check_auth: bool = True) -> WorkflowResult:
        authenticated = False
        warnings: list[str] = []
        if check_auth:
            self.client.authenticate()
            authenticated = True
        else:
            warnings.append("Authentication check skipped.")
        return WorkflowResult(
            config_valid=True,
            authenticated=authenticated,
            degraded=False,
            warnings=warnings,
            candidates=[],
        )

    def run(
        self,
        *,
        thesis: str,
        manual_fields: list[str] | None = None,
        dataset_id: str | None = None,
        submit_qualified: bool = False,
        max_candidates: int | None = None,
    ) -> WorkflowResult:
        warnings: list[str] = []
        self.client.authenticate()

        metadata_entries: list[dict[str, Any]] = []
        metadata_fields: list[str] = []
        try:
            self.client.get_operators()
            metadata_entries = [entry for entry in self.client.get_data_fields(dataset_id=dataset_id) if isinstance(entry, dict)]
            metadata_fields = [entry.get("id") or entry.get("name") for entry in metadata_entries]
            metadata_fields = [field for field in metadata_fields if isinstance(field, str) and field]
        except ApiResponseError as exc:
            warnings.append(f"Metadata bootstrap degraded: {exc}")

        effective_fields = list(manual_fields or [])
        if not effective_fields:
            effective_fields = self.mining_selector.select_fields(
                metadata_fields=metadata_entries,
                fallback_fields=self.config.fallback_fields,
                max_fields=self.config.max_candidates,
                seen_fields=set(),
            )
            if not metadata_fields:
                warnings.append("Using fallback fields because metadata fields were unavailable.")
        if not effective_fields:
            raise ApiResponseError("No usable fields were available for alpha generation.")

        candidates = self.generator.generate(
            thesis=thesis,
            fields=effective_fields,
            max_candidates=max_candidates or self.config.max_candidates,
        )
        results = [self._evaluate_candidate(candidate, submit_qualified=submit_qualified) for candidate in candidates]
        return WorkflowResult(
            config_valid=True,
            authenticated=True,
            degraded=bool(warnings),
            warnings=warnings,
            candidates=results,
        )

    def preview_candidates(
        self,
        *,
        thesis: str,
        manual_fields: list[str] | None = None,
        dataset_id: str | None = None,
        max_candidates: int | None = None,
    ) -> tuple[list[CandidateExpression], list[str], bool]:
        warnings: list[str] = []
        self.client.authenticate()

        metadata_entries: list[dict[str, Any]] = []
        metadata_fields: list[str] = []
        try:
            self.client.get_operators()
            metadata_entries = [entry for entry in self.client.get_data_fields(dataset_id=dataset_id) if isinstance(entry, dict)]
            metadata_fields = [entry.get("id") or entry.get("name") for entry in metadata_entries]
            metadata_fields = [field for field in metadata_fields if isinstance(field, str) and field]
        except ApiResponseError as exc:
            warnings.append(f"Metadata bootstrap degraded: {exc}")

        effective_fields = list(manual_fields or [])
        if not effective_fields:
            effective_fields = self.mining_selector.select_fields(
                metadata_fields=metadata_entries,
                fallback_fields=self.config.fallback_fields,
                max_fields=self.config.max_candidates,
                seen_fields=set(),
            )
            if not metadata_fields:
                warnings.append("Using fallback fields because metadata fields were unavailable.")
        if not effective_fields:
            raise ApiResponseError("No usable fields were available for alpha generation.")

        candidates = self.generator.generate(
            thesis=thesis,
            fields=effective_fields,
            max_candidates=max_candidates or self.config.max_candidates,
        )
        return candidates, warnings, bool(warnings)

    def _evaluate_candidate(self, candidate: CandidateExpression, *, submit_qualified: bool) -> CandidateResult:
        result = CandidateResult(
            expression=candidate.expression,
            template_name=candidate.template_name,
            source_field=candidate.source_field,
        )

        try:
            verification = self.client.verify_expression(candidate.expression)
        except ApiResponseError as exc:
            if exc.status in {404, 405}:
                result.verification_status = "unsupported"
                result.errors.append(str(exc))
            else:
                result.verification_status = "failed"
                result.errors.append(str(exc))
                return result
            verification = {}

        checks = verification.get("checks") if isinstance(verification, dict) else None
        if checks and any(not _check_passed(check) for check in checks if isinstance(check, dict)):
            result.verification_status = "failed"
            result.errors.append("WorldQuant verify checks did not pass.")
            return result
        if result.verification_status == "pending":
            result.verification_status = "passed"

        try:
            location = self.client.submit_simulation(candidate.expression)
            simulation = self.client.poll_simulation(location)
        except ApiResponseError as exc:
            result.simulation_status = "failed"
            result.errors.append(str(exc))
            return result

        result.simulation_status = str(simulation.get("status", "unknown")).lower()
        alpha_id = _extract_alpha_id(simulation)
        if not alpha_id and isinstance(simulation.get("alpha"), dict):
            alpha_id = simulation["alpha"].get("id")
        result.alpha_id = alpha_id
        if result.simulation_status not in {"complete", "completed", "done"} or not alpha_id:
            if result.simulation_status == "timeout":
                result.errors.append("Simulation timed out before a completed alpha result was available.")
            elif not alpha_id:
                result.errors.append("Simulation did not expose an alpha identifier.")
            return result

        alpha_payload = self.client.get_alpha(alpha_id)
        result.metrics = _extract_metrics(alpha_payload)
        result.qualified = _is_qualified(result.metrics, self.config)

        if not result.qualified:
            result.submission_status = "skipped_not_qualified"
            return result

        if not submit_qualified:
            result.submission_status = "qualified_dry_run"
            return result

        submission = self.client.submit_alpha(alpha_id)
        result.submission_status = str(submission.get("status", "submitted"))
        return result


def _check_passed(check: dict[str, Any]) -> bool:
    if "passed" in check:
        return bool(check["passed"])
    if "result" in check:
        return str(check["result"]).lower() in {"pass", "passed", "ok"}
    return True


def _extract_alpha_id(payload: dict[str, Any]) -> str | None:
    for key in ("alpha", "alphaId", "alpha_id", "id"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            nested = value.get("id")
            if isinstance(nested, str):
                return nested
    return None


def _extract_metrics(payload: dict[str, Any]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    fitness = _find_numeric(payload, ("fitness",))
    sharpe = _find_numeric(payload, ("sharpe",))
    turnover = _find_numeric(payload, ("turnover",))
    if fitness is not None:
        metrics["fitness"] = fitness
    if sharpe is not None:
        metrics["sharpe"] = sharpe
    if turnover is not None:
        metrics["turnover"] = turnover
    return metrics


def _find_numeric(payload: Any, names: tuple[str, ...]) -> float | None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key.lower() in names and isinstance(value, (int, float)):
                return float(value)
            nested = _find_numeric(value, names)
            if nested is not None:
                return nested
    elif isinstance(payload, list):
        for item in payload:
            nested = _find_numeric(item, names)
            if nested is not None:
                return nested
    return None


def _is_qualified(metrics: dict[str, float], config: WorldQuantConfig) -> bool:
    fitness = metrics.get("fitness")
    sharpe = metrics.get("sharpe")
    turnover = metrics.get("turnover", config.qualification.min_turnover)
    if fitness is None or sharpe is None:
        return False
    return (
        fitness >= config.qualification.min_fitness
        and sharpe >= config.qualification.min_sharpe
        and turnover >= config.qualification.min_turnover
        and turnover <= config.qualification.max_turnover
    )
