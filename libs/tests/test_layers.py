"""The layer rule: apps import libs, never the other way.

libs/ is the shared code under the apps. If a lib imported an app, every app that uses the lib
would quietly carry that other app's code, and the two folders would no longer mean anything.
"""

import ast
from pathlib import Path

LIBS = Path(__file__).resolve().parents[1]


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):  # Also finds imports inside functions.
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_libs_never_import_apps() -> None:
    offenders = [
        f"{path.relative_to(LIBS.parent)} imports {name}"
        for path in sorted(LIBS.rglob("*.py"))
        for name in _imported_modules(path)
        if name == "apps" or name.startswith("apps.")
    ]
    assert offenders == [], "libs/ must not import apps/:\n" + "\n".join(offenders)
