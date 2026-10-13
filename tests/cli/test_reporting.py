import json
import os
from pathlib import Path
import subprocess
import sys
from test_commands import cli


def test_demo_report_knows_planner_family_and_rejected_count(tmp_path):
    output = tmp_path / 'report'
    result = cli('demo', '--output', output)
    assert result.returncode == 0, result.stderr
    report = json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    assert report['groups'][0]['planner'] == 'heuristic'
    assert report['groups'][0]['family'] == 'swap'
    assert report['rejected_actions']['total'] == 0


def test_evaluate_reports_audited_exports(tmp_path):
    task_set = tmp_path / 'one.jsonl'
    golden = json.loads(Path('contracts/v1/golden.json').read_text(encoding='utf-8'))['task']
    task_set.write_text(json.dumps(golden)+'\n', encoding='utf-8')
    output = tmp_path / 'evaluation'
    result = cli('evaluate', '--task-set', task_set, '--planners', 'heuristic', '--output', output)
    assert result.returncode == 0, result.stderr
    summary = json.loads((output / 'summary.json').read_text(encoding='utf-8'))
    assert summary['rejected_actions']['unknown_runs'] == 0
    assert (output / 'exports/0000.json').exists()


def test_evaluate_unicode_output_with_legacy_console_encoding(tmp_path):
    task_set = tmp_path / 'one.jsonl'
    golden = json.loads(Path('contracts/v1/golden.json').read_text(encoding='utf-8'))['task']
    task_set.write_text(json.dumps(golden)+'\n', encoding='utf-8')
    output = tmp_path / 'evaluation \U0001f680'
    env = dict(os.environ, PYTHONPATH=str(Path('src').resolve()), PYTHONIOENCODING='cp936')
    result = subprocess.run([sys.executable, '-m', 'world_model_lab', 'evaluate',
                             '--task-set', str(task_set), '--planners', 'heuristic', '--output', str(output)],
                            env=env, capture_output=True)
    assert result.returncode == 0, result.stderr.decode('cp936')
    response = json.loads(result.stdout.decode('ascii'))
    assert response['runs'] == 1
    assert all(Path(path).exists() for path in response['reports'])
