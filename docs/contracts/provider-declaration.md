# The rsviewer provider declaration

**Status:** active, 2026-08-21 (the providers amendment). **Audience:** anyone whose repo
produces data rsviewer should read.

rsviewer names no provider. It publishes this interface and a convention, and
a repo brings itself. Nothing here requires a change inside rsviewer — that is
the point.

**Changes** — newest first; check the copy you read against this list:

- **2026-08-24 (later)** — the bundled rsforge shim is gone: rsviewer names
  no provider anywhere. `"version"` is an optional top-level key, shown in
  Settings beside a checkout's commit. A repo reached through two roots
  registers once; a second repo claiming an already-registered name is
  reported, not doubled. On the `frame_per_file` path the viewer reads a
  batch's `x, y, p, width, height` only — `t` is not read (rsforge reply).
- **2026-08-24** — §5b names the **role vocabulary** per profile and the one
  role that expects event files rather than images; a decoder role declared on
  a folder of images now fails at the first frame naming the role and the fix;
  `ordinal` is documented as counting every regular file in its folder. From
  dvs-nav's open notes.
- **2026-08-21** — `stems`, the per-stream filename rule, added to §5b.
- **2026-08-21** — first published (the providers amendment).

---

## 1. The file

Ship **`src/rsviewer_provider.py`** in your checkout, declaring a module-level
dict called **`RSVIEWER_PROVIDER`**.

**Placement is load-bearing.** rsviewer adds the directory *containing* this
file to `sys.path`. In a `src/`-layout repo the file must sit in `src/`, beside
your package — at the repo root, `sys.path` would gain the root and `import
your_package` would then fail. rsviewer looks in `<root>/src` first, then
`<root>`, so a flat repo may put it at the root instead.

An installed package may additionally register the module under the entry-point
group **`rsviewer.providers`**; the same declaration is read either way.

## 2. Where rsviewer looks

Exactly three roots, in precedence order:

1. installed entry points in group `rsviewer.providers`;
2. every explicit `rsview --provider-path <path>` (repeatable, persisted);
3. sibling directories of the rsviewer checkout, when running from source.

A repo reached through two of these (a configured path that is also a
sibling) registers **once**. Two different repos declaring the same `name`:
the first wins and the second is reported under "not loaded" — never silently
doubled (with the shim still present, rsforge's own declaration made every
sensor appear twice, 2026-08-24).

Never anywhere derived from a data path the user opened. A folder beside a
capture is data someone handed them, and importing code found next to data is
code execution by file placement. `tests/test_architecture.py` fails if that
ever changes.

A configured path holding no provider is a **hard error** naming the path — it
is a request. A sibling holding none is silent — it is a guess. A provider that
is malformed or raises on import degrades **itself**: it is reported in
Settings under "not loaded", and the viewer runs without it.

## 3. The declaration

```python
RSVIEWER_PROVIDER = {
    "name": "your-repo",              # required, non-empty; shown in Settings
    "classes": {                      # at least one
        "<class name>": {
            "extensions": [".ext"],   # required, lowercased, claimed by you
            "<callable>": fn,         # see the class below
            "kind": "dvs",            # optional profile hint
        },
    },
    "capabilities": {...},            # optional, rarely needed
    "version": "0.2.0",               # optional; Settings shows it beside
}                                     # the checkout's git commit
```

`extensions` is how a file routes to you — recognition is by **claim**, never
by rsviewer guessing at content. `kind` sets the viewer's **default** profile;
the user's `treat as` always overrides it.

Anything malformed raises at declaration time, naming your provider, rather
than failing later at a frame request.

## 4. The two stream classes

There are two, and there will remain two. A provider says which it serves.

### `frame_per_file`

Many numbered files, one frame each. rsviewer indexes the folder; you decode
one file.

```python
decode(path) -> batch
```

On this path rsviewer reads the batch's `x, y, p, width, height` only; `t` is
**not read** (2026-08-24 — rsforge's batch carries nanoseconds and stays that
way). If that ever changes, the provider hears first.

### `continuous`

**One file that spans time** — the native shape of real event hardware.
rsviewer owns the window math and the timeline; you own format and seek,
because only the code that wrote a delta-encoded stream can resume inside it.

Declare **either or both** of:

