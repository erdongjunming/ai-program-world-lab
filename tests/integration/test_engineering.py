import subprocess
import sys
from pathlib import Path


def test_verifier_cannot_import_runtime(tmp_path):
    root = tmp_path / 'src' / 'world_model_lab' / 'verification'
    root.mkdir(parents=True)
    (root / 'bad.py').write_text('from world_model_lab.env.runtime import RegisterRuntime\n', encoding='utf-8')
    result = subprocess.run([sys.executable, 'scripts/check_imports.py', '--root', str(tmp_path)],
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert 'verification' in result.stdout


def test_ownership_blocks_cross_module_write():
    result = subprocess.run([sys.executable, 'scripts/check_ownership.py', '--module', 'M02',
                             '--path', 'src/world_model_lab/storage/sqlite_store.py'],
                            capture_output=True, text=True)
    assert result.returncode == 1


def test_check_script_stops_after_failed_step(tmp_path):
    import shutil
    import pytest
    if shutil.which('powershell') is None:
        pytest.skip('PowerShell check script is only available on Windows')
    result = subprocess.run(['powershell', '-NoProfile', '-File', 'scripts/check.ps1',
                             '-Python', sys.executable, '-FailFirst', '-EvidencePath', str(tmp_path / 'next')],
                            capture_output=True, text=True)
    assert result.returncode == 7
    assert not (tmp_path / 'next').exists()
