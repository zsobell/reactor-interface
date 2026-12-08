# Reactor Interface

A Python + browser control interface for Zach's **UHV electron-beam ALD reactor**,
replacing the old, buggy LabVIEW program (`LV Prog Main Zach.vi`). Everything a
non-programmer needs to change lives in the web UI or in one YAML file; the code
underneath is plain, diffable, and greppable.

> **Resuming in a new chat? Read this whole file, then
> [docs/HARDWARE.md](docs/HARDWARE.md) and [docs/RUN_PROGRAM.md](docs/RUN_PROGRAM.md).**
> Project memory belongs in Beads (`bd remember`), not ad hoc memory files.
> [docs/CONTROL_MODEL.md](docs/CONTROL_MODEL.md) describes the operator-requested
> interlock, flags, sequences and cleanup. **Zach is the sole arbiter of reactor
> behavior — do not add automatic hardware actions without his approval.**

---

## What this reactor is

An ultra-high-vacuum chamber for electron-beam-assisted ALD. Confirmed by querying
the hardware (not by trusting the old VI, which is full of dead code):

- **Cold-cathode chamber gauge** (base ~3e-8 Torr) + **3 Baratrons** (10 Torr heads)
- **Sample-stage, precursor-bubbler and bakeout thermocouples**, plus two
  connected but not yet functionally identified thermocouples
- **Keithley DMM6500** measuring sample current (the plasma/e-beam diagnostic)
- **3 MKS G50 mass flow controllers** (Ar plus generic MFC 1 / MFC 2
  background channels) — flow, temperature and
  setpoint all over Modbus; HTTP only for full scale and identity
- **Film Sense FS-1 in-situ ellipsometer**, read-only over its live TCP stream
- **XP Glassman FL1.5F1.0 high-voltage plasma supply** (1500 V / 1.0 A) on USB,
  with voltage, current and arc count logged. The operator enables HV at its
  front panel; while HV is on, the interface can command a guarded current
  limit with an 800 V voltage limit. Requested run, pre-start and HCPES cleanup
  commands **HV off**.
- **4 Keithley 2260B DC supplies** — stage bias, steering coils, grid bias,
  collimating coils. Logged, and their outputs switched on at pre-start
- **Pneumatic valves** across two control boxes, incl. precursor manifolds, a
  micro-pulse dose valve, forelines, a gate valve, and a plasma-ground relay
- **NI CompactDAQ** (two cDAQ-9174 chassis) for all analog/digital I/O

Full channel-by-channel map: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

## Starting it

Desktop shortcut **Reactor Interface** — pinnable to the taskbar. It launches
`pythonw.exe -m reactor --port 8000 --open`, so there is **no console window**,
and opens the UI in the browser.

Because there is no console, everything the console would have printed goes to
`server.log` in the project root instead — startup, device connections, and any
reason the server failed to come up. That file is the only record a windowless
launch has; check it first if clicking the shortcut appears to do nothing.

To watch it live instead, run it with a console:

```bash
.venv\Scripts\python.exe -m reactor --port 8000
```

To pick up a code change, use **Diagnostics → Restart server**. It performs the
same complete shutdown as **Shut down server**, starts one waiting replacement
without opening another browser window, and confirms the replacement version in
the existing tab. If a restart cannot be confirmed, check `server.log` before
trying again.

---

## Run it

Python 3.12 in a venv (already set up in `.venv/`).

```bash
python -m reactor
```

Opens `http://127.0.0.1:8000/`. **Open that in a real browser (Chrome/Edge)** on
the reactor PC — the embedded preview panes don't composite scroll correctly.

```bash
python -m reactor --check      # validate config and print the I/O summary, no serving
python -m reactor --open       # also open a browser
```

Localhost needs no login. Before exposing the server beyond it (Tailscale/LAN),
set `REACTOR_PASSWORD` (and optionally `REACTOR_USER`, default `reactor`) in the
environment — that switches on HTTP Basic auth across pages, API *and* the
telemetry WebSocket. It is a login, not encryption: run it over the VPN or LAN,
where the transport is already private. With no `REACTOR_PASSWORD` set, startup
logs a warning and the server is open.

