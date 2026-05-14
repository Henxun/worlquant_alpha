from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .config import ConfigError, describe_config_source, load_config
from .generator import AlphaExpressionGenerator
from .history import JsonlRunHistory
from .orchestration import AutomationOrchestrator
from .workflow import WorkflowResult, WorldQuantWorkflow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="WorldQuant alpha helper workflow")
    parser.add_argument("--config", help="Path to local WorldQuant config file", default=None)

    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate-config", help="Resolve config and optionally authenticate")
    validate.add_argument("--check-auth", action="store_true", help="Authenticate against WorldQuant Brain")
    validate.set_defaults(func=_handle_validate)

    generate = subparsers.add_parser("generate", help="Generate candidate expressions only")
    generate.add_argument("--thesis", required=True)
    generate.add_argument("--field", action="append", default=[])
    generate.add_argument("--max-candidates", type=int, default=None)
    generate.set_defaults(func=_handle_generate)

    run = subparsers.add_parser("run", help="Generate, evaluate, and optionally submit alpha candidates")
    run.add_argument("--thesis", required=True)
    run.add_argument("--field", action="append", default=[])
    run.add_argument("--dataset-id", default=None)
    run.add_argument("--max-candidates", type=int, default=None)
    run.add_argument("--submit-qualified", action="store_true")
    run.set_defaults(func=_handle_run)

    run_auto = subparsers.add_parser("run-auto", help="Run automated discovery, evaluation, and governed submission")
    run_auto.add_argument("--thesis", required=True)
    run_auto.add_argument("--field", action="append", default=[])
    run_auto.add_argument("--dataset-id", default=None)
    run_auto.add_argument("--max-candidates", type=int, default=None)
    run_auto.add_argument("--history-path", default=".worldquant/history.jsonl")
    run_auto.add_argument("--submit-policy", choices=["dry_run", "submit_qualified"], default="dry_run")
    run_auto.add_argument("--max-submissions", type=int, default=None)
    run_auto.set_defaults(func=_handle_run_auto)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        parser.error(str(exc))
    except Exception as exc:  # deliberate top-level CLI reporting
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


def _handle_validate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    workflow = WorldQuantWorkflow(config)
    result = workflow.validate_credentials(check_auth=args.check_auth)
    payload = result.to_dict()
    payload["config_source"] = describe_config_source(args.config)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def _handle_generate(args: argparse.Namespace) -> int:
    generator = AlphaExpressionGenerator()
    fields = list(args.field) or ["close", "volume", "returns", "adv20"]
    candidates = generator.generate(
        thesis=args.thesis,
        fields=fields,
        max_candidates=args.max_candidates or 8,
    )
    payload = {
        "degraded": False,
        "warnings": [],
        "candidates": [candidate.expression for candidate in candidates],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def _handle_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    workflow = WorldQuantWorkflow(config)
    result = workflow.run(
        thesis=args.thesis,
        manual_fields=list(args.field),
        dataset_id=args.dataset_id,
        max_candidates=args.max_candidates,
        submit_qualified=args.submit_qualified,
    )
    _print_result(result)
    return 0


def _handle_run_auto(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    workflow = WorldQuantWorkflow(config)
    history_path = Path(args.history_path)
    orchestrator = AutomationOrchestrator(workflow=workflow, history=JsonlRunHistory(history_path))
    payload = orchestrator.run_cycle(
        thesis=args.thesis,
        manual_fields=list(args.field),
        dataset_id=args.dataset_id,
        max_candidates=args.max_candidates,
        submit_policy=args.submit_policy,
        max_submissions=args.max_submissions,
    )
    payload["history_path"] = str(history_path)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0

def _print_result(result: WorkflowResult) -> None:
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
