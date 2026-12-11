"""The viewer's ONE point of contact with providers.

Spec Decision 9; R5-R7; the adapter-capabilities amendment, revised by the providers
amendment / the 2026-08-20 grill.

**rsviewer names no provider** (P2). It publishes an interface
(``providers.py``) and a convention, and a repo brings itself by declaring a
module-level ``RSVIEWER_PROVIDER`` dict in a module called
``rsviewer_provider``. rsforge was resolved BY NAME here from 2026-08-18
and, from 2026-08-20 to 2026-08-24, through one deliberate exception at the
bottom of this file: a BUNDLED SHIM for rsforge,
written against the same public interface -- a reference implementation that
proved the interface sufficient and kept rsforge working with no cross-repo
coordination. It deleted itself the day rsforge shipped its own
``src/rsviewer_provider.py`` (rsforge ADR 0008), 2026-08-24. rsviewer now
names no provider ANYWHERE, adapter.py included, and
``tests/test_architecture.py`` enforces that for this file too: providers are
reached only by FILE LOCATION (``spec_from_file_location``) and entry points.

Discovery looks in exactly THREE roots (P3), in this order:

  1. installed entry points, group ``rsviewer.providers``;
  2. every explicitly configured ``--provider-path``;
  3. siblings of this checkout, when running from a source tree.

and NEVER anywhere derived from a data path the user opened. That last clause
is the whole safety argument for scanning at all: siblings are repos the owner
cloned, while a folder beside a capture is data someone handed them, and
importing code found next to data is code execution by file placement.
``tests/test_architecture.py`` pins the three roots so a later "helpful" scan
next to a capture fails the suite.

Resolution order is precedence order: a configured path beats a sibling GUESS
at the same extension. A configured path that yields NO provider is a HARD
error naming the path -- it is a request. A sibling that yields nothing is
silent -- it is a guess. (R7, generalized past rsforge.)

Steps 2 and 3 import out of an UNINSTALLED checkout. Each provider's import
is isolated: one that raises degrades ITSELF and is reported through
``provider_errors()``; it never stops the viewer (the adapter-capabilities amendment's independent
degradation, per provider now).

Nothing else in rsviewer may reach outside the package -- tests/test_architecture.py.
"""
from __future__ import annotations

import importlib.util
import os as _os
import sys
import threading as _threading
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from . import providers as _P

#: the module a repo ships to declare itself (P2 -- a convention, not a name)
_CONVENTION = "rsviewer_provider"
#: the entry-point group an installed provider registers under
_ENTRY_GROUP = "rsviewer.providers"

_registry = _P.Registry()
_errors: list[str] = []             # "<source>: <why>" for the UI/Log
_configured: list[str] = []         # the --provider-path pointers, in order
_done = False
_added: list[str] = []              # sys.path entries THIS adapter appended
#: convention files already imported this resolve -- see _from_root
_loaded_files: set[str] = set()
#: <source path> -> short commit, best effort. Cleared on every re-configure.
_commit_cache: dict[str, Optional[str]] = {}

# One lock over (re)configuration and resolution: the runtime PUT can
# re-point providers while the background loader resolves/uses them (W1+#9);
# without this, an eviction can interleave with a resolve (review finding 11).
_LOCK = _threading.RLock()


class DiscoveryUnavailable(RuntimeError):
    """A capability was called when no provider supplies it."""


# --- resolution --------------------------------------------------------------

def _forget_checkout_imports() -> None:
    """Drop the sys.path entries this adapter appended, and their modules.

    A RE-configure must resolve from scratch: without this, step 1 finds the
    OLD checkout still importable and reports it as "installed" (measured in
    the feedback-wave #9 probe, 2026-08-18). A genuinely installed provider
    lives outside these roots and survives.
    """
    global _added
    roots = tuple(_added)
    for p in _added:
        while p in sys.path:
            sys.path.remove(p)
    _added = []
    for name in list(sys.modules):
        f = getattr(sys.modules[name], "__file__", None) or ""
        # separator-anchored: root ".../src" must not match ".../src-other"
        if any(f.startswith(r.rstrip(_os.sep) + _os.sep) for r in roots):
            del sys.modules[name]


def _add_path(cand: Path) -> None:
    """Append ``cand`` to sys.path (never insert), and track it.

    An uninstalled checkout must not shadow anything the environment already
    provides. Tracked so a re-configure can forget it.
    """
    if str(cand) not in sys.path:
        sys.path.append(str(cand))
        _added.append(str(cand))


def _declare(decl, source: str) -> bool:
    """Validate and register one declaration.

    A bad one is recorded, not raised (the adapter-capabilities amendment: degrade this provider,
    never the viewer).
    """
    try:
        _registry.add(_P.validate(decl, source=source))
        return True
    except _P.ProviderError as e:
        _errors.append(f"{source}: {e}")
        return False


