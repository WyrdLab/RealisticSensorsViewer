"""Selection export (owner decisions 2026-08-14).

View settings are SNAPSHOTTED at Go — the job reads its frozen copy, never
live session state; one job at a time; cancel stops between frames and KEEPS
written files; MP4/GIF are converters over the exported PNGs, not a second
render path.
"""
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from rsviewer.core.streams import Stream


def safe_dirname(stream: Stream) -> str:
    """Name a stream's export subfolder.

    Parameters
    ----------
    stream : Stream
        The stream.

    Returns
    -------
    str
        Its grandparent dir, parent dir and name joined by ``__``, with
        anything outside [A-Za-z0-9._-] replaced by ``_``.
    """
    p = stream.path
    segs = [p.parent.parent.name, p.parent.name, stream.name]
    base = "__".join(s for s in segs if s)
    return re.sub(r"[^A-Za-z0-9._-]", "_", base)


@dataclass
class ExportEntry:
    """One stream of an export job, with its frozen view.

    Attributes
    ----------
    stream : object
        The viewer Stream.
    snapshot : dict
        The view frozen at Go: norm_mode, ops, cmap, global_clim, or the
        polarity controls.
    subdir : str
        The stream's subfolder under the destination.
    """

    stream: object                      # viewer Stream
    snapshot: dict                      # frozen: norm_mode/clim/cmap/global_clim
    subdir: str


@dataclass
class ExportJob:
    """One export: what to write, where, and how far it has got.

    Attributes
    ----------
    fmt : str
        "raw" (copy the files) or "png" (render the frozen view).
    dest : Path
        The destination folder.
    convert : Optional[str]
        None, "mp4" or "gif": a converter over the exported PNGs.
    fps : int
        Frames per second for a conversion.
    work : list
        ``(ExportEntry, key)`` pairs, in order.
    done : int
        How many pairs have been processed.
    outputs : list[str]
        Paths written, including conversions.
    notes : list[str]
        Non-fatal problems (no ffmpeg, a failed conversion).
    cancelled : bool
        Set to stop between frames; written files are kept.
    finished : bool
        Set when the run ends, however it ends.
    error : Optional[str]
        The exception that ended the run, if any.
    """

    fmt: str                            # "raw" | "png"
    dest: Path
    convert: Optional[str]              # None | "mp4" | "gif"
    fps: int
    work: list = field(default_factory=list)      # [(ExportEntry, key)]
    done: int = 0
    outputs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    finished: bool = False
    error: Optional[str] = None

    def status(self) -> dict:
        """Report the job's progress.

        Returns
        -------
        dict
            ``status`` ("running", "done" or "cancelled"), ``done``,
            ``total``, ``outputs`` (a count), ``dest``, ``notes`` and
            ``error``.
        """
        state = ("cancelled" if self.cancelled and self.finished else
                 "done" if self.finished else "running")
        return {"status": state, "done": self.done, "total": len(self.work),
                "outputs": len(self.outputs), "dest": str(self.dest),
                "notes": self.notes, "error": self.error}


def run_export(job: ExportJob,
               write_frame: Callable[[ExportEntry, int], Optional[Path]]) -> None:
    """Run an export job to the end: write each frame, then convert.

    The synchronous engine. The endpoint wraps it in a thread; tests call it
    directly (deterministic). An exception ends the run and is recorded in
    ``job.error``; ``job.finished`` is set however the run ends.

    Parameters
    ----------
    job : ExportJob
        The job; updated in place.
    write_frame : Callable[[ExportEntry, int], Optional[Path]]
        Writes one frame and returns the written path, or None when it
        wrote nothing.
    """
    try:
        for entry, key in job.work:
            if job.cancelled:
                break                     # keep written files (owner decision)
            out = write_frame(entry, key)
            if out is not None:
                job.outputs.append(str(out))
            job.done += 1
        if job.convert and not job.cancelled:
            _convert(job)
    except Exception as e:
        job.error = str(e)
    finally:
        job.finished = True


def _convert(job: ExportJob) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        job.notes.append(f"ffmpeg not found — frames exported, "
                         f"{job.convert} conversion skipped")
        return
    by_dir: dict[Path, list[Path]] = {}
    for out in job.outputs:
        p = Path(out)
        if p.suffix.lower() == ".png":
            by_dir.setdefault(p.parent, []).append(p)
    for d, frames in by_dir.items():
        listfile = d / "_frames.txt"
        listfile.write_text("".join(f"file '{p.name}'\nduration {1 / job.fps}\n"
                                    for p in sorted(frames)))
        target = d.parent / f"{d.name}.{job.convert}"
        cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile)]
        if job.convert == "mp4":          # even dims required by yuv420p
            cmd += ["-vf", "scale=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p"]
        r = _run(cmd + [str(target)])
        if r.returncode != 0:
            job.notes.append(f"{target.name}: ffmpeg failed "
                             f"({r.stderr.decode(errors='replace')[-200:]})")
        else:
            job.outputs.append(str(target))
        listfile.unlink(missing_ok=True)


def _run(cmd):                            # test seam
    return subprocess.run(cmd, capture_output=True)
