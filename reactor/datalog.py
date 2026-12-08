"""Run logging.

Tab-delimited, one file per run named `YYMMDD_HHMMSS_<suffix>`, following the
LabVIEW logger's convention. The column layout is config, not code:
`logging.columns` maps a column heading to a snapshot key, so adding a channel to
the file is a one-line YAML edit.

The old logger wrote `Time / Pressure / QCM Mass / A / B / C / D`. There is no
QCM on this tool and A-D have not been identified, so they are not written -
emitting a column of meaningless zeros is worse than not having it.

A richer parallel CSV carries every channel plus recipe position, which is what
you actually want when diagnosing a run.

Logging starts on demand, not at launch, so idle time does not fill the disk.
"""

from __future__ import annotations

import logging
import json
import math
from functools import wraps
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import ReactorConfig
from .run_report import format_run_params
from .run_identity import META_SUFFIX, next_number
from .run_setup import SETUP_SUFFIX, make_snapshot, write_snapshot

#: column value that means "seconds since logging started"
ELAPSED_KEY = "_elapsed"

#: A run name ending in digits, e.g. "Mo-014" -> ("Mo-", "014"). The digit run is
#: what increments; its width is preserved so Mo-009 advances to Mo-010, not
#: Mo-10.
_RUN_NAME_TAIL = re.compile(r"^(.*?)(\d+)$")


def sanitize_run_name(name: str) -> str:
    """Reduce an operator-typed run name to something safe as a filename stem.

    Keeps letters, digits, dash, dot and underscore (so "Mo-014" survives
    untouched); anything else becomes an underscore. Deliberately not lowercased
    - "Mo" is an element symbol, not a style choice.
    """
    cleaned = "".join(c if (c.isalnum() or c in "-._") else "_" for c in (name or ""))
    return cleaned.strip("_. ")[:64]


def next_run_name(previous: str) -> str:
    """The name after `previous`, incrementing its trailing number.

    "Mo-014" -> "Mo-015", "Mo-009" -> "Mo-010" (width kept), "Mo-099" ->
    "Mo-100" (width grows only when it has to). A name with no trailing digits
    gets "-001" appended, and an empty/absent previous run starts at "run-001".
    """
    prev = sanitize_run_name(previous)
    if not prev:
        return "run-001"
    m = _RUN_NAME_TAIL.match(prev)
    if not m:
        return f"{prev}-001"
    head, digits = m.group(1), m.group(2)
    return f"{head}{str(int(digits) + 1).zfill(len(digits))}"


def record_errors(channel):
    """Surface lifecycle/header failures while preserving the caller's error path."""
    def decorate(fn):
        @wraps(fn)
        def wrapped(self, *args, **kwargs):
            try:
                return fn(self, *args, **kwargs)
            except Exception as exc:
                self.report_error(channel, exc)
                raise
        return wrapped
    return decorate

ERROR_KINDS = ("error", "flag")


