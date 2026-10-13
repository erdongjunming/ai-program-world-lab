from pathlib import Path
import subprocess
import sys
import zipfile


def test_wheel_ships_typed_public_modules_and_contract_resources(tmp_path):
    result = subprocess.run(
        [sys.executable, '-m', 'pip', 'wheel', '.', '--no-deps', '--no-build-isolation',
         '--wheel-dir', str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    with zipfile.ZipFile(next(tmp_path.glob('world_model_lab-*.whl'))) as wheel:
        assert 'world_model_lab/py.typed' in wheel.namelist()
        for resource in ('schema.json', 'digest.json', 'compatibility.json', 'golden.json'):
            packaged = 'world_model_lab/contracts/' + resource
            assert wheel.read(packaged) == Path('src', packaged).read_bytes()