def _from_entry_points() -> None:
    """Register the installed providers (root 1).

    rsviewer names nobody -- the group is the only thing it knows.
    """
    try:
        from importlib.metadata import entry_points
        eps = entry_points(group=_ENTRY_GROUP)
    except Exception as e:                          # a broken dist metadata
        _errors.append(f"entry points: {e}")
        return
    for ep in eps:
        try:
            obj = ep.load()
        except Exception as e:                      # isolated per provider
            _errors.append(f"{ep.name} (installed): {e}")
            continue
        decl = getattr(obj, _P.DECLARATION, obj)
        _declare(decl, "installed")


def _convention_file(root: Path) -> Optional[Path]:
    key = ("conv", str(root))
    if key not in _probe:
        hit = None
        for cand in (root / "src", root):
            if (cand / f"{_CONVENTION}.py").is_file():
                hit = cand / f"{_CONVENTION}.py"
                break
        _probe[key] = hit
    return _probe[key]


def _convention_module(root: Path):
    """Import ``rsviewer_provider`` out of a checkout at ``root``.

    None if the repo does not declare itself. Imported by FILE LOCATION, not
    by package name, so two providers cannot collide on the module name.
    """
    f = _convention_file(root)
    if f is not None:
        cand = f.parent
        _add_path(cand)
        spec = importlib.util.spec_from_file_location(
            f"{_CONVENTION}__{abs(hash(str(root)))}", f)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)                # may raise: caller isolates
        return mod
    return None


def _from_root(root: Path, source: str) -> bool:
    """Try one checkout; return whether it CONTAINED something to try.

    "Contained" is deliberately not "registered". A configured path holding a
    provider that is malformed or explodes on import has honoured the request
    -- the pointer was right, the provider is broken -- so it must not raise
    the "path contains no provider" error, which would name the wrong cause.
    It degrades like any other provider (the adapter-capabilities amendment) and the reason is carried
    in provider_errors(), which Settings renders as "not loaded: ...": loud in
    the UI, never fatal to a viewer that can still load bare streams.
    """
    f = _convention_file(root)
    if f is None:
        return False
    # 2026-08-24: the shim used to dedupe itself with `if _resolved is not
    # None: return`; a convention file had no such guard, so a repo that is
    # both configured and a sibling registered twice. Same repo twice is not
    # an error -- the owner's persisted pointer at a sibling checkout is
    # exactly that -- so it is silent.
    key = str(f.resolve())
    if key in _loaded_files:
        return True
    _loaded_files.add(key)
    try:
        mod = _convention_module(root)
    except Exception as e:                          # isolated per provider
        _errors.append(f"{source}: {e}")
        return True
    if mod is None or not hasattr(mod, _P.DECLARATION):
        _errors.append(f"{source}: {_CONVENTION} declares no {_P.DECLARATION}")
        return True
    _declare(getattr(mod, _P.DECLARATION), source)
    return True


def _checkout_root() -> Optional[Path]:
    """Return the root of the checkout rsviewer runs from, if any.

    Only when running from source. An installed rsviewer lives in
    site-packages, where "the folder next door" means nothing, so the
    sibling guess is only made from a source tree.
    """
    root = Path(__file__).resolve().parents[2]      # <root>/src/rsviewer/adapter.py
    return root if (root / "pyproject.toml").is_file() else None


#: Probe caches. The FILESYSTEM answers here are process-stable, and probing
#: them is not free: 34 siblings over DrvFs measured ~0.39 s per configure,
#: paid again on every create_app in the suite. Imports are NOT cached -- a
#: re-configure still forgets and re-imports (_forget_checkout_imports).
_sib_cache: Optional[list[Path]] = None
_probe: dict = {}


def _forget_sibling_listing() -> None:
    global _sib_cache
    _sib_cache = None


def _sibling_roots() -> list[Path]:
    """List the folders next door (root 3).

    A stat per sibling, no import until something declares itself -- and
    never a path derived from loaded data.
    """
    global _sib_cache
    if _sib_cache is not None:
        return list(_sib_cache)
    root = _checkout_root()
    if root is None:
        _sib_cache = []
        return []
    try:
        _sib_cache = sorted(d for d in root.parent.iterdir()
                            if d.is_dir() and d != root)
    except OSError:
        _sib_cache = []
    return list(_sib_cache)


def _resolve() -> _P.Registry:
    """Resolve once and cache. A bad CONFIGURED path raises every time."""
    global _done
    with _LOCK:
        if _done:
            return _registry
        _from_entry_points()                                    # 1
        for c in _configured:                                   # 2 -- REQUESTS
            if not _from_root(Path(c), c):
                raise ValueError(
                    f"--provider-path does not contain a provider: {c} "
                    f"(expected {Path(c) / 'src' / (_CONVENTION + '.py')} or "
                    f"{Path(c) / (_CONVENTION + '.py')})")
        for sib in _sibling_roots():                            # 3 -- GUESSES
            _from_root(sib, str(sib))
        _done = True
        return _registry


