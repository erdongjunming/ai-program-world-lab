"""Validate a module's changed paths before handing them to the integrator."""
import argparse
import json
from pathlib import Path
import subprocess


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--module', required=True)
    parser.add_argument('--path', action='append')
    parser.add_argument('--base', default='HEAD')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / 'docs/plan-v1/module-manifest.json').read_text(encoding='utf-8'))
    module = next((m for m in manifest['modules'] if m['id'] == args.module), None)
    if module is None:
        parser.error('Unknown module')
    paths = args.path
    if paths is None:
        changed = subprocess.check_output(['git', 'diff', '--name-only', args.base], cwd=root, text=True)
        untracked = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard'], cwd=root, text=True)
        paths = changed.splitlines() + untracked.splitlines()
    invalid = []
    for raw in paths:
        path = raw.replace('\\', '/')
        if '..' in Path(path).parts or not any(
                path.startswith(pattern) if pattern.endswith('/') else path == pattern
                for pattern in module['owns']):
            invalid.append(path)
    print('\n'.join(f'{args.module} does not own {path}' for path in invalid)
          if invalid else 'File ownership passed')
    return 1 if invalid else 0


if __name__ == '__main__':
    raise SystemExit(main())
