"""Config and open-with routes.

The server-side folder browser, the open-with mapping, provider pointers,
the config read, and the two same-host launch actions (open a frame in an
external tool, reveal its folder), with the WSL->Windows launching they
need.
"""
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from rsviewer.adapter import (configure, configured_paths,
                              discovery_available, discovery_source,
                              resolved_info)
from rsviewer.core.registry import PROFILES
from rsviewer.core.streams import is_continuous
from rsviewer.server.context import ViewerContext, get_ctx
from rsviewer.server.uiconfig import save_open_with, save_provider_paths


router = APIRouter()


# D17: WSL→Windows launching. A viewer served FROM WSL is normally driven from
# a Windows browser and configured with Windows tools, and a Windows binary
# cannot open a /mnt/... path. These three live at module level so a test can
# monkeypatch them — the argv construction is what is under test; a GUI is
# never launched from the suite.
_PROC_VERSION = Path("/proc/version")


def _is_wsl() -> bool:
    """Tell whether this runs under WSL.

    The kernel version string carries 'microsoft' under WSL1 and WSL2.
    """
    try:
        return "microsoft" in _PROC_VERSION.read_text().lower()
    except OSError:
        return False


# The suffixes WSL interop launches through Windows — each one therefore needs
# `wslpath -w` on its arguments (batch-3 review N8; .exe was the whole list).
_WIN_EXE_SUFFIXES = (".exe", ".bat", ".cmd", ".com")