def configure(provider_paths: str | Path | Iterable[str | Path] | None = None
              ) -> None:
    """Point at providers and resolve NOW (called from the composition root).

    Resolution is eager so a bad configured path fails at startup rather than
    at the first folder load (R7): a configured path holding no provider
    raises ValueError naming it. A provider that is present but broken is
    reported through ``provider_errors()`` instead.

    Parameters
    ----------
    provider_paths : str | Path | Iterable[str | Path] | None
        The --provider-path pointers: one path or several, in precedence
        order; empty entries are skipped. None configures none.
    """
    global _configured, _done, _errors, _loaded_files, _commit_cache
    with _LOCK:
        if provider_paths is None:
            paths = []
        elif isinstance(provider_paths, (str, Path)):
            paths = [str(provider_paths)]
        else:
            paths = [str(p) for p in provider_paths if p]
        if paths != _configured:
            # a genuine RE-POINT must re-probe the filesystem (a provider the
            # owner just cloned has to be findable via Settings > Apply);
            # repeating the SAME configure -- what every create_app does --
            # keeps the caches, which is where the suite's time went.
            _probe.clear()
            _forget_sibling_listing()
        _configured = paths
        _registry.clear()
        _errors = []
        _done = False
        _loaded_files = set()
        _commit_cache = {}
        _forget_checkout_imports()
        _resolve()


def configured_paths() -> list[str]:
    """Return the live --provider-path pointers.

    The runtime PUT reads this to restore after a failed re-point -- the
    persisted file may be absent (embedded create_app without config_dir).

    Returns
    -------
    list[str]
        A copy of the configured pointers, in order.
    """
    return list(_configured)


def configured_path() -> Optional[str]:
    """Return the first --provider-path pointer.

    Kept for the single-pointer call sites.

    Returns
    -------
    str or None
        The first pointer, or None when none is configured.
    """
    return _configured[0] if _configured else None


def providers() -> tuple:
    """List the resolved providers, resolving first if needed.

    Returns
    -------
    tuple
        The providers, in resolution order.
    """
    return _resolve().all()


def provider_errors() -> tuple[str, ...]:
    """List why providers failed to load, resolving first if needed.

    Returns
    -------
    tuple[str, ...]
        One ``"<source>: <why>"`` per failure.
    """
    _resolve()
    return tuple(_errors)


def provider_for(cls: str, ext: str):
    """Find the provider serving ``ext`` in stream class ``cls`` (P4).

    Parameters
    ----------
    cls : str
        A stream class name.
    ext : str
        The extension, with its dot.

    Returns
    -------
    Provider or None
        The first provider in resolution order that claims it, or None.
    """
    return _resolve().for_extension(cls, ext)


def extensions_for(cls: str) -> tuple[str, ...]:
    """List every extension any provider claims for a stream class.

    This is how the loader recognizes a continuous file in a folder rather
    than guessing (P4).

    Parameters
    ----------
    cls : str
        A stream class name.

    Returns
    -------
    tuple[str, ...]
        The claimed extensions, lowercase.
    """
    return _resolve().claiming(cls)


# --- capabilities (public; unchanged surface) --------------------------------

def load_events(path: str | Path, **kw: Any):
    """Decode ONE per-frame event file (frame-per-file class).

    Routed by extension through whichever provider claims it (P4).

    Parameters
    ----------
    path : str | Path
        The event file.
    **kw : Any
        Passed through to the provider's ``decode``.

    Returns
    -------
    object
        The provider's batch: ``.x .y .p`` and ``.width .height``.

    Raises
    ------
    DiscoveryUnavailable
        If no provider claims the file's extension for the frame-per-file
        class.
    """
    _resolve()
    p = provider_for(_P.FRAME_PER_FILE, Path(path).suffix)
    fn = p.call(_P.FRAME_PER_FILE) if p else None
    if fn is None:
        raise DiscoveryUnavailable(
            "event decoding is unavailable (no provider claims "
            f"{Path(path).suffix or 'this file'}); point at one with: "
            "rsview --provider-path <path to the provider's checkout>")
    return fn(path, **kw)


def discovery_available() -> bool:
    """Tell whether ANY resolved provider supplies the discovery capability.

    Returns
    -------
    bool
        True if one does.
    """
    return _resolve().capability("discovery") is not None