class DataLogger:
    def __init__(self, cfg: ReactorConfig, *, on_error=None) -> None:
        self.cfg = cfg
        self.errors: dict[str, str] = {}
        self.on_error = on_error
        self.dir = Path(cfg.site.data_dir).expanduser().resolve()
        self._fh = None
        self._ext_fh = None
        self.path: Path | None = None
        self.ext_path: Path | None = None
        self.started_at: float | None = None
        self.rows = 0
        self._ext_keys: list[str] = []
        # Automatic per-run export - independent of the operator-toggled
        # logger above. Opened the moment any recipe starts (ALD, CVD, or a
        # file recipe) and closed whenever the run ends, so a run's trace
        # survives a closed browser without the operator doing anything.
        self._run_fh = None
        self.run_path: Path | None = None
        self.run_started_at: float | None = None
        self.run_rows = 0
        self._run_keys: list[str] = []
        # Plot-ready "by cycle" export, opened alongside the run export: the same
        # channels keyed by fractional cycle number instead of time, with paused
        # (reignite / operator-pause) samples left out so a property-vs-cycle
        # plot is clean. See RecipeRunner.cycle_fraction.
        self._bycycle_fh = None
        self.bycycle_path: Path | None = None
        self.bycycle_rows = 0
        self._bycycle_keys: list[str] = []
        # The run's own event log and error log, opened alongside the trace and
        # written as things happen (Zach, 2026-09-09: he needs the errors
        # separately, and both saved with the run rather than only in the
        # in-memory buffer and server.log). Unbounded: a text line per event is
        # nothing next to the CSV beside it.
        self._events_fh = None
        self._errors_fh = None
        self.events_path: Path | None = None
        self.errors_path: Path | None = None
        self.event_rows = 0
        self.error_rows = 0
        # Per-acquisition ellipsometer sidecar - the (fs_time -> reactor_clock)
        # record captured live from the FS-1 stream, so a refit file can later
        # be put back onto the reactor clock. One file per acquisition; opened
        # by the supervisor on the first streamed point of a run (see
        # start_ellipsometer_capture) and independent of everything above.
        self._ell_fh = None
        self.ell_path: Path | None = None
        self.ell_started_at: float | None = None
        self.ell_rows = 0
        #: Which run the open acquisition already belongs to, so a second run
        #: cannot adopt the first one's file (see _adopt_open_sidecar).
        self._ell_adopted_run = None
        # MFC id -> the gas that MFC is actually flowing ("mfc1" -> "NH3"), kept
        # current by the supervisor (see set_gas_names). Column HEADINGS are
        # written through it; the snapshot keys underneath are untouched.
        self._gas_names: dict[str, str] = {}
        # Operator's name for the current run (e.g. "Mo-014"); prefixes every
        # file the run writes. Empty = historical timestamp-first naming.
        self.run_name: str = ""
        # One folder per run (data/Mo-015/), holding every file that run writes:
        # trace, by-cycle, parameters, ellipsometer sidecar, and later the
        # merged file. Requested 2026-08-21 - a flat data/ with five files per
        # run became unusable. Set by start_run_export, cleared when it stops;
        # None means "no run in progress", and files fall back to data/.
        self.run_dir: Path | None = None
        self.run_stem: str = ""
        self._run_prestart_recipe: dict | None = None
        # One ordered event + measurement record from pre-start initiation to
        # run handoff (or abort). This is separate from the run-only CSV.
        self._prestart_fh = None
        self.prestart_path: Path | None = None
        self.prestart_started_at: float | None = None
        self.prestart_rows = 0

    def report_error(self, channel: str, exc: Exception) -> None:
        """Latch failures: a later successful row cannot repair missing data."""
        detail = f"{type(exc).__name__}: {exc}"
        if self.errors.get(channel) == detail:
            return
        self.errors[channel] = detail
        message = f"Recording failure ({channel}): {detail}"
        logging.getLogger("reactor.recording").error(message)
        if self.on_error is not None:
            self.on_error(message)

    def _close_files(self, channel: str, *handles) -> None:
        for fh in handles:
            if fh is None:
                continue
            # A failed flush must not prevent close, or later handles closing.
            for action in (fh.flush, fh.close):
                try:
                    action()
                except Exception as exc:
                    self.report_error(channel, exc)

    @staticmethod
    def _collision_stem(directory: Path, base: str,
                        companions: tuple[str, ...]) -> str:
        """Choose one stem that is unused by every file in a bundle."""
        number = 1
        while True:
            stem = base if number == 1 else f"{base}_{number:02d}"
            if not any((directory / f"{stem}{suffix}").exists()
                       for suffix in companions):
                return stem
            number += 1

    @staticmethod
    def _open_exclusive_bundle(directory: Path, stem: str,
                               suffixes: tuple[str, ...]):
        """Create a bundle without truncation; remove only files made here."""
        handles, paths = [], []
        try:
            for suffix in suffixes:
                path = directory / f"{stem}{suffix}"
                handles.append(path.open("x", encoding="utf-8", newline=""))
                paths.append(path)
            return handles, paths
        except Exception:
            for handle in handles:
                handle.close()
            for path in paths:
                try:
                    if path.exists() and path.stat().st_size == 0:
                        path.unlink()
                except OSError:
                    pass
            raise
    def set_gas_names(self, names: dict[str, str]) -> None:
        """Tell the logger what gas each MFC is actually flowing.

        The gas is selected on the MFC itself, and it moves: the `h2` line ran
        H2 and now runs NH3. Zach's rule (2026-09-09) is that the gas ACTUALLY
        in use is what gets tracked and labelled, everywhere - and that nothing
        static may name a gas, so the channel is `mfc1` and only the heading
        moves with the gas.
        """
        # Whitespace or a comma in a heading would split or scruff up a
        # column. The G50's gas table has neither, but a data file is not the
        # place to find out.
        clean = {k: "".join(v.split()).replace(",", "") for k, v in names.items()}
        self._gas_names = {k: v for k, v in clean.items() if v}

    def _heading(self, key: str) -> str:
        """Column heading for one channel key, with the MFC segment replaced by
        the gas that line is really flowing:

            mfc_mfc1        -> mfc_NH3        (run + by-cycle export columns)
            mfc.mfc1.flow   -> mfc.NH3.flow   (extended log, raw snapshot keys)

        Only that one segment moves, so a heading still reads and sorts like the
        rest of the file, and every other channel is returned untouched. An MFC
        that has not reported a gas yet keeps its id.
        """
        for sep in (".", "_"):
            parts = key.split(sep)
            if (len(parts) >= 2 and parts[0] == "mfc"
                    and parts[1] in self._gas_names):
                parts[1] = self._gas_names[parts[1]]
                return sep.join(parts)
        return key

    def _manual_heading(self, heading: str, key: str) -> str:
        """Heading for one configured manual-log column: "MFC 1 sccm" ->
        "NH3 sccm".

        These are written by hand in reactor.yaml as "<name> <unit>". The UNIT
        is the last word and stays; everything before it is the name and is
        replaced by the gas. Splitting on the FIRST space instead - which is
        what this did until the channels were renamed - turned "MFC 1 sccm"
        into "NH3 1 sccm".
        """
        parts = key.split(".")
        if len(parts) >= 2 and parts[0] == "mfc" and parts[1] in self._gas_names:
            gas = self._gas_names[parts[1]]
            head, sep, unit = heading.rpartition(" ")
            return f"{gas} {unit}" if sep else gas
        return heading

    @property
    def active(self) -> bool:
        return self._fh is not None

    @property
    def run_export_active(self) -> bool:
        return self._run_fh is not None

    # -- lifecycle ---------------------------------------------------------- #

    @record_errors("manual")
    def start(self, label: str | None = None) -> Path:
        if self.active:
            return self.path            # type: ignore[return-value]
        self.dir.mkdir(parents=True, exist_ok=True)
        suffix = label or self.cfg.logging.filename_suffix
        stamp = datetime.now().strftime("%y%m%d_%H%M%S")
        companions = (f"_{suffix}", f"_{suffix}_extended.csv")
        base = self._collision_stem(self.dir, stamp, companions)
        handles, paths = self._open_exclusive_bundle(
            self.dir, base, companions if self.cfg.logging.extended_log else companions[:1])
        self._fh, self.path = handles[0], paths[0]
        self._fh.write("\t".join(
            self._manual_heading(h, k)
            for h, k in self.cfg.logging.columns.items()) + "\n")
        self._fh.flush()

        if self.cfg.logging.extended_log:
            self._ext_fh, self.ext_path = handles[1], paths[1]
            self._ext_keys = []          # header written with the first sample

        self.started_at = time.time()
        self.rows = 0
        return self.path

    @record_errors("parameters")
    def write_run_params(self, params: dict, recipe,
                         changes: list[dict] | None = None,
                         gas_identities: dict[str, str] | None = None,
                         prestart_recipe: dict | None = None) -> Path:
        """Write a one-time readable report of a UI-built run's settings at
        start: flow rates, phase timings, cycle count, gas schedule, every step.
        Covers both EE-ALD and EE-CVD.

        The human-readable report is plain text, and a separate versioned JSON
        setup beside it lets a future run reuse the editable values. The report
        is named `<run>_<stamp>_run_params.txt` in the run's own folder. It previously
        wrote JSON under a stem of its own (`..._ald_run_params.json`) with a
        timestamp taken at the moment it ran, so it could land a second off the
        rest of the set and sorted apart from it.

        Independent of whether tab-delimited logging (Start/Stop) is active - a
        run's parameters are recorded even if the operator never clicked Start
        on the Data Logging card.
        """
        # Falls back to data/ and its own stamp only if called outside a run,
        # which the supervisor never does (start_run_export runs first).
        target_dir = self.run_dir or self.dir
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = self.run_stem or self._stem(
            datetime.now().strftime("%y%m%d_%H%M%S"))
        path = target_dir / f"{stem}_run_params.txt"
        # utf-8-sig: the report contains an em-dash (from the recipe summary),
        # and the BOM is what makes Notepad and Excel render it rather than
        # guessing the codepage. Harmless everywhere else.
        path.write_text(
            format_run_params(params, recipe, self.run_name, changes=changes,
                              gas_names=self._gas_names),
            encoding="utf-8-sig")
        if prestart_recipe is not None:
            self._run_prestart_recipe = prestart_recipe
        write_snapshot(target_dir / f"{stem}{SETUP_SUFFIX}", make_snapshot(
            params, recipe.mode, gas_identities or {},
            prestart_recipe=self._run_prestart_recipe))
        return path

    def set_run_name(self, run_name: str) -> str:
        """Set the operator's name for the run now starting (e.g. "Mo-014").

        Every file this run produces is prefixed with it, so a run's trace,
        by-cycle, params and ellipsometer sidecar are all identifiable at a
        glance in the data folder instead of only by timestamp. Empty restores
        the historical timestamp-first naming.
        """
        self.run_name = sanitize_run_name(run_name)
        return self.run_name

    def _adopt_open_sidecar(self) -> None:
        """Pull an already-open ellipsometer sidecar into the run now starting:
        rename it with the run's name and move it into the run's folder.

        The FS-1 streams continuously, so its capture almost always starts
        BEFORE Start run - the operator watches the live fit settle first. Its
        name and location were therefore fixed on disk minutes before the run
        existed, which is why the run named "Mo-015" produced a bare
        `260821_131256_ellipsometer.csv` sitting loose in data/ while every
        other file that run wrote carried the name.

        Windows will not rename a file that has an open handle, so this closes,
        moves, and reopens in append mode. The acquisition continues into the
        same file at its new path and nothing already written is lost.
        Best-effort throughout: a failed move leaves the capture running where
        it is rather than costing the operator the acquisition.

        A sidecar is adopted ONCE (2026-09-01). The FS-1 broadcasts whether or
        not its own acquisition is running, so stopping a run and starting
        another usually produces no gap in the stream at all - and this used to
        hand the second run the first run's still-open file: same path, same
        rows, in the FIRST run's folder, because the rename below no longer
        matches a name that already carries a run prefix. Run Mo-017 was
        therefore logging into Mo-016's ellipsometer file with Mo-016's points
        in it. If the open capture has already been adopted by an earlier run,
        it is left closed where it belongs and a fresh one is opened for this
        run instead.
        """
        if self._ell_fh is None or self.ell_path is None:
            return
        if self._ell_adopted_run is not None:
            # Already belongs to a previous run - do not drag it into this one.
            self.stop_ellipsometer_capture()
            self.start_ellipsometer_capture(time.time())
            self._ell_adopted_run = self.run_name or self.run_dir
            return
        # The timestamp is the run-name-independent part of the name; matching
        # it explicitly means adopting twice replaces the prefix instead of
        # stacking, whatever the run is called (including an all-digit name).
        m = re.search(r"(\d{6}_\d{6}(?:_\d{2})?)_ellipsometer\.csv$", self.ell_path.name)
        if not m:
            return
        stamp = m.group(1)
        name = f"{self.run_name}_{stamp}" if self.run_name else stamp
        target_dir = self.run_dir or self.dir
        target_stem = self._collision_stem(target_dir, name, ("_ellipsometer.csv",))
        target = target_dir / f"{target_stem}_ellipsometer.csv"
        if target == self.ell_path:
            return

        self._close_files("ellipsometer", self._ell_fh)
        self._ell_fh = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self.ell_path.rename(target)
            self.ell_path = target
        except OSError as exc:
            self.report_error("ellipsometer move", exc)
        try:
            self._ell_fh = self.ell_path.open("a", encoding="utf-8", newline="")
        except OSError as exc:
            self.report_error("ellipsometer", exc)
            self._ell_fh = None         # capture stops rather than raising mid-run
        self._ell_adopted_run = self.run_name or self.run_dir

    def _run_folder(self, stamp: str) -> Path:
        """The directory one run's files live in.

        Named for the RUN, not for the run's filename stem: every attempt at
        Mo-015 lands in `data/Mo-015/` and the attempts are told apart by the
        timestamp already in each filename, which is what the operator asked
        for ("a new folder with the run name, i.e. Mo-xxx").

        An unnamed run falls back to the bare timestamp (`data/260821_131320/`)
        rather than the full stem, which would drag the recipe slug into the
        folder name and give you `data/260821_131320_ALD___e_beam__precursor_1/`.
        """
        return self.dir / (self.run_name or stamp)

    def _stem(self, stamp: str, slug: str = "") -> str:
        """Filename stem: `<run name>_<stamp>` when named, else the historical
        `<stamp>_<recipe slug>`. Run name leads so one experiment's files sort
        together; the stamp still disambiguates repeats of the same name."""
        if self.run_name:
            return f"{self.run_name}_{stamp}"
        return f"{stamp}_{slug}" if slug else stamp

    @staticmethod
    def _json_safe(value: Any) -> Any:
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if isinstance(value, dict):
            return {key: DataLogger._json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [DataLogger._json_safe(item) for item in value]
        return value

    def _write_prestart(self, kind: str, timestamp: float, **details: Any) -> None:
        if self._prestart_fh is None:
            return
        entry = {
            "t": timestamp,
            "iso_time": datetime.fromtimestamp(timestamp).isoformat(timespec="milliseconds"),
            "elapsed_s": round(timestamp - (self.prestart_started_at if self.prestart_started_at is not None else timestamp), 3),
            "type": kind,
            **details,
        }
        try:
            self._prestart_fh.write(json.dumps(self._json_safe(entry),
                                               ensure_ascii=False, allow_nan=False) + "\n")
            self._prestart_fh.flush()
            self.prestart_rows += 1
        except Exception as exc:
            self.report_error("prestart", exc)

    @record_errors("prestart")
    def start_prestart_capture(self, run_name: str, recipe_name: str,
                               started_at: float) -> Path:
        """Open before the first pre-start action, in the intended run folder."""
        if self._prestart_fh is not None:
            self.finish_prestart_capture("superseded", started_at)
        name = sanitize_run_name(run_name) or "unnamed-prestart"
        directory = self.dir / name
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(started_at).strftime("%y%m%d_%H%M%S")
        stem = self._collision_stem(directory, f"{name}_{stamp}",
                                    ("_prestart.jsonl",))
        handles, paths = self._open_exclusive_bundle(
            directory, stem, ("_prestart.jsonl",))
        self._prestart_fh, self.prestart_path = handles[0], paths[0]
        self.prestart_started_at = started_at
        self.prestart_rows = 0
        self._write_prestart("start", started_at, run_name=run_name,
                             recipe_name=recipe_name)
        return self.prestart_path

    def write_prestart_sample(self, sample: dict[str, Any],
                              valves: dict[str, bool], state: dict[str, Any],
                              stale: set[str] | None = None) -> None:
        if self._prestart_fh is not None:
            self._write_prestart("sample", float(sample["t"]),
                                 channels={k: v for k, v in sample.items() if k != "t"},
                                 stale_channels=sorted(stale or ()),
                                 commanded_valves=valves, prestart=state)

    def write_prestart_ellipsometer_point(self, point: Any) -> None:
        if self._prestart_fh is not None:
            self._write_prestart("ellipsometer", point.t_recv,
                                 index=point.index, fs_time_s=point.time_s,
                                 thickness_live=point.thickness,
                                 thickness_unit=point.thickness_unit,
                                 fit_diff=point.fit_diff,
                                 intensity=point.intensity, temp=point.temp,
                                 align_x=point.align_x, align_y=point.align_y,
                                 raw=point.raw)

    def finish_prestart_capture(self, reason: str, finished_at: float,
                                 run_name: str = "") -> Path | None:
        """Close after preceding worker writes; move to the actual run if renamed."""
        if self._prestart_fh is None:
            return self.prestart_path
        self._write_prestart(reason, finished_at, run_name=run_name,
                             run_file=self.run_path.name if reason == "run_start"
                             and self.run_path else None)
        self._close_files("prestart", self._prestart_fh)
        self._prestart_fh = None
        path = self.prestart_path
        if reason == "run_start" and self.run_dir is not None and path is not None:
            name = sanitize_run_name(run_name) or "unnamed-prestart"
            if path.parent != self.run_dir or not path.name.startswith(name + "_"):
                stamp = datetime.fromtimestamp(self.prestart_started_at or finished_at).strftime(
                    "%y%m%d_%H%M%S")
                stem = self._collision_stem(self.run_dir, f"{name}_{stamp}",
                                            ("_prestart.jsonl",))
                destination = self.run_dir / f"{stem}_prestart.jsonl"
                try:
                    path.rename(destination)
                    self.prestart_path = destination
                except OSError as exc:
                    self.report_error("prestart move", exc)
        self.prestart_started_at = None
        return self.prestart_path

    @record_errors("run")
    def start_run_export(self, recipe_name: str, started_at: float) -> Path:
        """Open a per-run CSV, named on the run's own start time and saved
        independently of the browser session.

        Independent of the operator-toggled logger above and of
        write_run_params' one-time settings report - this is the actual
        time-series trace, at whatever rate _current_cycle samples (5 Hz
        default), covering every recipe (ALD, CVD, and file recipes alike),
        not just ALD/CVD.

        This is also where the run's FOLDER is established, because it is the
        first moment both halves of the name are known: the run name (set just
        before, by the supervisor) and the run's start timestamp. Everything
        else the run writes is placed relative to `self.run_dir`.
        """
        self.stop_run_export()          # a stale handle must never linger
        stamp = datetime.fromtimestamp(started_at).strftime("%y%m%d_%H%M%S")
        slug = "".join(c if c.isalnum() else "_" for c in recipe_name).strip("_") or "run"
        base_stem = self._stem(stamp, slug)
        self.run_dir = self._run_folder(stamp)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        suffixes = ("_run.csv", "_bycycle.csv", "_events.log", "_errors.log")
        all_companions = (*suffixes, "_run_params.txt", SETUP_SUFFIX,
                          "_ellipsometer.csv", META_SUFFIX)
        while True:
            stem = self._collision_stem(self.run_dir, base_stem, all_companions)
            try:
                handles, paths = self._open_exclusive_bundle(self.run_dir, stem, suffixes)
                break
            except FileExistsError:
                continue
        self.run_stem = stem
        self._run_prestart_recipe = None
        self._run_fh, self._bycycle_fh, self._events_fh, self._errors_fh = handles
        self.run_path, self.bycycle_path, self.events_path, self.errors_path = paths
        run_date = datetime.fromtimestamp(started_at).date().isoformat()
        display_base = self.run_name or recipe_name or "Run"
        identity = {
            "schema_version": 1,
            "name": display_base,
            "date": run_date,
            "number": next_number(self.dir, display_base, run_date),
        }
        with (self.run_dir / f"{stem}{META_SUFFIX}").open("x", encoding="utf-8") as handle:
            json.dump(identity, handle, indent=2)
        self.event_rows = 0
        self.error_rows = 0
        self.run_started_at = started_at
        self.run_rows = 0
        self.bycycle_rows = 0
        self._run_keys = []             # headers written with the first sample
        self._bycycle_keys = []
        # An FS-1 acquisition almost always opened before this run did; pull it
        # in so the whole set lives together under the run's name.
        self._adopt_open_sidecar()
        return self.run_path

    def write_event(self, entry: dict[str, Any]) -> None:
        """Append one event to the run's event log, and to its error log if it
        is bad news. No-op outside a run - between runs the permanent event
        archive is the record. Never raises: losing a log line must not
        take down whatever was being reported."""
        if self._prestart_fh is not None:
            self._write_prestart("event", float(entry.get("t") or time.time()),
                                 event_kind=entry.get("kind"), message=entry.get("message"))
        if self._events_fh is None:
            return
        stamp = datetime.fromtimestamp(
            entry.get("t") or time.time()).isoformat(timespec="milliseconds")
        elapsed = (entry.get("t") or time.time()) - (self.run_started_at or 0.0)
        line = (f"{stamp}  {elapsed:9.3f}s  "
                f"{str(entry.get('kind', '')):<12}  {entry.get('message', '')}\n")
        for fh, is_err in ((self._events_fh, False), (self._errors_fh, True)):
            if is_err and entry.get("kind") not in ERROR_KINDS:
                continue
            if fh is None:
                continue
            try:
                fh.write(line)
                fh.flush()
                if is_err:
                    self.error_rows += 1
                else:
                    self.event_rows += 1
            except Exception as exc:
                self.report_error("events", exc)

    @record_errors("run")
    def write_run_sample(self, sample: dict[str, Any], progress=None,
                         blank: set[str] | None = None) -> None:
        """Append one row from the sample dict _current_cycle already builds
        every telemetry tick - no extra device I/O, just a write if a run is
        active. No-op if no run export is open. `progress` (the recipe's
        RecipeProgress) adds cycle/step context, mirroring the manual
        extended log's `extra` fields.

        `blank` is the set of columns NOT measured since the previous row; they
        are written as empty cells. The channels run on independent loops at
        different rates (thermocouples ~2 Hz, voltage gauges ~10 Hz,
        instruments ~5 Hz, MFCs ~6 Hz), so without
        this a row would repeat whichever reading happened to be sitting in the
        snapshot and the file would claim measurements that never happened. The
        caller decides membership, so commanded state (the valve flags) is simply
        never put in the set - it is always current, never stale."""
        if self._run_fh is None:
            return
        elapsed = sample.get("t", 0.0) - (self.run_started_at or 0.0)
        cyc_num = getattr(progress, "cycle_fraction", None)
        paused = bool(getattr(progress, "paused", False))
        # No separate `paused` column: a reignite and an operator pause name
        # themselves in `recipe_step` (RecipeProgress.log_step). One descriptive
        # column instead of a step plus a 0/1 flag sitting beside it.
        step = (progress.log_step() if hasattr(progress, "log_step")
                else getattr(progress, "step_desc", ""))
        extra = {
            "recipe_cycle": getattr(progress, "cycle", ""),
            "cycle_number": cyc_num,
            "recipe_step": step,
        }
        run_header = ""
        if not self._run_keys:
            self._run_keys = sorted(k for k in sample if k != "t")
            header = ["elapsed_s", "iso_time", *(self._heading(k) for k in self._run_keys), *extra]
            run_header = ",".join(header) + "\n"

        def csv(v: Any) -> str:
            s = v if isinstance(v, str) else self._fmt(v)
            return f'"{s}"' if ("," in s or '"' in s) else s

        # Absolute wall-clock, so the ellipsometer merge can join this run's
        # channels to the ellipsometry (which is anchored to the same reactor
        # clock via its sidecar). elapsed_s stays first for back-compat.
        iso = datetime.fromtimestamp(
            sample.get("t") or time.time()).isoformat(timespec="milliseconds")
        skip = blank or ()
        row = [f"{elapsed:.3f}", iso,
               *("" if k in skip else self._fmt(sample.get(k))
                 for k in self._run_keys),
               *(csv(v) for v in extra.values())]
        try:
            self._run_fh.write(run_header + ",".join(row) + "\n")
            self._run_fh.flush()
            self.run_rows += 1
        except Exception as exc:
            self.report_error("run", exc)

        # Plot-ready by-cycle row: same channels keyed by fractional cycle
        # number, only for real (non-paused) in-cycle samples. Written in time
        # order, and cycle_number is monotonic across kept samples, so the file
        # is already sorted by cycle - no post-processing needed.
        if (self._bycycle_fh is not None and not paused
                and isinstance(cyc_num, (int, float))):
            cycle_header = ""
            if not self._bycycle_keys:
                self._bycycle_keys = self._run_keys
                cycle_header = ",".join(["cycle_number", *(self._heading(k) for k in self._bycycle_keys), "recipe_step"]) + "\n"
            brow = [f"{cyc_num:.6f}",
                    *("" if k in skip else self._fmt(sample.get(k))
                      for k in self._bycycle_keys),
                    csv(getattr(progress, "step_desc", ""))]
            try:
                self._bycycle_fh.write(cycle_header + ",".join(brow) + "\n")
                self._bycycle_fh.flush()
                self.bycycle_rows += 1
            except Exception as exc:
                self.report_error("bycycle", exc)

    def stop_run_export(self) -> None:
        self._close_files("run", self._run_fh, self._bycycle_fh, self._events_fh, self._errors_fh)
        self._run_fh = None
        self._bycycle_fh = None
        self._events_fh = None
        self._errors_fh = None
        self.run_started_at = None
        # No run in progress: anything opened from here on goes to data/ again.
        # Paths already handed out (run_path, bycycle_path) stay valid.
        self.run_dir = None
        self.run_stem = ""

    # -- ellipsometer sidecar ---------------------------------------------- #

    @property
    def ellipsometer_active(self) -> bool:
        return self._ell_fh is not None

    @record_errors("ellipsometer")
    def start_ellipsometer_capture(self, started_at: float) -> Path:
        """Open a new per-acquisition ellipsometer sidecar, named on the
        reactor-clock time of the acquisition's first streamed point (closing
        any previous one). Each row is a live FS-1 measurement paired with the
        reactor clock; reactor/analysis/ellipsometer_merge.py fits the
        fs_time -> reactor_epoch line from these and applies it to a downloaded
        refit file."""
        self.stop_ellipsometer_capture()
        # Inside a run this belongs in the run's folder; outside one it starts
        # loose in data/ and _adopt_open_sidecar moves it when a run begins.
        target_dir = self.run_dir or self.dir
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(started_at).strftime("%y%m%d_%H%M%S")
        base = self._stem(stamp)
        stem = self._collision_stem(target_dir, base, ("_ellipsometer.csv",))
        handles, paths = self._open_exclusive_bundle(
            target_dir, stem, ("_ellipsometer.csv",))
        self._ell_fh, self.ell_path = handles[0], paths[0]
        self._ell_fh.write("point_index,fs_time_s,reactor_epoch,reactor_iso,"
                           "thickness_live,thickness_unit,fit_diff,intensity,"
                           "temp,align_x,align_y\n")
        self._ell_fh.flush()
        self.ell_started_at = started_at
        self.ell_rows = 0
        # Which run this acquisition belongs to, or None while it is the
        # pre-run capture that _adopt_open_sidecar is allowed to claim.
        self._ell_adopted_run = (self.run_name or self.run_dir) if self.run_dir else None
        return self.ell_path

    def write_ellipsometer_point(self, point: Any) -> None:
        """Append one streamed measurement. `point` is duck-typed on
        EllipsometerPoint (index, time_s, thickness, thickness_unit, fit_diff,
        intensity, temp, align_x, align_y, t_recv). No-op if no sidecar is open.
        `thickness_live` is the instrument's uncalibrated fit - a cross-check,
        never the answer."""
        if self._ell_fh is None:
            return
        iso = datetime.fromtimestamp(point.t_recv).isoformat(timespec="milliseconds")
        row = [
            self._fmt(getattr(point, "index", None)),
            self._fmt(getattr(point, "time_s", None)),
            f"{point.t_recv:.3f}",
            iso,
            self._fmt(getattr(point, "thickness", None)),
            getattr(point, "thickness_unit", "") or "",
            self._fmt(getattr(point, "fit_diff", None)),
            self._fmt(getattr(point, "intensity", None)),
            self._fmt(getattr(point, "temp", None)),
            self._fmt(getattr(point, "align_x", None)),
            self._fmt(getattr(point, "align_y", None)),
        ]
        try:
            self._ell_fh.write(",".join(row) + "\n")
            self._ell_fh.flush()
            self.ell_rows += 1
        except Exception as exc:
            self.report_error("ellipsometer", exc)

    def stop_ellipsometer_capture(self) -> None:
        self._close_files("ellipsometer", self._ell_fh)
        self._ell_fh = None
        self.ell_started_at = None

    def stop(self) -> None:
        self._close_files("manual", self._fh, self._ext_fh)
        self._fh = None
        self._ext_fh = None
        self.started_at = None

    def close(self) -> None:
        self.finish_prestart_capture("interrupted", time.time())
        self.stop()
        self.stop_run_export()
        self.stop_ellipsometer_capture()

    # -- writing ------------------------------------------------------------ #

    @staticmethod
    def _fmt(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, bool):
            return "1" if v else "0"
        if isinstance(v, float):
            return f"{v:.6g}"
        return str(v)

    def write_sample(self, snapshot: dict[str, Any], progress=None, *,
                     sampled_at: float | None = None) -> None:
        if self._fh is None:
            return

        sampled_at = time.time() if sampled_at is None else sampled_at
        elapsed = sampled_at - (self.started_at or sampled_at)
        row = [
            f"{elapsed:.3f}" if key == ELAPSED_KEY else self._fmt(snapshot.get(key))
            for key in self.cfg.logging.columns.values()
        ]
        try:
            self._fh.write("\t".join(row) + "\n")
            self._fh.flush()
            self.rows += 1
        except Exception as exc:
            self.report_error("manual", exc)

        if self._ext_fh is not None:
            self._write_extended(snapshot, elapsed, progress, sampled_at)

    @record_errors("extended")
    def _write_extended(self, snapshot, elapsed, progress, sampled_at=None) -> None:
        extra = {
            "recipe_state": getattr(progress, "state", ""),
            "recipe_cycle": getattr(progress, "cycle", ""),
            "recipe_step": getattr(progress, "step_desc", ""),
        }
        if not self._ext_keys:
            self._ext_keys = sorted(k for k in snapshot if not k.endswith(".volts"))
            header = ["iso_time", "elapsed_s",
                      *(self._heading(k) for k in self._ext_keys), *extra]
            self._ext_fh.write(",".join(header) + "\n")

        def csv(v: Any) -> str:
            s = v if isinstance(v, str) else self._fmt(v)
            return f'"{s}"' if ("," in s or '"' in s) else s

        row = [
            datetime.fromtimestamp(time.time() if sampled_at is None else sampled_at).isoformat(timespec="milliseconds"),
            f"{elapsed:.3f}",
            *[self._fmt(snapshot.get(k)) for k in self._ext_keys],
            *[csv(v) for v in extra.values()],
        ]
        try:
            self._ext_fh.write(",".join(row) + "\n")
            self._ext_fh.flush()
        except Exception as exc:
            self.report_error("extended", exc)

    def status(self) -> dict:
        return {
            "errors": dict(self.errors),
            "active": self.active,
            "path": str(self.path) if self.path else None,
            "extended_path": str(self.ext_path) if self.ext_path else None,
            "rows": self.rows,
            "started_at": self.started_at,
            "dir": str(self.dir),
            "prestart": {
                "active": self._prestart_fh is not None,
                "path": str(self.prestart_path) if self.prestart_path else None,
                "rows": self.prestart_rows,
                "started_at": self.prestart_started_at,
            },
            "run_export": {
                "active": self.run_export_active,
                "path": str(self.run_path) if self.run_path else None,
                "rows": self.run_rows,
                "bycycle_path": str(self.bycycle_path) if self.bycycle_path else None,
                "bycycle_rows": self.bycycle_rows,
                "events_path": str(self.events_path) if self.events_path else None,
                "event_rows": self.event_rows,
                "errors_path": str(self.errors_path) if self.errors_path else None,
                "error_rows": self.error_rows,
            },
            "ellipsometer": {
                "active": self.ellipsometer_active,
                "path": str(self.ell_path) if self.ell_path else None,
                "rows": self.ell_rows,
            },
        }
