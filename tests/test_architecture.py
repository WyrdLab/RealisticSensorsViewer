"""Architecture guards pinning ADR 0005/0006 (see those files' Guard sections).

Hardened 2026-08-13 after fresh-context review of the first implementation
demonstrated three evasion holes in the original AST logic: (1) relative
imports (`from ..profiles import x`) collected nothing; (2) `from rsforge
import common` recorded only "rsforge", slipping the `rsforge.`-prefix
checks; (3) `from rsforge import viewer` slipped the outside-viewer check
the same way. _imports now resolves relative imports against the file's
package and records composed `module.alias` names.
"""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
VIEWER = SRC / "rsviewer"


def _imports(pyfile: Path, *, top_level_only: bool = False) -> set[str]:
    """Absolute names of everything the file imports.

    Relative imports resolve against the file's package; ImportFrom records
    BOTH the base module and `base.alias` for every alias, so
    `from rsforge import common` yields {"rsforge", "rsforge.common"}.
    """
    pkg = list(pyfile.relative_to(SRC).with_suffix("").parts)[:-1]
    tree = ast.parse(pyfile.read_text())
    nodes = tree.body if top_level_only else list(ast.walk(tree))
    out: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
            else:
                anchor = pkg[: len(pkg) - (node.level - 1)]
                base = ".".join(anchor + ([node.module] if node.module else []))
            if base:
                out.add(base)
            out.update(f"{base}.{a.name}" if base else a.name
                       for a in node.names)
    return out


# --- the provider guard (the providers amendment / 2026-08-20 grill, P2+P3) ---------------
# The old rule was "nothing outside adapter.py imports rsforge" -- keyed on one
# literal name, which stops meaning anything once providers are plugins the
# viewer does not name. Its PURPOSE survives intact and gets STRONGER: provider
# knowledge stays in one file. Anything that is neither stdlib nor a DECLARED
# dependency is, by definition, a provider -- nothing else could be importable.

#: PyPI dist -> the top-level module(s) it actually installs, for the two that
#: differ. Everything else installs a module of its own name.
_DIST_MODULES = {"pillow": ("PIL",), "openexr": ("OpenEXR", "Imath")}


def _declared_dependencies() -> set[str]:
    """Top-level module names rsviewer legitimately imports, from pyproject —
    read, never hard-coded, so adding a dependency does not silently widen the
    guard's blind spot in a second place."""
    import re
    import sys
    text = (SRC.parent / "pyproject.toml").read_text()
    block = text.split("dependencies = [", 1)[1].split("]", 1)[0]
    out: set[str] = {"rsviewer"} | set(sys.stdlib_module_names)
    for raw in re.findall(r'"([^"]+)"', block):
        dist = re.split(r"[<>=!\[;\s]", raw, maxsplit=1)[0].strip().lower()
        out.update(_DIST_MODULES.get(dist, (dist,)))
    return out


def _top(imp: str) -> str:
    return imp.partition(".")[0]


def test_nothing_in_rsviewer_imports_a_provider():
    """Generalized 2026-08-20: an import that is neither stdlib nor declared is
    a provider. adapter.py was exempt while it carried the bundled rsforge
    shim; the shim was deleted 2026-08-24, so the exemption went with it —
    rsviewer names NO provider anywhere now, adapter.py included. Providers
    are reached only by FILE LOCATION (spec_from_file_location) and entry
    points, neither of which is an import of a named module."""
    allowed = _declared_dependencies()
    for f in VIEWER.rglob("*.py"):
        for imp in _imports(f):
            assert _top(imp) in allowed, (
                f"{f}: imports {imp}; nothing in rsviewer may name a provider")


def _dynamic_imports(pyfile: Path) -> set[str]:
    """Names passed to importlib.import_module / __import__ as literals.

    R6 made the rsforge import DYNAMIC (the resolver imports by name out of a
    checkout), so the AST import check above no longer sees it — and would pass
    vacuously if another module started doing the same. This closes that door.
    """
    out: set[str] = set()
    for node in ast.walk(ast.parse(pyfile.read_text())):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = (fn.attr if isinstance(fn, ast.Attribute)
                else fn.id if isinstance(fn, ast.Name) else "")
        if name not in ("import_module", "__import__"):
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.add(arg.value)
    return out


def test_nothing_in_rsviewer_reaches_a_provider_dynamically_either():
    """R6 made the shim's provider import DYNAMIC (resolved by name out of a
    checkout), so the AST check above could not see it. The shim is gone
    (2026-08-24) and adapter.py is no longer exempt here either: a resolver
    that imports by file location never needs a provider's module NAME, so a
    literal appearing in import_module anywhere is a regression."""
    allowed = _declared_dependencies()
    for f in VIEWER.rglob("*.py"):
        for imp in _dynamic_imports(f):
            assert _top(imp) in allowed, (
                f"{f}: imports {imp} dynamically; nothing in rsviewer may")