def discovery_source() -> Optional[str]:
    """Return where the provider that answers discovery came from.

    First declarer wins, which is resolution order.

    Returns
    -------
    str or None
        "installed" or a checkout path; None when no provider supplies
        discovery.
    """
    hit = _resolve().capability("discovery")
    return hit[0].source if hit else None


def _commit(source: str) -> Optional[str]:
    """Read the short commit of a provider resolved from a PATH, best effort.

    Never raises and never a hard git dependency; None whenever it cannot be
    read. Cached per source: a subprocess per provider per /api/config would
    be paid on every settings open.
    """
    import subprocess
    if not source or source == "installed":
        return None
    if source in _commit_cache:
        return _commit_cache[source]
    sha = None
    try:
        r = subprocess.run(["git", "-C", source, "rev-parse", "--short",
                            "HEAD"], capture_output=True, text=True,
                           timeout=3)
        if r.returncode == 0 and r.stdout.strip():
            sha = r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    _commit_cache[source] = sha
    return sha          # not a re-read: configure() may rebind the cache


def resolved_info() -> dict:
    """Describe what was resolved, for the UI (X5, wave 2).

    Per provider, its source and -- for one resolved from a checkout -- its
    version and short commit. The owner's `.evt2` failure was an un-synced
    server checkout, invisible because nothing reported WHICH code answered;
    a stale checkout looked exactly like a broken viewer. Every path-resolved
    provider reports its commit now, not just the one the viewer used to
    name.

    Returns
    -------
    dict
        ``available`` and ``source`` (discovery's), ``configured`` (the
        pointers), ``providers`` (name, source, classes, capabilities,
        version, commit for each) and ``errors``.
    """
    _resolve()
    return {"available": discovery_available(),
            "source": discovery_source(),
            "configured": list(_configured),
            "providers": [{"name": p.name, "source": p.source,
                           "classes": sorted(p.classes),
                           "capabilities": sorted(p.capabilities),
                           "version": p.version,
                           "commit": _commit(p.source)}
                          for p in _registry.all()],
            "errors": list(_errors)}


def _group(e, provider) -> dict:
    """Normalize one discovery result.

    Strict about `path` because everything downstream keys on it; forgiving
    about the rest, since a provider should not have to restate defaults.
    """
    if not isinstance(e, dict) or not e.get("path"):
        raise ValueError(f"{provider.name}: discovery entry needs a 'path'")
    streams = e.get("streams")
    if streams is not None:
        streams = [s if isinstance(s, dict) else {"path": str(s)}
                   for s in streams]
        for s in streams:
            if not s.get("path"):
                raise ValueError(
                    f"{provider.name}: a stream entry needs a 'path'")
            if s.get("stems"):
                # fail at DECLARATION, naming the provider — a bad rule
                # discovered at hydration is an empty stream with no cause
                from .core.streams import stem_keyer
                try:
                    stem_keyer(s["stems"])
                except ValueError as err:
                    raise ValueError(f"{provider.name}: {err}") from None
    return {"path": str(e["path"]),
            "label": e.get("label") or Path(str(e["path"])).name,
            "kind": e.get("kind"), "note": e.get("note"),
            "streams": streams, "source": provider.name}


def discover(path: str | Path,
             progress: Optional[Callable[[int, int], None]] = None
             ) -> list[dict]:
    """Ask every provider what lives at ``path``.

    the providers amendment, extended 2026-08-21.

    ASKS ALL of them, not just the first: two producers can know different
    things about the same folder — a capture's own sensors and a second
    tool's derived streams — and "first match wins" would hide one of them.
    A provider that recognizes nothing returns []; one that raises degrades
    ITSELF and is reported, exactly as an absent capability does. So is a
    malformed group, which is dropped.

    Parameters
    ----------
    path : str | Path
        The folder the user opened.
    progress : Optional[Callable[[int, int], None]]
        Passed to each provider's discovery: (scanned, found).

    Returns
    -------
    list[dict]
        The groups of every provider, in resolution order, each normalized
        to ``path``, ``label``, ``kind``, ``note``, ``streams`` (None, or
        dicts that each have a ``path``) and ``source`` (the provider's name).
    """
    _resolve()
    out: list[dict] = []
    for p in _registry.all():
        fn = p.capabilities.get("discovery")
        if fn is None:
            continue
        try:
            found = fn(path, progress=progress) or []
        except Exception as e:                  # isolated per provider
            _errors.append(f"{p.name}: discovery failed on {path}: {e}")
            continue
        for entry in found:
            try:
                out.append(_group(entry, p))
            except ValueError as e:
                _errors.append(str(e))
    return out


__all__ = ["discover", "discovery_available", "discovery_source", "configure",
           "configured_path", "configured_paths", "DiscoveryUnavailable",
           "load_events", "resolved_info", "providers", "provider_errors",
           "provider_for", "extensions_for"]