### The one hard constraint: LabVIEW vs. this program

NI-DAQmx gives **one** program exclusive use of a module's analog input. **Close
the LabVIEW VI before running this** or it reports "resource reserved" on the DAQ
channels. The MFCs (network devices) and the DMM (USB) are unaffected.

---

## The GUI

The control page is [index.html](reactor/server/static/index.html), with
`control.css` and `control.js` composing the transport, run-form, device-panel,
live-chart, pre-start, HCPES and aperture-card ES modules. It uses vanilla
JavaScript with no build step or external libraries. It talks to the
server over a WebSocket. Thermocouples and supplies use `site.loop_hz` (2 Hz
default). All four configured pressure inputs on the NI 9201 voltage module
(`cDAQ2Mod1/ai0` through `ai3`: Ar, precursor 1, precursor 2, and chamber)
use `site.gauge_hz` (10 Hz). Sample current, periodic WebSocket telemetry,
browser updates, and run-CSV rows use `site.current_hz` (5 Hz),
and the MFCs have their own `site.mfc_hz` loop (6 Hz), so a slow network read
cannot stall the plasma diagnostic.

Three tabs:

- **Run** — hero numeric readouts (chamber pressure, stage temp, precursor
  fill pressure, bubbler temp, sample current), the **EE-ALD / EE-CVD run
  panel** with collapsible gas scheduling / advanced timing / pre-start
  panels, and three independent live plots (run monitor, MFC flow,
  temperatures) each with its own time window, hover readout, and
  drag-to-zoom.
- **Hardware** — valves (grouped by control box, each individually actuable
  and renameable), the 3 MFCs (live flow, reported internal valve position %, settable flow, renameable), other
  pressure gauges, other inputs, instruments, Keithley power-supply voltage/current
  controls and output toggles, and the Glassman monitor (HV off at run end), the **ellipsometer** readout (stream
  state, points banked this acquisition, live fit), and primary-sensor detail.
  Click a temperature or pressure value for a live popup plot. The 5/15/60-minute
  presets and a manually entered time range are separate modes; a start time
  without an end follows live data. Drag to zoom or hover and use arrow keys to
  pan/zoom. A five-second sensor scrollback is saved in
  `data/sensor_history.sqlite3` and remains available across server restarts.
  **Reset collection** closes the current local FS-1 sidecar and waits for its
  next data set; the reactor sends no command to the instrument.
- **Diagnostics** — a valve-identification sweep tool, data logging, a
  visual **HCPES characterization** grid builder/live monitor, connections
  table (every device, the FS-1 included), and the event log. A
  header chip shows any condition that is wrong **right now** — fill pressure
  off setpoint, a dead plasma, a disconnected device — and clears itself the
  moment the condition does; the log is the history. Post-run ellipsometer sync
  lives on the Analysis page, next to the plots it feeds.
  Events outside runs are archived in `config/event_history.jsonl`; the last
  72 hours return to the Event Log after a server restart.

