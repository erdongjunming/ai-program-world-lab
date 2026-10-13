import json
import os
from pathlib import Path
import subprocess
import sys


def cli(*args):
    env = dict(os.environ, PYTHONPATH=str(Path('src').resolve()))
    return subprocess.run([sys.executable, '-m', 'world_model_lab', *map(str, args)],
                          env=env, capture_output=True, text=True, encoding='utf-8')


def test_demo_replay_and_non_overwrite(tmp_path):
    output = tmp_path / '\u4e2d\u6587 space'
    result = cli('demo', '--output', output)
    assert result.returncode == 0, result.stderr
    exported = json.loads((output / 'run-export.json').read_text(encoding='utf-8'))
    assert exported['final_summary']['status'] == 'success'
    assert cli('replay', '--export', output / 'run-export.json').returncode == 0
    assert cli('demo', '--output', output).returncode == 2
    assert json.loads((output / 'run-export.json').read_text(encoding='utf-8')) == exported


def test_snapshot_demo(tmp_path):
    output = tmp_path / 'snap'
    result = cli('snapshot-demo', '--output', output)
    assert result.returncode == 0, result.stderr
    exported = json.loads((output / 'run-export.json').read_text(encoding='utf-8'))
    assert len(exported['branches']) == 2
    assert exported['budget']['action_attempts'] == 2
    assert cli('replay', '--export', output / 'run-export.json').returncode == 0


def test_live_planner_rejected_before_output(tmp_path):
    output = tmp_path / 'live'
    result = cli('run', '--task-set', 'tasks/public/smoke.jsonl', '--task-id', 'swap-demo-001',
                 '--planner', 'llm', '--output', output)
    assert result.returncode == 2
    assert not output.exists()
