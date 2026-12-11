# rsviewer

**Mission.** A stream-first results viewer for RealisticSensors captures: many
sensor streams on one shared timeline, inspected in a browser. Extracted from
rsforge 2026-08-17 (`docs/plans/2026-08-17-repo-extraction.md`).
Correction 2026-11-02: `docs/plans/2026-08-17-repo-extraction.md` is archived and is not in the public repository.

**Read first:** `README.md`.

**Standing rules**

1. **From WSL, NEVER run bare `uv run` in this repo** — it rebuilds a venv on
   DrvFs and breaks it partway. Always
   `UV_PROJECT_ENVIRONMENT=~/.venvs/rsviewer uv run ...` (the `dev` dependency
   group, which holds pytest and the gate tools, is installed by default).
   **The env var protects only while the cwd is THIS repo** (2026-08-21): the
   same command run from a sibling checkout resolves that project instead and
   rebuilt `~/.venvs/rsviewer` against it — silently, on a different Python
   (3.12 → 3.13). For cross-repo checks call the interpreter directly,
   `~/.venvs/rsviewer/bin/python`, and put the other tree on `sys.path`.
2. Suite: `UV_PROJECT_ENVIRONMENT=~/.venvs/rsviewer uv run pytest -q` —
   348 tests (2026-10-26), printed counts, never a piped exit code. It takes
   ~2 minutes on this DrvFs checkout, so give it a real timeout. The
   frontend's DOM-free logic is executed too: `tests/js/*.test.mjs` under
   `node --test`, wrapped by `tests/test_frontend_js.py` (skipped loudly with
   no node). That is a TEST harness, not a toolchain — the shipped frontend
   stays no-build, and `test_architecture.py` still forbids node artifacts
   under `frontend/`. **Typing gate, run beside the suite:**
   `UV_PROJECT_ENVIRONMENT=~/.venvs/rsviewer uv run mypy` must say
   `Success: no issues found` (config in `pyproject.toml`, default
   strictness, Python 3.12). **Lint gate, beside it:** with the prefix
   `UV_PROJECT_ENVIRONMENT=~/.venvs/rsviewer uv run`, `ruff check src` must
   say `All checks passed!` and `pydoclint src` must end
   `🎉 No violations 🎉` (each exits 0 when clean; config in
   `pyproject.toml`). The scope is the package; tests/ and
   scripts/ are outside it. mypy, ruff and pydoclint are PINNED in the `dev`
   group: a newer release can turn a gate red with no code change, so move a
   pin on purpose. Every public name carries a NumPy docstring.
   Parameter types are copied textually from the signature's hints, so a
   public function needs them. Returns name their type in prose: a route
   handler must not gain a return annotation, because FastAPI infers
   response_model from it.
3. **Never analyze or test against capture data the owner has not explicitly
   provided.** The suite is entirely synthetic fixtures; ask when a real
   capture is needed.
4. **PROVIDERS are optional and rsviewer names none of them** (2026-08-18,
   R5-R7; pluralized by the adapter-capabilities amendment; generalized past
   rsforge by the providers amendment, 2026-08-20). rsviewer publishes an interface
   (`src/rsviewer/providers.py`) and a convention (`rsviewer_provider.py`);
   a repo brings itself. `src/rsviewer/adapter.py` is the ONLY module that
   reaches a provider, and it names none: the bundled rsforge shim (a
   reference implementation, 2026-08-18 → 2026-08-24) was deleted the day
   rsforge shipped its own `src/rsviewer_provider.py` (rsforge ADR
   0008). A repo found through two roots registers once; a second repo
   claiming an already-registered name is reported, not doubled. Discovery
   looks in exactly three roots (installed entry points → `--provider-path`
   → siblings of this checkout) and **never** at a path derived from loaded
   DATA. Two stream classes, forever: `frame_per_file` and `continuous`.
   Every capability degrades independently and per provider. Do not add a
   provider to `pyproject.toml` and do not import one ANYWHERE, adapter.py
   included — `tests/test_architecture.py` enforces the static form, the
   dynamic form and the three roots, plus core/io layering and the no-build/offline
   frontend (ADR 0005/0006, kept in rsforge `docs/decisions/`). The
   capture-input contract itself is still the plugin's, documented in rsforge
   `docs/contracts/capture-input.md`.
5. **Restoring a sabotage: never `git checkout <file>`.** Sabotage-proving is
   standing practice here, and on 2026-08-18 restoring one that way reverted
   the file to HEAD and silently destroyed that session's uncommitted work on
   it (`loading.py`, re-applied by hand). Copy the file aside first and restore
   from the copy; verify md5-identical.

**Conventions.** Work lands on `main`. Frontend is plain HTML/CSS/JS with no
build step and no external URLs — keep it that way.
