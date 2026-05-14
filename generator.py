from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CandidateExpression:
    expression: str
    template_name: str
    source_field: str


class AlphaExpressionGenerator:
    def generate(
        self,
        *,
        thesis: str,
        fields: list[str],
        max_candidates: int,
    ) -> list[CandidateExpression]:
        if not fields:
            raise ValueError("At least one field is required to generate alpha candidates.")

        templates = self._select_templates(thesis)
        candidates: list[CandidateExpression] = []
        seen: set[str] = set()
        for field in fields:
            for name, template in templates:
                expression = template.format(field=field)
                if expression not in seen:
                    seen.add(expression)
                    candidates.append(CandidateExpression(expression=expression, template_name=name, source_field=field))
                if len(candidates) >= max_candidates:
                    return candidates
        return candidates

    def _select_templates(self, thesis: str) -> list[tuple[str, str]]:
        normalized = thesis.lower()
        if "reversion" in normalized or "mean" in normalized:
            return [
                ("mean_reversion_rank", "rank(-ts_delta({field}, 5))"),
                ("mean_reversion_zscore", "rank(-(({field} - ts_mean({field}, 20)) / ts_std_dev({field}, 20)))"),
                ("liquidity_reversion", "rank(-ts_delta({field}, 3) * rank(volume))"),
            ]
        if "momentum" in normalized or "drift" in normalized:
            return [
                ("momentum_rank", "rank(ts_delta({field}, 10))"),
                ("momentum_strength", "rank(({field} / ts_mean({field}, 20)) - 1)"),
                ("momentum_volume_confirm", "rank(ts_delta({field}, 5) * rank(volume))"),
            ]
        return [
            ("generic_rank", "rank({field})"),
            ("generic_ts_rank", "ts_rank({field}, 10)"),
            ("generic_deviation", "rank(({field} - ts_mean({field}, 15)) / ts_std_dev({field}, 15))"),
        ]