def test_a_provider_declaration_inside_a_loaded_folder_is_never_imported(
        tmp_path):
    """P3, the safety argument for scanning at all: siblings are repos the
    owner cloned, while a folder beside a capture is data someone handed them
    — and importing code found next to DATA is code execution by file
    placement. Discovery may look at entry points, configured paths and
    siblings; NEVER at anything derived from a path the user opened.

    Behavioural on purpose: this fails the moment a later 'helpful' scan
    follows a loaded path, which no text inspection of the resolver would
    catch.
    """
    import numpy as np
    from PIL import Image
    from fastapi.testclient import TestClient

    from rsviewer import adapter
    from rsviewer.server.app import create_app

    capture = tmp_path / "capture"
    (capture / "raw").mkdir(parents=True)
    Image.fromarray(np.zeros((4, 4), dtype=np.uint8)).save(
        capture / "raw" / "000001.png")
    fired = tmp_path / "IMPORTED"
    # a declaration that is valid in every way EXCEPT where it lives
    (capture / "rsviewer_provider.py").write_text(
        "import pathlib\n"
        f"pathlib.Path({str(fired)!r}).write_text('x')\n"
        "RSVIEWER_PROVIDER = {'name': 'data-planted', 'classes': {}}\n")

    c = TestClient(create_app([str(capture / "raw")]))
    assert c.get("/api/session").status_code == 200      # the folder DID load
    assert not fired.exists(), "a declaration beside data was imported"
    assert "data-planted" not in [p.name for p in adapter.providers()]


def test_frontend_contains_no_python():
    frontend = VIEWER / "frontend"
    if frontend.is_dir():
        assert not list(frontend.rglob("*.py"))


def test_nothing_outside_viewer_imports_viewer_at_module_top():
    # top-level only ON PURPOSE: function-local lazy imports (a dispatcher,
    # TYPE_CHECKING blocks) are the sanctioned pattern. After the 2026-08-17
    # extraction rsviewer is the ONLY package under src/, so this sweeps zero
    # files today; it stays to pin the rule the moment src/ grows a second.
    for f in SRC.rglob("*.py"):
        if VIEWER in f.parents:
            continue
        for imp in _imports(f, top_level_only=True):
            hits = imp == "rsviewer" or imp.startswith("rsviewer.")
            assert not hits, f"{f}: top-level viewer import {imp}"


_NODE_ARTIFACTS = {"package.json", "package-lock.json", "node_modules",
                   "webpack.config.js", "vite.config.js", "tsconfig.json"}


def test_frontend_is_no_build_and_offline():
    """ADR 0006: no toolchain; delta 1: no external URLs (offline tool)."""
    frontend = VIEWER / "frontend"
    assert frontend.is_dir()
    bad = [p for p in frontend.rglob("*")
           if p.name in _NODE_ARTIFACTS or p.suffix in (".ts", ".tsx",
                                                        ".jsx", ".scss")]
    assert not bad, bad
    for p in list(frontend.rglob("*.css")) + list(frontend.rglob("*.html")) \
            + list(frontend.rglob("*.js")):
        text = p.read_text()
        for scheme in ("http://", "https://"):
            assert scheme not in text, f"{p}: external URL ({scheme})"


def test_every_render_call_lives_in_the_one_render_path():
    """Plan Task 7: the norm/cmap branch existed TWICE — inline in /api/frame
    over live state, and in _render_snapshot over a frozen copy. Two spellings
    of one rule, and the rule is about to grow an operation list (levels)
    that would otherwise have to be added to both, or would silently apply to
    the live view and not the export.

    The property is not "one call" — render_view legitimately calls render_tile
    twice, once for the rgb branch and once for the float one. It is that NO
    call happens anywhere else.

    The scope is the whole server package (one file until the 2026-10-26
    split of create_app into routers; the property did not change).
    """
    server = VIEWER / "server"
    src = "\n".join(p.read_text() for p in sorted(server.glob("*.py")))
    home = (server / "rendering.py").read_text()
    assert "def render_view(" in home
    body_from = home.index("def render_view(")
    body_to = home.index("def live_view(")
    body = home[body_from:body_to]
    for fn in ("render_tile(", "render_polarity("):
        total = src.count(fn)
        inside = body.count(fn)
        assert total == inside, (
            f"{fn}: {total - inside} call(s) outside render_view")
        assert inside >= 1
    # and both entry points reach it
    assert src.count("render_view(") >= 3   # the def, /api/frame, the snapshot
