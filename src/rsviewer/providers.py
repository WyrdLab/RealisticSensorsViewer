"""The provider interface — what a repo declares to join rsviewer.

Design of record: the 2026-08-20 grill (plan
kept in the archive; the contract is ``docs/contracts/provider-declaration.md``), revising
the adapter-capabilities amendment from "the adapter is the one point of contact WITH RSFORGE" to
"...WITH PROVIDERS" (the providers amendment).

**rsviewer names no provider** (P2). A repo joins by declaring one
module-level dict::

    RSVIEWER_PROVIDER = {
        "name": "dvs-nav",
        "version": "0.2.0",   # optional; shown in Settings beside the
                              # checkout's commit
        "classes": {
            "continuous": {"extensions": [".raw"], "open": open_events},
        },
    }

``adapter.py`` finds such a module through exactly three roots (P3) and
hands the dict here to be validated. Nothing in this module imports
anything outside the stdlib: it is the *contract*, not the resolution.

**Two stream classes, forever** (P4) -- the generalization that keeps
provider #3 from needing viewer code:

``frame_per_file``
    Today's shape: many numbered files, one frame each. The viewer indexes
    the folder; the provider optionally decodes ONE file.
    ``decode(path) -> batch`` with ``.x .y .p`` and ``.width .height``.

``continuous``
    One file spans time (a real DVS recording is the native case; per-frame
    event files are the unusual one). The viewer does the window math and
    owns the timeline; the provider owns format and seek, because only the
    code that wrote a delta-encoded stream can resume inside it (P1).
    ``open(path, cache_dir, progress=None, should_abort=None) -> Source``
    where ``Source`` carries ``width height t_start t_end count``, an
    OPTIONAL ``recording_start_ns`` (the field that unlocks a shared
    timeline with other sensors; absent means we anchor at the first event
    and stay relative), and ``slice(t0, t1) -> batch``.

    A provider that cannot seek YET declares ``load_all(path) -> batch``
    instead: the viewer materializes the whole file ONCE into its sources
    share and slices with a binary search. That path is capped and refuses
    large files with a reason (P12) -- an undecodable-in-memory file is a
    named limit, never a silent rebuild-per-frame. Declaring ``open`` later
    supersedes it with no viewer change.

    ``open`` may take 30 s on a multi-GB file: it reports ``progress`` and
    honours ``should_abort``, and the viewer drives both from the staged-row
    UI built in wave 3. Whatever index it builds is the provider's own and
    the viewer never sees it -- but it may be written ONLY into the
    ``cache_dir`` the viewer passes (P10), which is how "never write into a
    capture" becomes a property of the interface instead of a request.

**Capabilities** are the non-class half of a declaration. One is defined:

``discovery`` -- ``discover(path, progress=None) -> [group]``. Given a path
the user opened, return the groups of streams you know about there, or ``[]``
if you recognize nothing. A **group** is a dict::

    {"path":   str,          # the group's identity, shown and used as its id
     "label":  str,          # human name; defaults to the path's last part
     "kind":   str | None,   # profile hint, same meaning as a class's "kind"
     "note":   str | None,   # shown when the group has nothing viewable
     "streams": [            # OPTIONAL. Absent/None = scan path's subdirs,
        {"path":  str,       # which is what rsforge captures have always done.
         "role":  str,       # the profile stream name ("raw", "rgb", ...)
         "label": str,       # optional display name
         "order": int,       # optional sort key, lowest first
         "stems": str},      # optional filename rule -- see below
     ]}

``stems`` says how a filename carries its frame number, and the distinction
is not cosmetic -- it is what the NAME MEANS:

``"numeric"`` (default)
    the stem IS the number (``000123.png``). Gaps are real gaps and two
    streams align by number. The capture contract's rule.
``"trailing"``
    the number is at the END (``frame_000123.png``). Same meaning, friendlier
    names.
``"ordinal"``
    the name carries no number: sort, then count from zero. This frees a
    producer entirely -- ISO timestamps, hashes, anything -- at the cost that
    keys are POSITIONS. A file added later shifts every key after it, and
    alignment with another stream is by timestamp or not at all.

Anything else is a **template** over the whole filename with ``{n}`` marking
the number: ``"frame_{n}_of_1200.png"``. That covers the residue where a
trailing rule would pick the wrong digits -- and note it WOULD:
``2026-07-30T22-21-18.png`` under ``"trailing"`` keys on ``18``, which is why
``"ordinal"`` exists. No regex ever enters the declaration.

A bad rule fails at DECLARATION, naming the provider. Discovered at hydration
it would be an empty stream with no visible cause.

**A stream path may be anywhere on disk.** It does not have to sit under the
group's path, and that is the point: a producer whose derived streams live in
a parallel tree can say "you opened this capture, and its eleven streams live
over there" without writing anything into the capture. A stream path may name
a DIRECTORY (a frame-per-file stream) or a FILE (a continuous source, if some
provider claims its extension).

Returned paths are DATA. The viewer indexes them; it never imports from them,
so this does not widen the code-loading boundary in ``adapter.py`` at all.

There is deliberately NO capability flag for "I am already random access"
(grill Q9): a range-seeking container and a memory-mapped array are just
fast implementations of ``slice``. The viewer notices speed; it is never
told about internals it would then have to model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

FRAME_PER_FILE = "frame_per_file"
CONTINUOUS = "continuous"

#: class name -> the callable keys it may declare. A class needs AT LEAST ONE.
#: ``continuous`` accepts two because a provider does not arrive seek-capable:
#: ``load_all`` is what a decoder already has on day one, ``open`` is the
#: seeking upgrade, and the viewer bridges the gap (capped, P12) so a provider
#: is useful before it is fast.
_CLASS_CALLS = {FRAME_PER_FILE: ("decode",),
                CONTINUOUS: ("open", "load_all")}

#: the attribute a provider module declares
DECLARATION = "RSVIEWER_PROVIDER"


class ProviderError(ValueError):
    """A declaration that cannot be honoured.

    Never raised at the viewer: a malformed provider degrades ITSELF and is
    reported, exactly as an absent capability does (the adapter-capabilities amendment, per provider
    now).
    """


@dataclass(frozen=True)
class Provider:
    """One validated provider declaration.

    Attributes
    ----------
    name : str
        The provider's unique name.
    source : str
        Where it was resolved from: "installed" or a checkout path.
    classes : dict[str, dict]
        Stream class name to its spec: ``extensions`` (lowercase), the
        declared callables, and an optional ``kind`` hint.
    capabilities : dict[str, Any]
        Capability name to its value (``discovery`` is the one defined).
    version : Optional[str]
        What the repo calls its version, or None.
    """

    name: str
    source: str                              # "installed" | <path>
    classes: dict[str, dict] = field(default_factory=dict)
    capabilities: dict[str, Any] = field(default_factory=dict)
    version: Optional[str] = None            # what the repo calls itself

    def extensions(self, cls: str) -> tuple[str, ...]:
        """List the extensions this provider claims for a stream class.

        Parameters
        ----------
        cls : str
            A stream class name.

        Returns
        -------
        tuple[str, ...]
            The lowercase extensions; empty when it does not serve ``cls``.
        """
        return tuple(self.classes.get(cls, {}).get("extensions", ()))

    def call(self, cls: str, which: Optional[str] = None) -> Optional[Callable]:
        """Return a stream class's declared callable.

        Without ``which``, the FIRST one declared in preference order --
        ``open`` before ``load_all``, so a provider that grows seek support
        starts being used for it with no viewer change.

        Parameters
        ----------
        cls : str
            A stream class name.
        which : Optional[str]
            A callable key ("decode", "open", "load_all"); None takes the
            class's first declared one in preference order.

        Returns
        -------
        Callable or None
            The callable, or None when it is not declared.
        """
        spec = self.classes.get(cls, {})
        for name in ((which,) if which else _CLASS_CALLS.get(cls, ())):
            fn = spec.get(name)
            if fn is not None:
                return fn
        return None


def _norm_ext(e) -> str:
    if not isinstance(e, str) or not e.startswith("."):
        raise ProviderError(f"extension must look like '.raw', got {e!r}")
    return e.lower()


def validate(decl: Any, *, source: str) -> Provider:
    """Validate a declaration dict into a Provider.

    Strict on purpose: a provider that half-declares itself would fail later
    at a frame request, which is the worst possible moment to discover it.
    Fail here, name the provider, and let the viewer run without it.

    Parameters
    ----------
    decl : Any
        The module's ``RSVIEWER_PROVIDER`` value.
    source : str
        Where it came from: "installed" or a checkout path.

    Returns
    -------
    Provider
        The validated provider, its name stripped and its extensions
        lowercased and de-duplicated.

    Raises
    ------
    ProviderError
        Naming the problem: the declaration, its classes, a class spec or
        its capabilities is not a dict; no name; an unknown stream class; a
        class with no callable, a non-callable one, or no extension; an
        extension without a leading dot; or a non-string kind or version.
    """
    if not isinstance(decl, dict):
        raise ProviderError(f"{DECLARATION} must be a dict, got "
                            f"{type(decl).__name__}")
    name = decl.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ProviderError(f"{DECLARATION} needs a non-empty 'name'")
    raw_classes = decl.get("classes") or {}
    if not isinstance(raw_classes, dict):
        raise ProviderError(f"{name}: 'classes' must be a dict")
    classes: dict[str, dict] = {}
    for cls, spec in raw_classes.items():
        if cls not in _CLASS_CALLS:
            raise ProviderError(
                f"{name}: unknown stream class {cls!r} "
                f"(known: {', '.join(sorted(_CLASS_CALLS))})")
        if not isinstance(spec, dict):
            raise ProviderError(f"{name}: class {cls!r} must map to a dict")
        calls = {c: spec[c] for c in _CLASS_CALLS[cls] if spec.get(c) is not None}
        bad = [c for c, fn in calls.items() if not callable(fn)]
        if bad:
            raise ProviderError(
                f"{name}: class {cls!r} declares {bad[0]!r} but it is not "
                f"callable")
        if not calls:
            raise ProviderError(
                f"{name}: class {cls!r} needs a callable "
                f"{' or '.join(repr(c) for c in _CLASS_CALLS[cls])}")
        exts = spec.get("extensions") or ()
        if isinstance(exts, str):           # a bare ".raw" is a common slip
            exts = (exts,)
        exts = tuple(dict.fromkeys(_norm_ext(e) for e in exts))
        if not exts:
            raise ProviderError(
                f"{name}: class {cls!r} claims no extensions, so nothing "
                f"would ever route to it")
        kind = spec.get("kind")
        if kind is not None and not isinstance(kind, str):
            raise ProviderError(f"{name}: class {cls!r} 'kind' must be a string")
        classes[cls] = {"extensions": exts, **calls}
        if kind:
            # grill Q4: a hint may set the DEFAULT profile, never override —
            # `treat as` stays the user's choice, always.
            classes[cls]["kind"] = kind
    caps = decl.get("capabilities") or {}
    if not isinstance(caps, dict):
        raise ProviderError(f"{name}: 'capabilities' must be a dict")
    version = decl.get("version")
    if version is not None and not isinstance(version, str):
        raise ProviderError(f"{name}: 'version' must be a string")
    return Provider(name=name.strip(), source=source, classes=classes,
                    capabilities=dict(caps), version=version)


class Registry:
    """The resolved providers, in resolution order.

    First match wins on every lookup, and resolution order is the order the
    roots are searched (adapter.py): installed, then configured paths in the
    order given, then siblings. An explicitly configured provider therefore
    beats a sibling GUESS at the same extension -- the same precedence R7
    set for the rsforge pointer, generalized.

    NAMES ARE UNIQUE. A second repo claiming a name already registered is
    REPORTED (through ``provider_errors()`` -> Settings' "not loaded: ..."),
    never silently added beside the first. The hazard is not hypothetical:
    on 2026-08-24 rsforge shipped its own declaration while the viewer still
    carried a bundled shim declaring the same name; observed here the same
    day: discover() returned every group twice and two suite tests failed
    on doubled stream counts (4 == 2).
    """

    def __init__(self):
        self._ps: list[Provider] = []

    def add(self, p: Provider) -> None:
        """Register a provider after those already registered.

        Parameters
        ----------
        p : Provider
            The provider to add.

        Raises
        ------
        ProviderError
            If a provider of the same name is already registered.
        """
        for existing in self._ps:
            if existing.name == p.name:
                raise ProviderError(
                    f"provider {p.name!r} already registered from "
                    f"{existing.source}")
        self._ps.append(p)

    def clear(self) -> None:
        """Forget every provider."""
        self._ps = []

    def all(self) -> tuple[Provider, ...]:
        """List the providers, in resolution order.

        Returns
        -------
        tuple[Provider, ...]
            Every registered provider.
        """
        return tuple(self._ps)

    def for_extension(self, cls: str, ext: str) -> Optional[Provider]:
        """Find the first provider claiming an extension in a stream class.

        Parameters
        ----------
        cls : str
            A stream class name.
        ext : str
            The extension, with its dot; compared lowercase.

        Returns
        -------
        Provider or None
            The first match in resolution order, or None.
        """
        ext = (ext or "").lower()
        for p in self._ps:
            if ext in p.extensions(cls):
                return p
        return None

    def claiming(self, cls: str) -> tuple[str, ...]:
        """List every extension any provider serves for a stream class.

        This is what the loader uses to recognize a continuous file in a
        folder (P4).

        Parameters
        ----------
        cls : str
            A stream class name.

        Returns
        -------
        tuple[str, ...]
            The extensions, first claim first, without repeats.
        """
        out: list[str] = []
        for p in self._ps:
            out.extend(e for e in p.extensions(cls) if e not in out)
        return tuple(out)

    def capability(self, name: str):
        """Find the first provider offering a capability.

        Capabilities degrade INDEPENDENTLY and per provider (the adapter-capabilities amendment).

        Parameters
        ----------
        name : str
            The capability name.

        Returns
        -------
        tuple or None
            ``(provider, value)`` for the first provider whose value is not
            None, else None.
        """
        for p in self._ps:
            v = p.capabilities.get(name)
            if v is not None:
                return p, v
        return None
