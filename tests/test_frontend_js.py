"""The frontend's DOM-free logic, executed.

ADR 0006 keeps the SHIPPED frontend no-build — no bundler, no node_modules,
no package.json, and `tests/test_architecture.py` holds that for everything
under `frontend/`. This runs node over `tests/js/` instead, which is outside
that tree: a test harness, not a toolchain. Node 22 imports bare `.js` ES
modules directly, so nothing has to be renamed, transpiled or configured.

Skipped, loudly, when node is absent — the alternative is a suite that
silently stops checking the half of the codebase written in JavaScript.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS_TESTS = ROOT / "tests" / "js"


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not on PATH — frontend logic unverified")
def test_frontend_logic_under_node():
    # cwd is the test dir: `node --test` AUTO-DISCOVERS `*.test.mjs` there,
    # while passing the directory as an argument makes node try to import it
    # as a module. Discovery also means a new test file needs no wiring here.
    # The reporter is named: without a terminal, Node 22 prints tap ("# fail 0") and newer ones spec ("ℹ fail 0").
    r = subprocess.run(["node", "--test", "--test-reporter=tap"], capture_output=True, text=True,
                       cwd=JS_TESTS, timeout=120)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    # a harness that silently ran zero tests would pass forever
    assert "# fail 0" in r.stdout
    assert "# pass 0" not in r.stdout
