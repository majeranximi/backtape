"""Samosprawdzenie tłumaczeń: każdy napis w _() ma wersję angielską, a nic nie przesłania funkcji _."""
import ast, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backtape.i18n import EN, TRACK_NAMES

errors = []
for f in pathlib.Path("backtape").glob("*.py"):
    tree = ast.parse(f.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
            arg = node.args[0] if node.args else None
            if isinstance(arg, ast.Constant) and arg.value not in EN:
                errors.append(f"{f.name}:{node.lineno} brak tłumaczenia: {arg.value!r}")
        if isinstance(node, (ast.FunctionDef, ast.Lambda)):
            a = node.args
            names = [x.arg for x in a.args + a.kwonlyargs] + [x.arg for x in (a.vararg, a.kwarg) if x]
            body = node.body if isinstance(node.body, list) else [node.body]
            uses = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_"
                       for b in body for n in ast.walk(b))
            if "_" in names and uses:
                errors.append(f"{f.name}:{node.lineno} parametr '_' przesłania tłumaczenie")
        if isinstance(node, ast.FunctionDef):
            assigned = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            uses = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_" for n in ast.walk(node))
            if "_" in assigned and uses:
                errors.append(f"{f.name}:{node.lineno} przypisanie do '_' w funkcji używającej tłumaczeń")
for pl in ("Gra", "Mikrofon"):
    assert pl in TRACK_NAMES
print("\n".join(errors) or "OK: tłumaczenia kompletne")
sys.exit(1 if errors else 0)
