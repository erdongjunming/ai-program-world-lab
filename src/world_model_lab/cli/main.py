import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import cast
from uuid import uuid4

from world_model_lab.contracts import JsonValue, PortError, RunExport, canonical_json, parse_json
from world_model_lab.tasks.repository import JsonTaskRepository
from .assembly import assemble, demo_task, make_config, snapshot_example, task_digest


def _output(path: str) -> Path:
    output = Path(path)
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError('Output directory must be new or empty')
    output.mkdir(parents=True, exist_ok=True)
    return output


def _write_json(path: Path, value: object) -> None:
    with path.open('x', encoding='utf-8', newline='\n') as handle:
        handle.write(canonical_json(cast(JsonValue, value))+'\n')


def _print_json(value: object) -> None:
    # ASCII escapes keep machine-readable output valid on legacy Windows consoles.
    print(json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(',', ':')))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='world-model-lab')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('demo', 'snapshot-demo'):
        commands.add_parser(name).add_argument('--output', required=True)
    run = commands.add_parser('run')
    run.add_argument('--task-set', required=True)
    run.add_argument('--task-id', required=True)
    run.add_argument('--planner', required=True)
    run.add_argument('--provider-config')
    run.add_argument('--output', required=True)
    evaluate = commands.add_parser('evaluate')
    evaluate.add_argument('--task-set', required=True)
    evaluate.add_argument('--planners', default='random,heuristic,exact_search')
    evaluate.add_argument('--seed', type=int, default=42)
    evaluate.add_argument('--output', required=True)
    commands.add_parser('replay').add_argument('--export', required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    store = None
    try:
        if args.command == 'replay':
            exported = cast(RunExport, parse_json(Path(args.export).read_text(encoding='utf-8')))
            store, evaluator, _ = assemble(':memory:', 'sha256:'+'0'*64)
            result = evaluator.replay(exported)
            _print_json(result)
            return 0 if result['valid'] else 2
        if args.command == 'snapshot-demo':
            output = _output(args.output)
            store, evaluator = snapshot_example(str(output / 'run.sqlite'))
            exported = store.export_run('snapshot-demo')
            _write_json(output / 'run-export.json', exported)
            audit = evaluator.replay(exported)
            _write_json(output / 'replay-audit.json', audit)
            _print_json(dict(branches=exported['branches'], budget=exported['budget'], replay=audit))
            return 0 if audit['valid'] else 2
        if args.command == 'demo':
            task = demo_task()
            planner = 'heuristic'
            digest = task_digest(task)
        else:
            planners = [args.planner] if args.command == 'run' else args.planners.split(',')
            if not planners or len(set(planners)) != len(planners) or any(
                    p not in ('random', 'heuristic', 'exact_search') for p in planners):
                raise ValueError('Only random, heuristic and exact_search are implemented; live providers are pending')
            if args.command == 'evaluate' and not 0 <= args.seed <= 4294967295:
                raise ValueError('Seed must be an unsigned 32-bit integer')
            repository = JsonTaskRepository(args.task_set)
            digest = repository.dataset_digest()
            if args.command == 'run':
                task = repository.load(args.task_id)
                planner = args.planner
        output = _output(args.output)
        store, evaluator, orchestrators = assemble(str(output / 'run.sqlite'), digest)
        if args.command in ('run', 'demo'):
            config = make_config(str(uuid4()), task, planner)
            summary = evaluator.evaluate([config])[0]
            exported = store.export_run(config['run_id'])
            audit = evaluator.replay(exported)
            _write_json(output / 'run-export.json', exported)
            _write_json(output / 'replay-audit.json', audit)
            _write_json(output / 'run-summary.json', summary)
            evaluator.write_report([summary], str(output))
            _print_json(summary)
            if not audit['valid']:
                return 2
            if summary['status'] == 'cancelled':
                return 130
            if summary['status'] in ('audit_failed', 'provider_error'):
                return 2
            return 0 if summary['status'] == 'success' else 1
        configs = []
        for planner_name in planners:
            for identifier in repository.list_ids():
                task_copy = deepcopy(repository.load(identifier))
                task_copy['seed'] = args.seed
                configs.append(make_config(str(uuid4()), task_copy, planner_name))
        summaries = evaluator.evaluate(configs)
        export_dir = output / 'exports'
        export_dir.mkdir()
        audits = []
        for index, summary in enumerate(summaries):
            exported = store.export_run(summary['run_id'])
            audits.append(evaluator.replay(exported))
            _write_json(export_dir / f'{index:04d}.json', exported)
        _write_json(output / 'replay-audits.json', audits)
        paths = evaluator.write_report(summaries, str(output))
        _print_json(dict(runs=len(summaries), reports=paths))
        if any(s['status'] == 'cancelled' for s in summaries):
            return 130
        return 2 if any(not audit['valid'] for audit in audits) or any(
            s['status'] in ('audit_failed', 'provider_error') for s in summaries) else 0
    except KeyboardInterrupt:
        return 130
    except (PortError, ValueError, OSError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
    finally:
        if store is not None:
            store.close()