```python
load_all(path) -> batch
    # whole-file decode. What a decoder already has on day one.

open(path, cache_dir, progress=None, should_abort=None) -> Source
    # the seeking upgrade. Supersedes load_all automatically once declared.
```

`open` may take 30 s on a multi-GB file: call `progress(count)` as you sweep
and honour `should_abort()`, and rsviewer drives both from its staged-row UI
with a working cancel. Whatever index you build is yours and rsviewer never
sees it — but write it **only** into the `cache_dir` handed to you. That is how
"never write into a capture" becomes a property of this interface rather than a
request. `cache_dir` is `None` when the viewer has no config directory; persist
nothing in that case.

## 5. `batch` and `Source`

A **batch** is any object carrying:

| attribute | meaning |
|---|---|
| `x`, `y` | pixel coordinates, array-like |
| `t` | timestamps **in seconds** |
| `p` | polarity, `0` or `1` |
| `width`, `height` | sensor geometry, ints |

A bare `(N, 4)` array is **not** a batch — geometry cannot be recovered from it,
and rsviewer will not invent a resolution. A six-line wrapper class is the
whole cost.

A **Source** carries `width`, `height`, `t_start`, `t_end`, `count`, an optional
`recording_start_ns`, and `slice(t0, t1) -> batch`.

**Seconds, always.** The window is a duration, so a unit mismatch mis-slices
every frame by six orders of magnitude. If your decoder is native in
microseconds, convert at this boundary.

**A span you cannot know cheaply**: set `sweeping = True` and let `t_end`
report how far you have got. rsviewer grows the timeline as your sweep proceeds
and marks it provisional, instead of blocking or presenting a partial span as
final. Clear `sweeping` when done. A provider that never sets it is simply
final — the common case, costing nothing.

**Time origin.** rsviewer anchors at the first event and stays relative unless
`recording_start_ns` is supplied. A camera timebase that starts at a non-zero
offset is fine and needs no rebasing on your side.

## 5b. The `discovery` capability — "what lives at this path?"

Optional, and the answer to "point at one capture and see everything about
it". Declare it under `capabilities`:

```python
RSVIEWER_PROVIDER = {
    "name": "your-repo",
    "capabilities": {"discovery": discover},
}

def discover(path, progress=None) -> list[dict]:
    ...
```

Given a path the user opened, return the groups of streams you know about
there — or `[]` if you recognize nothing. **Every** provider that declares
this is asked, not just the first, because two producers can know different
things about one folder.

```python
{"path":    str,          # the group's identity, shown and used as its id
 "label":   str,          # human name; defaults to the path's last part
 "kind":    str | None,   # profile hint, same meaning as a class's "kind"
 "note":    str | None,   # shown when the group has nothing viewable
 "streams": [             # OPTIONAL — omit and we scan path's subdirectories,
    {"path":  str,        # which is what rsforge captures have always meant
     "role":  str,        # the profile stream name: "raw", "rgb", ...
     "label": str,        # optional display name
     "order": int,        # optional sort key, lowest first
     "stems": str},       # optional filename rule — see below
 ]}
```

### `role` — a vocabulary, not a label

A role is looked up in the viewer's profile for the group's `kind`. A name the
profile does not know gets default semantics (viewable, no units, viridis) —
so a typo is not an error, it is a plain image. The names, and what each one
commits you to:

| kind | role | means |
|---|---|---|
| any | `rgb` | an image, drawn as-is |
| any | `raw_colorized` | an image, drawn as-is — the producer's own rendering of its `raw` |
| `dvs` | `raw` | **a file of events**, handed to an event decoder, never drawn directly. Pre-rendered polarity pictures are `raw_colorized`, not `raw` |
| `thermal` | `raw` | a float plane in degC |
| `depth` | `raw` | a float plane in cm |
| `flow` | `raw` | a float plane in px (the dx channel) |
| `segmentation` | `raw`, `raw_instance` | class-id and instance-id rasters — ids carried in the channels, not colours |
| `lidar` | `raw`, `raw_labeled` | not viewable in v1 |
| `imu` | `metadata` | not viewable in v1 |
| `scenecapture` | `rgb` | an image |
| `scenecapturecube` | `rgb_*` | one image per cube face |

Only one role asks for a decoder today: `dvs` / `raw`. Declared on a folder of
images it fails at the first frame, naming the role and the fix; `raw_colorized`
on the same folder just works. A provider's own claim on an extension wins over
this check — if you declare `.png` as an event format, that is what it is.