Plus a separate **[Analysis page](reactor/server/static/analysis.html)** at
`/analysis` for post-run plotting — a persistent run-data grid and a dedicated
HCPES session/campaign tab with parameter slices, heat maps, a run-sequence
view and a raw excluded-interval inspector. Measured stage current and its drift
use mA/mA/min; steering and collimating supply settings remain in A. The
run-sequence view plots each result in the order conditions completed and shows
the complete commanded condition on hover, making it useful for spotting
long-term drift rather than interpreting it as a one-parameter response curve.
HCPES heat-map and point hover details appear below the plot so they cannot
cover cells or be clipped at the plot edge. The current plot selection follows
you between sources; **Save view** stores named plot/filter layouts on the
server and in the browser. If a saved axis, metric or filter value is absent
from a newly loaded source, the page chooses an available value and identifies
what could not be restored. The run-data tab provides
property-vs-cycle plots over the run CSVs and the ellipsometry-merged file,
and a drop box for **Auger (AES) spectra**, each of which gets its own
autoscaled plot alongside them.
The run selector shows the run's name and local date for new recipe runs, with
`02`, `03`, and so on for repeated names on one date. **Rename** changes that
display name across the run, by-cycle and merged selections; the recorded
files keep their paths. Older recipe runs without identity metadata remain
loadable but cannot be renamed. The trash button previews the exact-stamp
run files it will remove and asks for confirmation. The HCPES source selector
shows plan or renamed source name plus date, provides its own Rename button,
and permits confirmed deletion of an unlinked session bundle. Campaigns and
their linked sessions cannot be deleted there; active runs and captures block
deletion. These actions remove recorded data, so inspect the preview first.
Its file operations cannot touch hardware, which is why it is its own
page rather than a fourth tab: it can be left open beside a running experiment.
Details in [docs/RUN_PROGRAM.md](docs/RUN_PROGRAM.md).

### The run panel + plots (the main workflow)

Everything is editable **in the interface** — no YAML/code editing for normal use:
- Choose **EE-ALD** (pulsed beam, fixed exposure per cycle) or **EE-CVD**
  (continuous beam, dosing on top of it) from the mode selector. Set cycles,
  dose pressure, dose time, pump A, (EE-ALD: beam exposure, pump B), min
  current, gas scheduling, and advanced timing. They persist on the server in `config/run_params.json`; each browser keeps a
  localStorage cache.
- Optional **Pre-start**: select a server-owned recipe, review its resolved
  start and abort sequences, then launch it. The protected **Current pre-start**
  preserves the established Ar/fill/plasma sequence; duplicate it in the UI to
  build alternate typed, capability-checked sequences without editing code.
- **Start run** builds and launches the run (`POST /api/run/ald` or
  `/api/run/cvd`).
- A **phase strip** highlights the active phase with a live countdown; the
  beam shows exposure remaining (EE-ALD) or lit-time banked (EE-CVD), both
  pausing during a reignite.
- **Run monitor**: stacked live plots — chamber pressure (log, optionally
  smoothed for display only) on top, sample current (auto-ranging µA/mA) on
  the bottom, with **plasma-relay flips overlaid** on the current trace
  (dashed grey = scheduled, solid red = reignite). Drag to zoom, arrow keys
  to pan/zoom while hovering, hover for a value readout, "Follow live" to
  re-attach.
- The server automatically saves a named **run CSV** in that run's data folder,
  starting with the first sample and closing the file however the run ends.
  The trace is retained even if the browser closes.

`_run.csv` is the **raw** trace (every tick, reignites and pauses included, each
named in `recipe_step`); `_bycycle.csv` is the same minus anything frozen, keyed
by cycle; the merged file is that plus ellipsometry.

**Every file a run writes goes in one folder, named for the run:**

```
data/Mo-015/
    Mo-015_260821_131256_prestart.jsonl       pre-start samples and events, if used
    Mo-015_260821_131320_run.csv              trace, by time
    Mo-015_260821_131320_bycycle.csv          trace, by fractional cycle
    Mo-015_260821_131320_run_params.txt       the settings, in plain text
    Mo-015_260821_131256_ellipsometer.csv     FS-1 sidecar for this run
    Mo-015_260821_131320_reactor_synced.csv   the post-run merge, once made
```

An unnamed run gets a folder named for its timestamp instead. The parameters
file is plain text, not JSON, and opens in Notepad. New recipe runs also write
`<run-stamp>_analysis.json` in the same folder for the Analysis selector's
name/date/ordinal; it is included when deleting that run's files.

