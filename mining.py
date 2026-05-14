from __future__ import annotations

from typing import Iterable


class MiningInputSelector:
    def select_fields(
        self,
        *,
        metadata_fields: list[dict[str, object]],
        fallback_fields: Iterable[str],
        max_fields: int,
        seen_fields: set[str],
    ) -> list[str]:
        selected: list[str] = []
        taken: set[str] = set()

        ranked_metadata = sorted(
            metadata_fields,
            key=lambda field: float(field.get("score", 0.0)),
            reverse=True,
        )
        for field in ranked_metadata:
            field_id = field.get("id")
            if not isinstance(field_id, str) or not field_id:
                continue
            if field_id in seen_fields or field_id in taken:
                continue
            taken.add(field_id)
            selected.append(field_id)
            if len(selected) >= max_fields:
                return selected

        for fallback_field in fallback_fields:
            if fallback_field in seen_fields or fallback_field in taken:
                continue
            taken.add(fallback_field)
            selected.append(fallback_field)
            if len(selected) >= max_fields:
                return selected

        return selected
