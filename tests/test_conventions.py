"""Conventions the design records as enforced rules (rule:http-only-no-zmq, rule:code-style-and-commits)."""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "qs"


def test_no_zeromq_anywhere_in_qs() -> None:
    offenders = []
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        if re.search(r"^\s*(import|from)\s+(zmq|bluesky_queueserver|bluesky\.callbacks\.zmq)\b", text, re.M):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"HTTP only: these modules import 0MQ machinery: {offenders}"

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    runtime = [d.lower() for d in pyproject["project"]["dependencies"]]
    for dep in runtime:
        assert not dep.startswith(("pyzmq", "zmq", "bluesky-queueserver")), (
            f"runtime dependency {dep!r} brings 0MQ"
        )


def test_python_floor_and_no_future_annotations_in_profile_fixtures() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["requires-python"] == ">=3.12"
    # Profile fixtures are executed like IPython startup files; a future import there would hide
    # the loader defect that tests/test_profile_source.py guards against.
    for path in (ROOT / "tests" / "profiles").rglob("*.py"):
        assert "from __future__ import annotations" not in path.read_text(), path


def test_event_kinds_are_never_written_as_bare_strings() -> None:
    """Every engine event kind comes from ``EventKind`` (rule:code-style-and-commits, StrEnum).

    The kinds were 40 bare literals across 8 modules until 2026-09-11, and the websocket
    router held the "status changed" set twice. A kind missing from one copy makes the UI
    stop updating silently rather than fail, so the vocabulary has one definition and this
    test is what keeps it that way. Checked structurally, not by grepping for the strings:
    ``re_state`` is also a status-document key and ``device_progress`` a wire payload key,
    and neither of those is an event kind.
    """
    from qs.engine import EventKind

    values = {k.value for k in EventKind}
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        if path.name == "events.py" and path.parent.name == "engine":
            continue  # the enum's own definition
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            # bus.emit("queue_state", ...) — the kind must be an EventKind member
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "emit"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value in values
            ):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} emit({node.args[0].value!r})")
            # event.kind == "console_output" / event.kind in {...}
            if (
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Attribute)
                and node.left.attr == "kind"
            ):
                for comparator in node.comparators:
                    literals = (
                        [comparator]
                        if isinstance(comparator, ast.Constant)
                        else getattr(comparator, "elts", [])
                    )
                    for lit in literals:
                        if isinstance(lit, ast.Constant) and lit.value in values:
                            offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} kind == {lit.value!r}")
    assert offenders == [], "use EventKind, not bare strings: " + "; ".join(offenders)


# ---- black boxes (rule:qs-package-black-box-contracts) -----------------------------------
#
# A box is each package under src/qs and each loose module beside them (errors, diagnostics).
# Its contract is its ``__all__`` plus the ``Contract`` section of its docstring; everything
# else inside it may be rewritten freely as long as the contract and tests/test_<box>_contract.py
# still hold.

BOXES = sorted(
    {p.parent.name for p in SRC.glob("*/__init__.py")}
    | {p.stem for p in SRC.glob("*.py") if p.stem != "__init__"}
)
CONTRACT_FIELDS = ("Accepts:", "Returns:", "Raises:", "Emits:")
_SIG = r"(?P<name>[A-Za-z_]\w*)(?P<params>\([^`]*?\))?(?: -> (?P<ret>[^`]+))?``(?:\s+(?P<text>\S.*))?$"
_ENTRY = re.compile(r"^``" + _SIG)
_METHOD = re.compile(r"^    ``\." + _SIG)
_IMPLEMENTS = re.compile(r"^    Implements ``(?P<name>(?:qs\.\w+\.)?[A-Za-z_]\w*)``")


def _box(name: str):
    return importlib.import_module(f"qs.{name}")


def _published(name: str) -> set[str]:
    return set(getattr(_box(name), "__all__", ()))


def _param_names(params: str) -> list[str]:
    inner = params[1:-1].strip()
    if not inner:
        return []
    names = []
    for part in inner.split(","):
        part = part.strip().split("=")[0].split(":")[0].strip()
        if part and part not in ("*", "/"):
            names.append(part.lstrip("*"))
    return names


def _signature_names(obj) -> list[str]:
    return [p for p in inspect.signature(obj).parameters if p not in ("self", "cls")]


def _return_text(obj) -> str:
    annotation = inspect.signature(obj).return_annotation
    if isinstance(annotation, str):
        return " ".join(annotation.split())
    return getattr(annotation, "__name__", repr(annotation))


def _skeleton(name: str, obj) -> str:
    try:
        params = ", ".join(_signature_names(obj))
        if inspect.isclass(obj):
            return f"``{name}({params})``"
        return f"``{name}({params}) -> {_return_text(obj)}``"
    except (TypeError, ValueError):
        return f"``{name}``"