This table mirrors `src/rsviewer/profiles/`, and a test holds the two together:
a role added to a profile that this table does not name fails the suite.
(dvs-nav declared `raw` for rendered frames from the previous version of this
document, which listed no vocabulary at all — open notes, 2026-08-24.)

### `stems` — how a filename carries its frame number

Optional, defaulting to `"numeric"`. The distinction is not cosmetic; it is
what the **name means**:

| value | meaning | keys |
|---|---|---|
| `"numeric"` *(default)* | the stem **is** the number — `000123.png` | 123 |
| `"trailing"` | the number is at the end — `frame_000123.png` | 123 |
| `"ordinal"` | the name carries no number: sort, then count | 0, 1, 2 … |
| `"frame_{n}_of_1200.png"` | a **template**; `{n}` marks the number | 1, 2 … |

`numeric` and `trailing` mean the same thing — the filename states which frame
this is — so gaps are real gaps and two streams align by number.

`ordinal` frees you completely: ISO timestamps, hashes, anything. The cost is
that keys are **positions**, so a file added later shifts every key after it,
and alignment with another stream is by timestamp or not at all. It counts
**every regular file** in the folder: a `README.md` or a `result.json` beside
the frames takes a position and shifts every key after it. Keep an ordinal
folder to its frames (dvs-nav open notes, 2026-08-24).

The template exists for the residue where `trailing` would pick the wrong
digits — and it would: `2026-07-30T22-21-18.png` under `"trailing"` keys on
**18**. That is exactly why `ordinal` exists, and why guessing is not offered.

A bad rule fails at **declaration**, naming your provider. Discovered at
hydration it would be an empty stream with no visible cause.

**A stream path may be anywhere on disk.** It need not sit under the group's
path — that is the point. A producer whose derived streams live in a parallel
tree can say "you opened this capture, and its eleven streams live over there"
without writing anything into the capture. A stream path may be a directory
(frame-per-file) or a file (a continuous source, if a provider claims its
extension).

`progress(scanned, found)` is optional and drives the walking indicator.

Returned paths are **data**: the viewer indexes them and never imports from
them, so this does not widen the code-loading boundary in §2 at all.

A provider that raises here degrades itself and is reported, exactly as a
malformed declaration does.

## 6. What rsviewer will not do

- It will not import a decoder to render. You decode; rsviewer draws.
- It will not guess geometry, units, or which files are yours.
- It will not hold a multi-GB decode. The whole-file path is bounded by two
  measured limits (see `_RAW_PEAK_FACTOR` / `_RAW_ARRAY_FACTOR` in
  `server/app.py`); above them it refuses with a reason naming `open`/`slice`
  as the fix. On the default 2 GB budget that ceiling is ~73 MB of source.

## 7. A complete, working example

This is the declaration for dvs-nav's EVT3 path, verified end to end on
2026-08-21 against a real 12.3 MB Prophesee capture: 687,570 events over
40.295948 s at 1280×720, served as 1211 windowed frames.

```python
"""rsviewer provider declaration for dvs-nav."""
from __future__ import annotations

import importlib


class _Batch:
    __slots__ = ("x", "y", "t", "p", "width", "height")

    def __init__(self, arr, width, height):
        self.x, self.y = arr[:, 0], arr[:, 1]
        self.t, self.p = arr[:, 2], arr[:, 3]
        self.width, self.height = width, height


def load_all(path):
    """Whole-file decode plus geometry, in SECONDS.

    decode_file yields microseconds AND the header geometry in one pass, so
    convert here rather than calling io.load_events, which would decode the
    same bytes a second time.
    """
    evt3 = importlib.import_module("dvs_nav.io.evt3")
    rec = evt3.decode_file(path)
    ev = rec.events.astype("float64", copy=True)
    ev[:, 2] /= 1e6
    return _Batch(ev, int(rec.width), int(rec.height))


RSVIEWER_PROVIDER = {
    "name": "dvs-nav",
    "classes": {
        "continuous": {
            "extensions": [".raw"],
            "load_all": load_all,
            "kind": "dvs",
        },
    },
}
```

## 8. Checking your own

```bash
rsview --provider-path /path/to/your/checkout /path/to/a/folder
```

Settings lists every resolved provider with its source, and every one that
failed to load with the reason. `/api/config` carries the same as JSON.
