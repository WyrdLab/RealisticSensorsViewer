"""Persisted viewer UI config (D7): open-with templates survive restarts.

One JSON file under --config-dir (default ~/.config/rsviewer/).

Persistence is active ONLY when a config_dir is given. `create_app` without
one keeps the mapping in memory, so the test suite never reads or writes the
developer's real config — the CLI supplies the real default instead.
"""
import json
from pathlib import Path
from typing import Iterable


def config_path(config_dir: str | Path | None) -> Path:
    """Return the open-with config file's path.

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.

    Returns
    -------
    Path
        ``<config_dir>/open_with.json``.
    """
    base = Path(config_dir) if config_dir \
        else Path.home() / ".config" / "rsviewer"
    return base / "open_with.json"


def load_open_with(config_dir: str | Path | None) -> dict[str, str]:
    """Read the persisted open-with mapping.

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.

    Returns
    -------
    dict[str, str]
        Extension to command template; non-string entries are dropped, and
        a missing or unreadable file gives {}.
    """
    f = config_path(config_dir)
    if not f.is_file():
        return {}
    try:
        d = json.loads(f.read_text())
        return {k: v for k, v in d.items()
                if isinstance(k, str) and isinstance(v, str)}
    except (OSError, json.JSONDecodeError):
        return {}


def save_open_with(config_dir: str | Path | None,
                   mapping: dict[str, str]) -> None:
    """Write the open-with mapping, creating the config dir if needed.

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.
    mapping : dict[str, str]
        Extension to command template.
    """
    f = config_path(config_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(mapping, indent=1))


# --- discovery pointer (R6) --------------------------------------------------
# Its own file: open_with.json is an extension->command map, and a key that is
# not an extension would be read back as one. Same config_dir, same rule --
# persistence only when a config_dir is given.

def discovery_path(config_dir: str | Path | None) -> Path:
    """Return the provider-pointer file's path.

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.

    Returns
    -------
    Path
        ``<config_dir>/discovery.json``.
    """
    base = Path(config_dir) if config_dir \
        else Path.home() / ".config" / "rsviewer"
    return base / "discovery.json"


def load_provider_paths(config_dir: str | Path | None) -> list[str]:
    """Read the persisted --provider-path pointers, in order. Set once, kept.

    Reads the single ``rsforge_path`` key from before the providers amendment when the
    new one is absent: the rename carries no CLI alias (P13 -- no users but us), but a
    config file already sitting on the owner's server would otherwise stop
    resolving with no visible cause, which is the failure mode X5 exists to
    prevent.

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.

    Returns
    -------
    list[str]
        The non-empty string pointers; [] for a missing or unreadable file.
    """
    f = discovery_path(config_dir)
    if not f.is_file():
        return []
    try:
        d = json.loads(f.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    v = d.get("provider_paths")
    if isinstance(v, list):
        return [s for s in v if isinstance(s, str) and s]
    old = d.get("rsforge_path")                     # the shape before the providers amendment
    return [old] if isinstance(old, str) and old else []


def save_provider_paths(
        config_dir: str | Path | None,
        paths: str | Path | Iterable[str | Path] | None,
) -> None:
    """Persist the provider pointers, creating the config dir if needed.

    An empty list clears them (`--provider-path none`).

    Parameters
    ----------
    config_dir : str | Path | None
        The config dir; None or empty means ~/.config/rsviewer.
    paths : str | Path | Iterable[str | Path] | None
        One pointer or several; empty entries are dropped.
    """
    if isinstance(paths, (str, Path)):
        paths = [str(paths)]
    paths = [str(p) for p in (paths or []) if p]
    f = discovery_path(config_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"provider_paths": paths} if paths else {}, indent=1))