def _own_public_methods(cls) -> dict[str, object]:
    found = {}
    for key, value in vars(cls).items():
        if key.startswith("_"):
            continue
        if isinstance(value, property):
            found[key] = value
        elif isinstance(value, (staticmethod, classmethod)):
            found[key] = value.__func__
        elif inspect.isfunction(value):
            found[key] = value
    return found


def _defines_init(cls) -> bool:
    if getattr(cls, "_is_protocol", False):
        return False  # a Protocol is implemented, never constructed
    return any("__init__" in vars(k) for k in cls.__mro__[:-1] if k.__module__.startswith("qs."))


def _contract_problems(box: str) -> list[str]:
    module = _box(box)
    exported = getattr(module, "__all__", None)
    if exported is None:
        return [f"qs.{box} has no __all__"]
    doc = inspect.getdoc(module) or ""
    lines = doc.splitlines()
    try:
        start = lines.index("Contract") + 2
    except ValueError:
        return [f"qs.{box} docstring has no 'Contract' section (a line 'Contract' underlined with '-')"]
    problems, entries = _parse_contract(box, lines[start:])
    return problems + _check_entries(box, module, exported, entries)


def _contract_entries(box: str) -> dict[str, dict]:
    lines = (inspect.getdoc(_box(box)) or "").splitlines()
    return _parse_contract(box, lines[lines.index("Contract") + 2 :])[1] if "Contract" in lines else {}


def _logical_lines(section: list[str]) -> list[str]:
    """Join a signature wrapped over several lines back into one (src lines stop at 110)."""
    joined: list[str] = []
    for line in section:
        if joined and joined[-1].count("``") % 2:
            joined[-1] += " " + line.strip()
        else:
            joined.append(line)
    return [re.sub(r"\( ", "(", re.sub(r" \)", ")", ln)) for ln in joined]


def _parse_contract(box: str, section: list[str]) -> tuple[list[str], dict[str, dict]]:
    problems = [
        f"qs.{box} Contract lacks '{f}'"
        for f in CONTRACT_FIELDS
        if not any(ln.startswith(f) for ln in section)
    ]
    entries: dict[str, dict] = {}
    current = None
    described: dict[str, bool] = {}
    last = None  # the entry or method a deeper-indented line would describe
    for line in _logical_lines(section):
        if m := _ENTRY.match(line):
            current = entries.setdefault(m["name"], {"m": m, "methods": {}, "implements": []})
            last, depth = m["name"], 4
            described[last] = bool(m["text"])
        elif current is not None and (m := _METHOD.match(line)):
            current["methods"][m["name"]] = m
            last, depth = f"{current['m']['name']}.{m['name']}", 8
            described[last] = bool(m["text"])
        elif current is not None and (m := _IMPLEMENTS.match(line)):
            current["implements"].append(m["name"])
        elif last and line.startswith(" " * depth) and line.strip() and not line.strip().startswith("``"):
            described[last] = True
        elif line.startswith("``"):
            problems.append(f"qs.{box}: unreadable entry {line!r} (want ``name(params) -> T``  what it does)")
    problems += [
        f"qs.{box}: {name} says nothing about what it does" for name, ok in described.items() if not ok
    ]
    return problems, entries


def _check_entries(box: str, module, exported, entries: dict[str, dict]) -> list[str]:
    problems: list[str] = []
    for name in sorted(set(exported) - set(entries)):
        problems.append(
            f"qs.{box}: {name} is published but has no Contract entry; start with {_skeleton(name, getattr(module, name))}"
        )
    for name in sorted(set(entries) - set(exported)):
        problems.append(f"qs.{box}: Contract describes {name}, which is not in __all__")

    for name in sorted(set(exported) & set(entries)):
        obj, m = getattr(module, name), entries[name]["m"]
        is_function = inspect.isfunction(obj)
        constructed = inspect.isclass(obj) and _defines_init(obj) and not issubclass(obj, BaseException)
        if is_function or constructed:
            if m["params"] is None:
                problems.append(f"qs.{box}: {name} entry must show its inputs: {_skeleton(name, obj)}")
            elif _param_names(m["params"]) != _signature_names(obj):
                problems.append(
                    f"qs.{box}: {name} inputs {_param_names(m['params'])} != code {_signature_names(obj)}"
                )
        if is_function and (m["ret"] or "").strip() != _return_text(obj):
            problems.append(f"qs.{box}: {name} output {m['ret']!r} != code {_return_text(obj)!r}")
        if not inspect.isclass(obj):
            continue
        covered = set(entries[name]["methods"])
        for protocol in entries[name]["implements"]:
            *where, proto = protocol.split(".")
            pool = _contract_entries(where[1]) if where else entries
            if proto not in pool:
                problems.append(f"qs.{box}: {name} implements {protocol}, which no Contract describes")
            covered |= set(pool.get(proto, {}).get("methods", {}))
        methods = _own_public_methods(obj)
        for meth in sorted(set(methods) - covered):
            problems.append(
                f"qs.{box}: {name}.{meth} is public but not in the Contract; add "
                f"    {_skeleton('.' + meth, methods[meth].fget if isinstance(methods[meth], property) else methods[meth])}"
            )
        for meth in sorted(set(entries[name]["methods"]) - set(methods)):
            problems.append(f"qs.{box}: Contract lists {name}.{meth}, which the code does not define")
        for meth, mm in entries[name]["methods"].items():
            if meth not in methods:
                continue
            target = methods[meth]
            if isinstance(target, property):
                if (mm["ret"] or "").strip() != _return_text(target.fget):
                    problems.append(
                        f"qs.{box}: {name}.{meth} -> {mm['ret']!r} != code {_return_text(target.fget)!r}"
                    )
                continue
            if mm["params"] is None or _param_names(mm["params"]) != _signature_names(target):
                problems.append(
                    f"qs.{box}: {name}.{meth} inputs {mm['params']} != code {_signature_names(target)}"
                )
            if (mm["ret"] or "").strip() != _return_text(target):
                problems.append(
                    f"qs.{box}: {name}.{meth} output {mm['ret']!r} != code {_return_text(target)!r}"
                )
    return problems


