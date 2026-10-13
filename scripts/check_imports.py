"""Check production imports against the frozen module boundaries."""
import argparse
import ast
from pathlib import Path
import sys


def violations(root: Path) -> list[str]:
    source = root / 'src' / 'world_model_lab'
    errors = []
    for file in source.rglob('*.py'):
        relative = file.relative_to(source)
        owner = relative.parts[0] if len(relative.parts) > 1 else ''
        package = ['world_model_lab', *relative.parts[:-1]]
        for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
            imports = []
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                prefix = package[:len(package)-node.level+1] if node.level else []
                base = '.'.join([*prefix, *node.module.split('.')]) if node.module else '.'.join(prefix)
                imports = [base+'.'+alias.name for alias in node.names]
            for name in imports:
                parts = name.split('.')
                if parts[0] == 'world_model_lab':
                    target = parts[1] if len(parts) > 1 else ''
                    if owner != 'cli' and relative.name != '__main__.py' and target not in (owner, 'contracts', ''):
                        errors.append(f'{relative}:{node.lineno}: {owner} cannot import {target}')
                elif parts[0] not in sys.stdlib_module_names and not (
                        owner == 'contracts' and parts[0] == 'jsonschema'):
                    errors.append(f'{relative}:{node.lineno}: unapproved dependency {parts[0]}')
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[1]))
    args = parser.parse_args()
    errors = violations(Path(args.root))
    print('\n'.join(errors) if errors else 'Import boundaries passed')
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