HCPES characterization writes a separate immutable directory per acquisition:
open `run_summary.txt` for an immediate overview, `timeline.csv` for a concise
chronological trace including the stage-current trend, or `points.yaml` for
readable condition-by-condition subsections. The same directory retains
`manifest.yaml`, full `raw.jsonl`,
filtered `qualified.jsonl`, spreadsheet-ready `points.csv`, and nested
all-channel statistics in `point_channels.jsonl`.
These HCPES records include cumulative `aperture_lifetime_s` alongside chamber
pressure, stage temperature, and the other sampled reactor channels; the
compact point table exposes its per-condition mean.
Each saved plan has a separate initial-plasma condition. The controller
establishes and settles the plasma there, collects no qualified sweep samples,
then moves to point 1 using the selected parameter-change settling rule. This
lets a deliberately difficult first sweep point remain in the grid without
making startup depend on it.
After settling, each condition accepts the next user-selected number of fresh
sample-current readings (default five) at the instrument telemetry rate. It
adds no separate sample interval or collection-duration target.
The live **Estimated remaining** value uses completed sweep conditions to
estimate the time per remaining condition. Its average begins after the
one-time initial plasma settle; **Elapsed** still includes the entire session.
In Diagnostics, the most recently commanded HCPES parameter has a green box
in the **Currently commanded** list.
The displayed and recorded rate is a spike-resistant trend over a separate
rolling window (default 5 s for establishment and 3 s after parameter changes).
It remains “measuring” until enough fresh readings exist. The longer stability
timer counts how long that rolling rate stays below its limit, and the point
summary includes the trend through the final accepted reading.
Linked positive/negative acquisitions remain separate and a campaign directory
adds `campaign.yaml` plus signed `combined_points.csv`; it never rewrites either
source session.

How the run actually behaves is documented in **[docs/RUN_PROGRAM.md](docs/RUN_PROGRAM.md)**.

---

## Architecture

A single Supervisor owns hardware. Recipe/pre-start controllers use its command
methods, telemetry projects its state, and recording writes through a dedicated
worker. Analysis file work runs off the event loop. Read
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for ownership, timing, startup,
shutdown, persistence and failure behavior.