def test_every_box_publishes_a_complete_contract() -> None:
    """Every box says what it accepts, returns, raises and emits, for every name it publishes.

    AJ, 2026-12-08: "clearly define what the inputs and outputs are for any module (black box),
    so that if somebody doesn't like how any module is coded (internally), it could be reworked
    easily as long as it adheres to the interface spec". The spec lives in the box's docstring,
    apart from the files a rework would replace, and this test holds it to the code: every
    published name and every public method is listed, with the code's parameter names and the
    code's return annotation, so the spec cannot drift from what the box really offers.
    """
    problems = [p for box in BOXES for p in _contract_problems(box)]
    assert problems == [], f"{len(problems)} contract problem(s):\n  " + "\n  ".join(problems)


def _qs_imports(tree: ast.AST):
    """Every qs import in a file, deferred or not, as (lineno, module, names)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "qs":
            yield node.lineno, node.module, [a.name for a in node.names]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "qs":
                    yield node.lineno, alias.name, []


def _reach_ins(path: Path, own_box: str | None) -> list[str]:
    offenders = []
    for lineno, module, names in _qs_imports(ast.parse(path.read_text())):
        parts = module.split(".")
        where = f"{path.relative_to(ROOT)}:{lineno}"
        if len(parts) == 1:
            stray = [n for n in names if n not in BOXES and n != "__version__"]
            if stray:
                offenders.append(f"{where} imports {stray} from qs")
            continue
        target = parts[1]
        if target not in BOXES or target == own_box:
            continue
        if len(parts) > 2 or not names:
            offenders.append(f"{where} reaches into {module} — use 'from qs.{target} import ...'")
            continue
        hidden = sorted(set(names) - _published(target))
        if hidden:
            offenders.append(f"{where} imports {hidden} from qs.{target}, which does not publish them")
    return offenders


def test_boxes_are_addressed_through_their_published_surface() -> None:
    """One box reaches another only through the names it publishes, never into its files.

    By 2026-09-11 there were 34 imports reaching past a connector into a submodule and six
    symbols crossing a boundary on no ``__all__``. Deferred imports (inside a function) were
    exempt until 2026-12-08, for one case: the composition root importing the three concrete
    profile sources lazily, on the premise that publishing them would import happi and BITS
    eagerly. Measured 2026-12-08, that premise never held — both have always been imported
    inside ``load()`` — so the classes are published and the exemption is gone.

    Only ``src/qs`` is checked here: a white-box test may reach inside the box it tests. The
    contract tests are held to the published surface by the next test.
    """
    offenders = []
    for path in SRC.rglob("*.py"):
        relative = path.relative_to(SRC)
        own = relative.parts[0] if len(relative.parts) > 1 else relative.stem
        offenders += _reach_ins(path, own)
    assert offenders == [], "these reach past a box's published surface:\n  " + "\n  ".join(offenders)


def test_every_box_has_a_contract_test_that_uses_only_published_names() -> None:
    """tests/test_<box>_contract.py exists for every box, names everything the box publishes,
    and reaches every box, its own included, only through published names — so it still passes
    after any rework of the internals that keeps the contract."""
    problems = []
    for box in BOXES:
        path = ROOT / "tests" / f"test_{box}_contract.py"
        if not path.exists():
            problems.append(f"{path.relative_to(ROOT)} is missing")
            continue
        problems += _reach_ins(path, own_box=None)
        tree = ast.parse(path.read_text())
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        # an imported name counts as used: ruff (F401) already refuses an import nobody uses
        used |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        for name in sorted(_published(box) - used):
            problems.append(f"{path.relative_to(ROOT)} never uses qs.{box}.{name}")
    assert problems == [], f"{len(problems)} contract-test problem(s):\n  " + "\n  ".join(problems)
