from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_BASE_URL = "https://api.worldquantbrain.com"
SUPPORTED_LOCAL_PATHS = (
    Path(".worldquant/config.json"),
    Path(".worldquant/credentials.json"),
    Path(".worldquant/credentials.txt"),
    Path("worldquant-config.local.json"),
)


class ConfigError(ValueError):
    """Raised when configuration cannot be resolved safely."""


@dataclass(frozen=True)
class QualificationThresholds:
    min_fitness: float = 1.0
    min_sharpe: float = 1.25
    min_turnover: float = 0.0
    max_turnover: float = 1.0


@dataclass(frozen=True)
class SimulationSettings:
    instrument_type: str = "EQUITY"
    region: str = "USA"
    universe: str = "TOP3000"
    delay: int = 1
    decay: int = 4
    neutralization: str = "INDUSTRY"
    truncation: float = 0.08
    pasteurization: str = "ON"
    unit_handling: str = "VERIFY"
    nan_handling: str = "OFF"
    language: str = "FASTEXPR"
    visualization: bool = False


@dataclass(frozen=True)
class WorldQuantConfig:
    username: str
    password: str
    base_url: str = DEFAULT_BASE_URL
    simulation: SimulationSettings = field(default_factory=SimulationSettings)
    qualification: QualificationThresholds = field(default_factory=QualificationThresholds)
    fallback_fields: tuple[str, ...] = ("close", "volume", "returns", "adv20")
    max_candidates: int = 8
    polling_timeout_seconds: int = 600
    polling_interval_seconds: int = 3
    retry_backoff_seconds: int = 2


def _read_text_credentials(path: Path) -> dict[str, Any]:
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) < 2:
        raise ConfigError(f"Credential text file must contain username and password: {path}")
    return {"username": lines[0], "password": lines[1]}


def _coerce_payload(payload: Any, source: Path) -> dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list) and len(payload) >= 2:
        return {"username": str(payload[0]), "password": str(payload[1])}
    raise ConfigError(f"Unsupported configuration format in {source}")


def _load_file_payload(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".txt":
        return _read_text_credentials(path)

    text = path.read_text(encoding="utf-8")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {path}: {exc}") from exc
    return _coerce_payload(payload, path)


def _merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merged[key] = _merge_dicts(base[key], value)
        else:
            merged[key] = value
    return merged


def _candidate_paths(explicit_path: str | None) -> list[Path]:
    paths: list[Path] = []
    if explicit_path:
        paths.append(Path(explicit_path))
    env_path = os.environ.get("WORLDQUANT_CONFIG_PATH")
    if env_path:
        paths.append(Path(env_path))
    paths.extend(SUPPORTED_LOCAL_PATHS)
    deduped: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        normalized = path if path.is_absolute() else Path.cwd() / path
        normalized = normalized.resolve()
        if normalized not in seen:
            seen.add(normalized)
            deduped.append(normalized)
    return deduped


def _load_payload(explicit_path: str | None) -> tuple[dict[str, Any], Path | None]:
    for path in _candidate_paths(explicit_path):
        if path.exists():
            return _load_file_payload(path), path
    env_username = os.environ.get("WORLDQUANT_USERNAME")
    env_password = os.environ.get("WORLDQUANT_PASSWORD")
    if env_username and env_password:
        return {"username": env_username, "password": env_password}, None
    raise ConfigError(
        "WorldQuant credentials were not found. Use --config, WORLDQUANT_CONFIG_PATH, "
        ".worldquant/config.json, worldquant-config.local.json, or WORLDQUANT_USERNAME/WORLDQUANT_PASSWORD."
    )


def _build_config(payload: dict[str, Any]) -> WorldQuantConfig:
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", "")).strip()
    if not username or not password:
        raise ConfigError("WorldQuant username and password are required.")

    simulation_payload = _merge_dicts(
        {
            "instrument_type": "EQUITY",
            "region": payload.get("region", "USA"),
            "universe": payload.get("universe", "TOP3000"),
            "delay": payload.get("delay", 1),
            "decay": payload.get("decay", 4),
            "neutralization": payload.get("neutralization", "INDUSTRY"),
            "truncation": payload.get("truncation", 0.08),
            "pasteurization": payload.get("pasteurization", "ON"),
            "unit_handling": payload.get("unit_handling", "VERIFY"),
            "nan_handling": payload.get("nan_handling", "OFF"),
            "language": payload.get("language", "FASTEXPR"),
            "visualization": payload.get("visualization", False),
        },
        payload.get("simulation", {}),
    )
    qualification_payload = _merge_dicts(
        {
            "min_fitness": 1.0,
            "min_sharpe": 1.25,
            "min_turnover": 0.0,
            "max_turnover": 1.0,
        },
        payload.get("qualification", {}),
    )
    fallback_fields = tuple(str(item) for item in payload.get("fallback_fields", ["close", "volume", "returns", "adv20"]))

    return WorldQuantConfig(
        username=username,
        password=password,
        base_url=str(payload.get("base_url", DEFAULT_BASE_URL)).rstrip("/"),
        simulation=SimulationSettings(**simulation_payload),
        qualification=QualificationThresholds(**qualification_payload),
        fallback_fields=fallback_fields,
        max_candidates=int(payload.get("max_candidates", 8)),
        polling_timeout_seconds=int(payload.get("polling_timeout_seconds", 600)),
        polling_interval_seconds=int(payload.get("polling_interval_seconds", 3)),
        retry_backoff_seconds=int(payload.get("retry_backoff_seconds", 2)),
    )


def load_config(config_path: str | None = None) -> WorldQuantConfig:
    payload, _ = _load_payload(config_path)
    return _build_config(payload)


def describe_config_source(config_path: str | None = None) -> str:
    _, source = _load_payload(config_path)
    if source is None:
        return "environment variables"
    return str(source)
