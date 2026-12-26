"""Phase 16 search check: a module uses another module only through its contracts.py."""

import ast
from pathlib import Path

MODULES = Path(__file__).resolve().parents[1] / "app" / "modules"

# Sprint 1's shared sign-in plumbing: every router needs the signed-in user. Do not add to this list.
SIGN_IN = {
    "app.modules.identity.models.User",
    "app.modules.identity.router.bearer_scheme",
    "app.modules.identity.router.get_current_user",
    "app.modules.identity.router.get_request_context",
    "app.modules.identity.service.RequestContext",
}


def test_phase16_modules_import_only_each_others_contracts():
    found = []
    for file in sorted(MODULES.glob("*/**/*.py")):
        parts = file.relative_to(MODULES).parts
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:  # relative import
                    base = ".".join(["app", "modules", *parts[: -node.level], base]).rstrip(".")
                names = [f"{base}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                path = name.split(".")
                if path[:2] == ["app", "modules"] and len(path) > 2 and path[2] != parts[0] \
                        and path[3:4] != ["contracts"] and name not in SIGN_IN:
                    found.append(f"{'/'.join(parts)}:{node.lineno} imports {name}")
    assert not found, "\n".join(found)