```
config/reactor.yaml           hardware addresses, channels and gauge scaling
config/recipes/*.yaml         optional file-based recipes
config/{labels,valve_state,last_run,run_params,prestart_recipes,hcpes_plans,aperture_lifetime}.json  operator metadata/settings
reactor/
  __main__.py                 CLI and single-process Uvicorn lifecycle
  aperture_lifetime.py        versioned HCPES runtime and replacement history
  dependencies.py             device factories and per-instance persistence paths
  instances.py                per-instance server registry and Windows sibling shutdown
  config.py                   validated hardware/configuration models
  supervisor.py               hardware ownership, polling, commands and run admission
  telemetry.py                stable snapshots and bounded WebSocket fan-out
  recording.py                ordered file work on a dedicated recording thread
  hcpes_recording.py          immutable raw/qualified/point/campaign bundles
  datalog.py                  manual/run/by-cycle CSVs and ellipsometer sidecars
  event_history.py            append-only event archive and restart scrollback
  run_identity.py             display names and date-based run file identities
  run_setup.py                versioned, loadable settings captured with new runs
  run_report.py               pure formatting of readable run parameters
  sensor_archive.py           durable compact sensor scrollback for Hardware plots
  control/
    clock.py                  injected elapsed and wall-clock sources
    recipe_model.py           recipe schema and pure ALD/CVD builders
    recipe.py                 recipe execution, gas schedules and exposure clocks
    prestart_model.py         pre-start recipe schema, capabilities and pure resolution
    prestart_store.py         atomic recipe-library persistence and revision checks
    prestart.py               capability-driven execution, progress and abort lifecycle
    hcpes_model.py            typed parameter grids, estimates and polarity compatibility
    hcpes_store.py            revisioned HCPES plans and linked campaigns
    hcpes.py                  exclusive characterization, settling, recovery and cleanup
    run_coordinator.py        run admission, immutable session metadata and cleanup lifecycle
    contracts.py              typed capabilities consumed by controllers
    parameters.py             typed run and staged pre-start parameters
    fill.py                   fill regulation task and pressure flags
    sweep.py                  valve identification task and markers
  devices/
    base.py                   Reading and device lifecycle contract
    nidaq.py                  DAQ inputs; one output task per valve line
    mks_mfc.py                MKS G50 Modbus measurements/setpoints; HTTP metadata/fallback
    instrument.py             VISA/SCPI instruments such as the DMM6500
    mks_937b.py               read-only Auger hot-cathode pressure over RS232
    glassman_fl.py             Glassman monitoring, guarded current limit and HV off
    keithley_2260b.py          Keithley monitoring, manual controls and requested run outputs
    ellipsometer.py            read-only FS-1 TCP stream and decoder
  analysis/ellipsometer_merge.py  pure refit/sidecar clock mapping and merge
  server/
    app.py                    HTTP control, lifecycle, authentication and pages
    data.py                   analysis/file routes, with worker-based file operations
    run_setups.py             discover and read saved run settings
    run_setup_routes.py       review settings and check gas identity before reuse
    hcpes_analysis.py         HCPES bundle validation, analysis and display metadata routes
    sensor_plot.py            read-only pressure/temperature history projection
    static/index.html         control page markup
    static/control.css        control-page styles
    static/control.js         page composition and telemetry rendering
    static/control-transport.js  HTTP and WebSocket connection lifecycle
    static/control-run-forms.js  run parameters, persistence and mode hints
    static/control-device-panels.js  supply/MFC/valve panels and commands
    static/live-charts.js     live plotting and chart interaction
    static/hcpes-editor.js    Diagnostics parameter-space builder and run monitor
    static/aperture-card.js   aperture history card and confirmed replacement flow
    static/analysis.html      analysis page markup
    static/analysis.css       analysis-page styles
    static/analysis.js        finished-run and Auger analysis
    static/analysis-plot.js   reusable run/Auger plot rendering and interaction
    static/hcpes-analysis.js  HCPES slices, heat maps, trends and raw inspector
    static/sensor-plot.html   one-sensor popup from Hardware values
    static/sensor-plot.js     live popup plot, axes and hover readout
    static/sensor-plot-data.js  bounded canvas point reduction
    static/sensor-plot.css    popup layout
  testing/virtual_reactor.py   fake hardware, real application/controllers, temporary files
  testing/validate.py          focused/full Windows Python and Node validation
  testing/timing_prototype.py  isolated event-driven ALD exposure experiment
tools/
  discover_hardware.py         read-only hardware enumeration and identification
  probe_glassman.py            read-only HV supply port/baud/address probe
  bridge_sensor_archive.py     read-only bridge until the updated server restarts
  watch_channels.py           input observation for channel identification
  pulse_line.py               one-line actuation tool, with confirmation
tests/                        python -m tests.run_all
```

Rejected duplicate starts leave the active run's metadata unchanged. Disk write
failures and recording-backlog overflow appear in telemetry and the event log;
the header alert shows one only while the owner of that exact recording stream
is active. They do not stop the experiment, and their history remains available
for the server session because a subsequent successful row cannot restore lost
data. Run files are drained on completion and shutdown.

---

## Current state (2026-10-27)

**Working and verified against real hardware:** all inputs (pressure, 3
Baratrons, stage/bubbler/bakeout TCs + 2 more TCs, DMM current), all 3 MFCs (read +
write, flow holds while the program stays connected), all 11 valves
(individually actuable, each on its own DAQmx line so one write can't flip a
sibling), valve state persisted across restarts, editable display labels, and
the FS-1 ellipsometer stream (connects and captures sidecars).

**EE-ALD** (pulsed beam, one exposure per cycle) has now been **run and
tuned on real hardware** (`reactor-alz`, `reactor-2z1`, confirmed
2026-08-06).

**Logic-verified against the virtual reactor (`tests/`), not yet confirmed on
real hardware:** the **EE-CVD** run (continuous beam, dosing on top of it), the
operator **pre-start** sequence, HCPES characterization and linked-polarity
analysis, gas scheduling (single overlap field, freezes with the plasma), and
the ±20% fill-pressure flag. Those tests run the real
`Supervisor` and recipe engine against fake devices — they prove sequencing and
reaction, never anything about the physical reactor. See
[tests/README.md](tests/README.md) for exactly where that line falls.