def _to_windows_path(p: str) -> str:
    """Translate a WSL path to its Windows form with `wslpath -w`.

    `wslpath -w` is the AUTHORITY — mount points are configurable, so a
    hand-rolled /mnt/c -> C: rule is a guess. A failure returns the input
    unchanged: an untranslated path is a visible failure at the tool, while a
    guessed one is a wrong file opened silently.
    """
    try:
        r = subprocess.run(["wslpath", "-w", p], capture_output=True,
                           text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return p
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else p


def _reveal_argv(folder: str) -> list[str]:
    """Build the argv that reveals ``folder`` in the platform's file manager.

    WSL first (that is where this runs).
    """
    if _is_wsl():
        return ["explorer.exe", _to_windows_path(folder)]
    if sys.platform == "darwin":
        return ["open", folder]
    if os.name == "nt":
        return ["explorer", folder]
    return ["xdg-open", folder]


@router.get("/api/browse")
def browse(path: str | None = None, files: int = 0,
           ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/browse: list a server directory (D1).

    The browser cannot yield a SERVER path, so the server lists its own
    directories. Deliberately revisits spec Decision 7 (v1 shipped).
    No jail beyond the server user's permissions — the owner's call.

    D18: `files=1` also lists regular files, for the external-tool command
    picker (choosing the BINARY, which is a file, not a folder). Folder
    picking never asks for them — a capture directory holds hundreds of
    frames and listing them would cost a DrvFs stat per entry for nothing.

    Parameters
    ----------
    path : str | None
        The directory; None starts beside the first loaded root, else in
        the home dir.
    files : int
        Non-zero also lists regular files (default 0).
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``path`` (resolved), ``parent`` (None at the root), ``dirs`` and,
        with ``files``, ``files``: names sorted case-folded, hidden entries
        skipped.

    Raises
    ------
    HTTPException
        400 when the path is not a directory, is not readable, or cannot be
        listed.
    """
    if path is None:
        roots = ctx.vs.load_roots
        base = Path(roots[0]).parent if roots else Path.home()
    else:
        base = Path(path)
    try:                                   # F7: symlink loops, races
        base = base.resolve()
        if not base.is_dir():
            raise HTTPException(400, {"reason": f"not a directory: {base}"})
        with os.scandir(base) as it:            # scandir: DrvFs lesson
            entries = [(e.name, e.is_dir()) for e in it
                       if not e.name.startswith(".")]
    except PermissionError:
        raise HTTPException(400, {"reason": f"permission denied: {base}"})
    except (OSError, RuntimeError) as e:
        raise HTTPException(400, {"reason": f"cannot list {base}: {e}"})
    # Owner report 2026-08-26: "d things at the very bottom". Bare
    # sorted() is byte order — every capital before every lowercase —
    # so `Projects` led and a lowercase project folder trailed. A person reads this
    # list: fold case, keep the raw name as the tie-break so the order
    # is still total. tests/test_browse.py holds it.
    def by_name(n: str) -> tuple[str, str]:
        return (n.casefold(), n)

    out = {"path": str(base),
           "parent": str(base.parent) if base.parent != base else None,
           "dirs": sorted((n for n, isdir in entries if isdir), key=by_name)}
    if files:
        out["files"] = sorted((n for n, isdir in entries if not isdir),
                              key=by_name)
    return out


@router.get("/api/open-with")
def get_open_with(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/open-with: return the open-with mapping.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        Extension to command template.
    """
    return dict(ctx.open_with)


_OW_MAX_ENTRIES, _OW_MAX_LEN = 64, 500
# batch-3 review N7: BOTH separators. `C:/Program Files/x.exe {path}` keeps
# its slashes through the posix split but still splits on the space, so it
# is broken in exactly the way the backslash spelling is — and the same fix
# (quote the binary) repairs both.
_WIN_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


@router.put("/api/open-with")
def put_open_with(body: dict, request: Request,
                  ctx: ViewerContext = Depends(get_ctx)):
    """PUT /api/open-with: replace the open-with mapping.

    Edits apply at once (the same live dict) and persist when the app has a
    config dir. Same-host only (1.5-F19): the mapping is what
    open-external runs.

    Parameters
    ----------
    body : dict
        Extension (with its dot) to command template containing
        ``{path}``; at most 64 entries of at most 500 characters.
    request : Request
        The request, for the same-host check.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        The new mapping, extensions lowercased.

    Raises
    ------
    HTTPException
        400 for too many entries, a malformed or overlong entry, a template
        that cannot be rendered, or an unquoted Windows path; 403 from
        another host.
    """
    _require_local(request)
    if len(body) > _OW_MAX_ENTRIES:
        raise HTTPException(400, {"reason":
            f"at most {_OW_MAX_ENTRIES} entries ({len(body)} given)"})
    for ext, tmpl in body.items():
        if not (isinstance(ext, str) and ext.startswith(".")
                and isinstance(tmpl, str) and "{path}" in tmpl):
            raise HTTPException(400, {"reason":
                f"entries must be '.ext': 'cmd {{path}}' — bad: {ext}"})
        if len(tmpl) > _OW_MAX_LEN:
            raise HTTPException(400, {"reason":
                f"{ext}: template longer than {_OW_MAX_LEN} chars"})
        # F6: a template that cannot be rendered fails at LAUNCH time,
        # far from the edit that broke it. Dry-run it exactly as
        # open_external will (shlex.split, then per-token format).
        try:
            toks = shlex.split(tmpl)
            for tok in toks:
                tok.format(path="/x")
        except (ValueError, KeyError, IndexError) as e:
            raise HTTPException(400, {"reason":
                f"{ext}: cannot render template ({type(e).__name__}: {e})"})
        # D18 probe of record (2026-08-17): the split is POSIX, and a bare
        # Windows command loses its backslashes AND splits on the space —
        #   C:\Program Files\x.exe {path} -> ['C:Program','Filesx.exe',...]
        # posix=False keeps the backslashes but still splits on the space,
        # so it is no better. Quoting the binary is the ONE spelling that
        # survives, and it survives under the posix split already in use:
        #   "C:\Program Files\x.exe" {path} -> ['C:\Program Files\x.exe',…]
        # The split therefore stays POSIX (nothing existing changes) and
        # the one broken shape is refused at EDIT time, with the fix in the
        # message — pinned by test_open_with_windows_template_* .
        # N7: the test is QUOTING, not the surviving backslashes — an odd
        # number of quotes before the drive letter means it sits inside a
        # quoted run, which is the one spelling that round-trips. That
        # covers `C:/...` (no backslash to lose) with one rule.
        if any(tmpl.count('"', 0, m.start()) % 2 == 0
               for m in _WIN_DRIVE.finditer(tmpl)):
            raise HTTPException(400, {"reason":
                f"{ext}: a Windows path must be double-quoted or the "
                f'split eats it — write "C:\\dir\\app.exe" '
                "{path}"})
    ctx.open_with.clear()                 # same dict: edits apply immediately
    ctx.open_with.update({k.lower(): v for k, v in body.items()})
    if ctx.config_dir:
        save_open_with(ctx.config_dir, ctx.open_with)
    return dict(ctx.open_with)


@router.put("/api/config/providers")
def put_providers(body: dict, request: Request,
                  ctx: ViewerContext = Depends(get_ctx)):
    """PUT /api/config/providers: re-point the providers at runtime.

    #9 (feedback wave), generalized by the providers amendment. A bad path must not poison
    the adapter — restore the previous pointers before reporting the 400
    (configure() raises on request paths, R7). Persisted when the app has a
    config dir. Same-host only (1.5-F19): a provider is code the server
    imports.

    Parameters
    ----------
    body : dict
        ``provider_paths``: a list of non-empty strings, one string, or None
        (none).
    request : Request
        The request, for the same-host check.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``discovery`` (``available``, ``source``) and ``providers`` (as
        ``adapter.resolved_info``).

    Raises
    ------
    HTTPException
        400 for a missing or malformed ``provider_paths``, or a path that
        holds no provider; 403 from another host.
    """
    _require_local(request)
    if "provider_paths" not in body:
        raise HTTPException(400, {"reason":
            "body needs provider_paths (list of strings, or null)"})
    new = body["provider_paths"]
    if isinstance(new, str):
        new = [new]
    if new is None:
        new = []
    if not isinstance(new, list) or any(not isinstance(s, str) or not s
                                        for s in new):
        raise HTTPException(400, {"reason":
            "provider_paths must be a list of non-empty strings, or null"})
    # prev comes from the ADAPTER, not the persisted file: an embedded
    # create_app (no ctx.config_dir) still has live flag-configured
    # pointers to restore (review finding 10)
    prev = configured_paths()
    try:
        configure(new)
    except ValueError as e:
        try:
            configure(prev)
        except ValueError:
            configure(None)   # prev vanished since startup: honest
                              # fallback to entry-point/sibling lookup
        raise HTTPException(400, {"reason": str(e)})
    if ctx.config_dir:
        save_provider_paths(ctx.config_dir, new)
    return {"discovery": {"available": discovery_available(),
                          "source": discovery_source()},
            "providers": resolved_info()["providers"]}


@router.get("/api/config")
def config(ctx: ViewerContext = Depends(get_ctx)):
    """GET /api/config: return what the settings and appbar show.

    Parameters
    ----------
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``open_with`` (the configured extensions), ``kinds``, ``discovery``
        (``adapter.resolved_info()``), ``export_dir``, ``has_ffmpeg``,
        ``load_workers``, ``ram`` (the cache meter) and ``host``.
    """
    return {"open_with": sorted(ctx.open_with),
            "kinds": sorted(PROFILES),      # D2 "treat as" choices
            # R5/R7/X5: never leave discovery's state invisible — an
            # absent classifier looks exactly like a capture of bare
            # folders, and a STALE one looked exactly like a broken
            # viewer (the .evt2 incident, 2026-08-18). Superset of the
            # old {available, source}.
            "discovery": resolved_info(),
            "export_dir": ctx.export_dir,
            "has_ffmpeg": shutil.which("ffmpeg") is not None,
            "load_workers": ctx.workers,        # Z2: effective (clamped)
            # P9/P14: ONE budget, named shares — what the appbar meter
            # reads. Carries each share's refusal note, so an item too
            # big to cache stops being an invisible rebuild-every-request.
            "ram": ctx.cache.usage(),
            "host": socket.gethostname()}


def _require_local(request: Request, path=None) -> None:
    """Refuse a request from another host with a 403 (F10).

    Both launch actions are same-host only, and both hand the path back in
    the refusal so it can still be copied. The two config PUTs that decide
    what runs (open-with templates, provider paths) are same-host too
    (1.5-F19) and have no path to hand back. This checks the client IP
    only; a DNS-rebound browser passes it, and the Host check
    (``hostcheck``) is what stops that.

    Because it is the client IP, "same host" means a loopback connection:
    a browser at ``localhost``, ``127.0.0.1`` or ``[::1]``. With a LAN
    ``--host``, a browser on the server's own machine that opens the LAN
    address connects from that address, not loopback, and is refused too:
    the open-with templates and provider paths then change only through a
    loopback address or the command-line flags.
    """
    host = request.client.host if request.client else ""
    assume = request.app.state.assume_local
    local = (assume if assume is not None
             else host in ("127.0.0.1", "::1"))
    if not local:
        detail = {"reason": f"server is running on {socket.gethostname()}, "
                            "not on this machine"}
        if path is not None:
            detail["path"] = str(path)
        raise HTTPException(403, detail)


# NOTE: a cross-site page can POST here without a preflight only as a
# "simple" request: a text/plain, form or multipart body, or a body with no
# Content-Type. FastAPI parses a body as JSON only for application/json (or
# +json); with no Content-Type it does so only when strict_content_type is
# False, and its default is True (fastapi/routing.py, request body reading,
# in the locked 0.141.1). Either way ``body: dict`` then fails validation
# (422) and no launch runs. So this and every JSON-body route depend on that
# default; an Origin check would remove the dependency (1.5-F19, not done).
@router.post("/api/open-external")
def open_external(body: dict, request: Request,
                  ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/open-external: open a frame in its configured external tool.

    Same-host only (F10). A Windows binary launched from WSL gets the
    Windows form of the path (D17).

    Parameters
    ----------
    body : dict
        ``sid`` and ``key``: the frame to open.
    request : Request
        The request, for the same-host check and the launcher.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``launched`` (True) and ``path``.

    Raises
    ------
    HTTPException
        404 when the stream has no frame at the key (or the stream is
        unknown); 400 when no template is configured for its extension;
        403 from another host.
    """
    s = ctx.stream(body.get("sid", ""))
    key = body.get("key")
    path = s.index.get(key)
    if path is None:
        raise HTTPException(404, {"reason": "no frame at key"})
    _require_local(request, path)
    tmpl = ctx.open_with.get(path.suffix.lower())
    if not tmpl:
        raise HTTPException(400, {
            "reason": f"no open-with template configured for "
                      f"{path.suffix.lower()}"})
    toks = shlex.split(tmpl)
    # D17: a WINDOWS binary launched from WSL cannot open a /mnt/... path.
    # The binary's suffix is the signal (case-insensitive) — the template
    # is the only thing that knows which world the tool lives in.
    # batch-3 review N8: .bat/.cmd/.com run through Windows interop exactly
    # as .exe does, so they want a Windows path for the same reason. The
    # rule is "the suffixes WSL interop hands to Windows", not ".exe".
    target = str(path)
    if toks and toks[0].lower().endswith(_WIN_EXE_SUFFIXES) and _is_wsl():
        target = _to_windows_path(target)
    argv = [t.format(path=target) if "{path}" in t else t for t in toks]
    request.app.state.launcher(argv)
    return {"launched": True, "path": str(path)}


@router.post("/api/open-folder")
def open_folder(body: dict, request: Request,
                ctx: ViewerContext = Depends(get_ctx)):
    """POST /api/open-folder: reveal a frame's folder in the file manager.

    D17 / M1: same F10 gate (same host only, else 403). With a key the
    stream has a frame at, the frame's parent folder is revealed. A key is
    optional — without one (or with one this stream has no frame at) the
    stream's own folder is revealed: its ``path`` for a frame-per-file
    stream, the folder holding the source file for a continuous one. Always
    a folder, never a file; the file is not selected in it.

    Parameters
    ----------
    body : dict
        ``sid`` and, optionally, ``key``.
    request : Request
        The request, for the same-host check and the launcher.
    ctx : ViewerContext
        The app's shared state (injected).

    Returns
    -------
    dict
        ``launched`` (True) and ``path``: the folder passed to the file
        manager.

    Raises
    ------
    HTTPException
        403 from another host; 404 for an unknown stream.
    """  # noqa: DOC502 -- both come from helpers (_require_local, ctx.stream)
    s = ctx.stream(body.get("sid", ""))
    key = body.get("key")
    frame = s.index.get(key) if key is not None else None
    if frame is not None:
        folder = Path(frame).parent
    elif is_continuous(s):
        folder = Path(s.path).parent        # s.path is the source FILE
    else:
        folder = Path(s.path)
    _require_local(request, folder)
    request.app.state.launcher(_reveal_argv(str(folder)))
    return {"launched": True, "path": str(folder)}