**Editable entirely in the UI:** MFC setpoints, every valve, run mode and all
its parameters, pre-start recipes, HCPES parameter-space plans and settle/retry
profiles, aperture replacement history, and every valve/MFC/gauge display name.

**Known open items** (`bd ready` is authoritative): physical qualification of
the HCPES characterization/recovery/cleanup sequence and the aperture-runtime
observation logic remains separate from the passing fake-device suite. The
Glassman accepts guarded current-limit commands with an 800 V limit while HV
is already on. Its local-to-remote handoff was checked on hardware at 100 mA;
current regulation under a plasma load still needs qualification
(see [docs/GLASSMAN_FL.md](docs/GLASSMAN_FL.md)). The NI 9265 current-output module's purpose
is still unknown and deferred (`reactor-5u2`, low priority).

Full history of what's shipped and what's still open lives in the **bd**
issue tracker (`bd list --status=closed` / `bd ready`), not just in this file.

### The issue tracker is backed up (set up 2026-08-21)

The **bd** issues live in a Dolt database under `.beads/embeddeddolt/`, which is
gitignored — so until now the tracker existed on this machine only, and a disk
failure would have taken the whole project history with it. It now syncs to the
same GitHub repo as the code, under a separate ref:

```bash
bd dolt push      # upload the issue history to refs/dolt/data
bd dolt pull      # bring down changes made elsewhere
```

The remote is `git+https://github.com/zsobell/reactor-interface.git` — the same
URL git already uses, so it needs no new account, no SSH key and no separate
service. Dolt keeps its data in `refs/dolt/data`, well clear of `refs/heads/`,
so it cannot collide with the source history.

**To restore it on another machine** (verified end to end, 2026-08-21 — a fresh
clone came back with every issue, note and closure intact): clone the repo, then
run `bd bootstrap` inside it. Bootstrap notices `refs/dolt/data` on the origin
remote by itself and clones the database instead of starting an empty one; the
remote URL does not have to be committed anywhere for that to work.

Two things worth knowing:

- **Clone somewhere with a short path on Windows.** Dolt's remote-cache
  directory is long and the hashes on the end are 64 characters, so a deep clone
  path blows past the 260-character limit and `bd bootstrap` fails with
  `Filename too long`. It is not an auth or config problem. `C:\Users\<you>\repo` is fine;
  a temp directory several levels down is not.
- **A `__dolt_remote_info__` branch appears** in the repo's branch list on
  GitHub. That is Dolt's own bookkeeping, not a stray branch of yours; leave it
  alone.

---

## Common changes

| Want to… | Do this |
|---|---|
| change MFC flow | set it on the MFC card in the UI (Hardware tab) |
| open/close a valve | its Open/Close button in the UI (Hardware tab, grouped by control box) |
| change any run parameter | the run panel fields on the Run tab (persist automatically) |
| rename a valve / MFC / Baratron | its ✎ button in the UI (persists to `config/labels.json`; blank reverts to the `reactor.yaml` default) |
| fix the gauge curve or a channel | `config/reactor.yaml` (see docs/HARDWARE.md) |
| add a driver for new equipment | a class in `reactor/devices/` returning `Reading`s; the UI/logger pick it up |

---

## What this program will and will not do to the reactor

**[docs/CONTROL_MODEL.md](docs/CONTROL_MODEL.md)** is the complete answer. Summary:
commands execute exactly as given except for the narrow, operator-requested
guards and sequences documented there: pressure/setpoint warnings, Ar
isolation and soft-open behavior, ownership/admission rules, and explicit
run/pre-start/HCPES cleanup. HCPES additionally owns every MFC and its four
support supplies for the acquisition, with each background MFC either swept or
held at zero. This is deliberate: Zach is the sole arbiter of reactor behavior.
