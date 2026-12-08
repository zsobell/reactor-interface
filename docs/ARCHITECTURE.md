# Runtime architecture

One Python process owns one reactor. `python -m reactor` validates the hardware
map, creates the FastAPI application, and uses its lifespan to connect and stop
the Supervisor. Run one Uvicorn worker: multiple workers would each construct a
Supervisor and compete for the same DAQ modules and serial ports.

## Ownership and dependencies

```mermaid
flowchart TD
    Browser[Control page] -->|HTTP commands| API[FastAPI app]
    API --> Supervisor
    Supervisor --> RunCoordinator
    RunCoordinator --> RecipeRunner
    Supervisor <--> RecipeRunner
    Supervisor <--> PrestartController
    Supervisor <--> HCPES[HCPES Controller]
    Supervisor --> Aperture[Aperture lifetime observer]
    Supervisor --> Devices[Device adapters]
    Devices <--> Hardware
    Supervisor --> Telemetry
    Telemetry -->|WebSocket snapshots| Browser
    Supervisor --> RecordingService
    RecordingService -->|dedicated worker| DataLogger
    DataLogger --> Files[Run files]
    Analysis[Analysis page] --> DataRoutes[Data routes]
    Analysis --> HCPESRoutes[HCPES analysis routes]
    DataRoutes -->|worker thread| Files
    HCPESRoutes -->|load or confirmed session delete| Files
```

- `dependencies.py` supplies device factories and per-instance `StatePaths`.
  Production and VirtualReactor share Supervisor startup/shutdown; tests can
  disable background polling while retaining the same connection lifecycle.
- `supervisor.py` owns connections, live readings, valve commands, fill
  commands and physical run cleanup. Its public command methods remain
  the application hardware boundary.
- `control/recipe_model.py` defines the schema and pure ALD/CVD builders.
  `control/recipe.py` executes them and maintains exposure/cycle clocks; it
  re-exports the schema/builders for existing imports.
- `control/clock.py` supplies named elapsed and wall-clock callables. Supervisor
  injects one `Clock` into the coordinator, recipe runner, pre-start controller,
  HCPES controller and aperture-lifetime observer.
  VirtualReactor accepts a clock for deterministic duration and timestamp tests.
- `control/contracts.py` describes the capabilities controllers consume. They
  query public run admission and report events without accessing private locks.
- `control/fill.py` owns fill regulation; `control/sweep.py` owns valve
  identification. Supervisor delegates progress and commands. Sweep stop/shutdown
  bounds each release and task-settlement attempt and cancels after a grace
  period. It may return while an uncooperative adapter is still unwinding, with
  device cleanup unresolved until that task finishes. Unfinished sweep and
  release tasks retain ownership, so a new sweep cannot overlap late I/O.
  Failed or timed-out releases report an unconfirmed output state instead of
  claiming the lines are low.
- `control/prestart_model.py` owns the versioned recipe schema, device/action
  capability catalog, parameter resolution and pure preview generation.
  `control/prestart_store.py` owns the server-side library, atomic replacement
  and optimistic revision checks. `control/prestart.py` snapshots one resolved
  start/abort sequence, owns its task and progress, and calls Supervisor public
  methods for every hardware action. One session-owned abort task is shared by
  concurrent callers and shielded from caller cancellation; admission remains
  closed until it finishes. Stop hands over primed; abort runs the snapshotted
  recipe cleanup. The protected Current recipe retains the prior
  Ar/fill/relay/HV/DC-supply behavior.
- `control/hcpes_model.py` owns the versioned characterization plan, typed
  parameter axes, a distinct initial-plasma condition, lazy Cartesian
  expansion, duration estimates and polarity compatibility signature.
  `control/hcpes_store.py` owns the revisioned plan
  library and linked-polarity campaign state. `control/hcpes.py` owns one
  resolved acquisition, including its restricted initial-plasma startup,
  stability gates, bounded recovery and cleanup. It reaches hardware only through public
  Supervisor methods and holds exclusive admission against recipes, pre-start,
  fill regulation, valve identification and manual writes to owned controls.
- `telemetry.py` builds independent snapshots and manages bounded subscriber
  queues. A later reading cannot mutate an already published frame. Each slow
  viewer retains at most four frames; older frames are dropped. Non-finite
  instrument values become JSON `null` in the published copy, while the source
  readings remain untouched.
- `sensor_archive.py` saves one low-resolution pressure/temperature snapshot
  every five seconds in `data/sensor_history.sqlite3` through the recording
  worker. Manual Hardware popup ranges query that archive without a time-based
  deletion and combine it with recent in-memory samples at the range boundary.
  Archive queries reduce long ranges into bounded time buckets, retaining
  endpoints, extrema and gaps. The Run charts keep their separate one-hour
  memory buffer. If archive initialization fails, live monitoring continues
  and the error is reported. An open popup keeps every new five-hertz reading
  for precise hover/zoom, merging the live tail after history reloads. It
  trims its oldest points only after 36,000, retaining the newest 30,000.
- Live recording callers use explicit lifecycle/sample/capture methods and
  read metadata from RecordingService snapshots. Generic dispatch remains a
  compatibility seam for isolated tests.
- `recording.py` serializes recording operations on its own single worker.
  `datalog.py` owns file formats/handles, while `run_report.py` formats the plain
  text parameter report. Callers in the live application use RecordingService;
  direct DataLogger calls are intended for isolated synchronous format tests.
- `hcpes_recording.py` owns immutable characterization bundles and linked
  campaign derivation. Raw and qualified JSON Lines retain full snapshots;
  compact point CSV rows carry core trends; nested point-channel JSON Lines
  carry statistics for every numeric qualified channel. Plain-text run summary,
  concise timeline CSV and multi-document point YAML are derived from the same
  ordered records for direct operator inspection. Device-facing setpoints and
  explicitly named machine columns retain A. Measured stage current and its
  drift use mA/mA/min at the operator boundary; steering and collimating supply
  settings remain in A throughout.
- `aperture_lifetime.py` integrates already-observed Glassman/relay state on a
  monotonic clock and atomically owns replacement history. It performs no
  hardware reads or writes.
- `server/data.py` owns file discovery, containment checks, merge orchestration
  and run-analysis HTTP routes. Its file selector and direct CSV load exclude
  HCPES bundle paths; those belong to the HCPES analysis routes. It receives a
  directory, never a Supervisor.
  `analysis/ellipsometer_merge.py` remains pure text/number processing.
- `server/hcpes_analysis.py` separately validates and reads HCPES bundles for
  the Analysis page. It has no Supervisor/device dependency and cross-checks
  campaign claims against both immutable source manifests before presenting a
  linked negative-to-positive series.
- `server/app.py` owns the shutdown/restart HTTP lifecycle receipt. Restart
  cannot bypass `Supervisor.stop()`: `__main__.py` first creates one detached
  replacement, requires its readiness handshake, and then lets it wait for the
  parent PID using the Win32 process query in `instances.py`. Only then does the
  app run the same bounded teardown and process exit. A compact lifecycle JSONL
  journal is imported into the replacement's ordinary Event Log/Error Log, so
  the handoff remains visible after the parent disappears. Lifecycle timestamps
  advance strictly even when Windows reports the same wall-clock tick, so a
  newly logged error stays newer than a Clear errors marker after restart. The
  browser recognizes the replacement by a fresh per-process identity before
  reloading the same tab.
- `event_history.py` appends every Supervisor event immediately to the unbounded
  local `config/event_history.jsonl` archive, including pre-start and the gap
  before a run's recording opens. On restart, Supervisor restores only the
  preceding 72 hours into the Event Log; the archive is not trimmed. The
  lifecycle journal is merged for events written by a replacement process
  before Supervisor exists. Event and Error panels show local dates and times.

## Polling and experiment timing

Four asyncio tasks poll at separate rates: thermocouples/supplies at `loop_hz` 2 Hz,
the entire NI 9201 voltage module (`cDAQ2Mod1`) at `gauge_hz` 10 Hz,
current/telemetry and run rows at `current_hz` 5 Hz, and MFCs at `mfc_hz` 6 Hz by default.
The 10 Hz module read includes every configured channel: `ai0` Ar Baratron,
`ai1` precursor 1 dose Baratron, `ai2` precursor 2 dose Baratron, and `ai3`
chamber cold-cathode pressure. Selecting the precursor 1 channel for the fast
path selects its **device**, so all four pressure readings and their freshness
timestamps advance at the faster poll rate.
Blocking instrument calls use worker threads and device locks. MFC reads cannot
hold up the current loop. Recipes and pre-start execute on the event loop.
The fill controller waits for a newly acquired pressure value after each pulse's
operator-set settle interval before it can pulse again. The fast gauge poll does
not publish a WebSocket frame or submit a recording row. The whole browser page
still receives and renders periodic frames at 5 Hz; pressure values can change
on more of those frames because they are measured at 10 Hz. Run CSV rows remain 5 Hz and
manual recording ticks remain 2 Hz. Faster pressure sampling means run pressure
cells are usually fresh on each row instead of blank between 2 Hz reads; it does
not add rows or columns or change the recording clock. The compact sensor archive
keeps its 5-second sampling interval.

`Clock.elapsed` is monotonic and drives exposure credit, holds, deadlines,
cycle progress and ETA. `Clock.wall` supplies epoch timestamps for events,
telemetry and run metadata. DataLogger retains its own wall-clock origins for
manual logs and their filenames. The run CSV's
`elapsed_s` column retains its historical wall-clock subtraction
(`sample["t"] - run_started_at`) for file-format compatibility; it is not the
time source for control decisions and can reflect a system-clock adjustment.

The live snapshot carries the last known value. Run exports use read-sequence
counters to leave a channel blank unless it was measured since the previous
row. Samples and recipe progress are copied before crossing to the recording
worker, so a later tick cannot change a queued row.

Recording samples use a bounded backlog (2,048 pending jobs by default). When
full, further samples are rejected and a recording error is latched in status
and history; control continues. The header promotes it only while the owning
recording stream is active, then clears while the event/error logs retain it.
Lifecycle operations are ordered behind accepted writes.
Pre-start opens a dedicated `<run_name>_<timestamp>_prestart.jsonl` in
`data/<run_name>/` before the first sequence action. It records dated events,
current-loop samples (including pressure, ammeter and supply readings),
commanded valves, channel freshness, and live ellipsometer points through the
primed interval. Run handoff writes a `run_start` marker and closes the file;
abort writes `aborted`. If the name is chosen only at run start, the pre-start
file is moved from `data/unnamed-prestart/` into the run's folder. Shutdown
closes any remaining file with an `interrupted` marker. These files are not
pruned by the 72-hour event-view limit.
Stopping a run performs hardware cleanup before waiting for its recording to
close. Server shutdown gives recording close a five-second deadline and reports
timeout or latched recording errors in its receipt. A released device port does
not prove that queued files were flushed. Accepted worker jobs retain ownership
after caller cancellation; the process exit deadline can still interrupt a hung
filesystem operation.

Generic analysis file reads, merging and saving run in a worker, separate from the
recording executor. This removes synchronous analysis work from the control
event loop, but it is not a hard real-time guarantee: CPU work still shares the
Python process, and small settings writes remain synchronous. HCPES analysis is
bounded and parses session/campaign files in FastAPI's synchronous endpoint
worker pool. Confirmed deletion removes only a selected, unlinked HCPES
session bundle. Run-data deletion matches one exact run stamp and previews its
files before confirmation. New recipe runs carry an analysis identity file so
the selector shows run name and date, adds 02 for a same-day repeat, and can
rename the displayed run without moving raw files. HCPES source renaming edits
display metadata in its manifest or campaign document; HCPES session deletion
rejects linked campaigns and active acquisitions. Named HCPES plot layouts
are saved in `config/hcpes_analysis_plots.json`, with a browser copy for
immediate restoration. The selected view is reconciled against each new
source's available axes, metrics and filters. Per-run event and
error files use the recording worker; recording-error events are not submitted
back to that failing writer. Hard physical deadlines require measured end-to-end timing and
suitable hardware, such as supported hardware-clocked DAQ output or a PLC;
deployment measurements remain separate from fake-device acceptance in Beads.

## Run admission and recording failures

`control/run_coordinator.py` owns normal-run admission, cancellation and an
immutable `RunSession` containing selected valve IDs and cleanup policy.
`idle`/`finished` → `preparing` → `executing` → `finishing` → `finished` is the
normal lifecycle. A cancelled preparation restores prior metadata and finishes
without executing a recipe. Pause/reignition remain runner phases within an
executing session. `in_progress` also observes the runner task, keeping admission
closed through its final unwind. Pre-start phases remain separate.

All run starts share the coordinator lock. A running recipe or pre-start is checked before
changing run metadata or opening another export. Recording is prepared before
starting recipe execution. Abort/shutdown can cancel a start waiting on file
preparation, without starting the recipe or advancing the remembered run name.
Live edits share an edit lock with run completion. They preserve the admitted
hardware identities and append change history using elapsed time. Each built
run owns a canonical parameter snapshot and monotonic revision. Browser edits
send run identity, revision and only dirty fields; stale revisions are refused
before mutation. Legacy unversioned callers retain last-write behavior.

HCPES has a separate controller task but uses the same Supervisor admission
boundary. Ownership begins before recording preparation and remains through
physical cleanup and recording close. A cancelled or failed recording open
cannot orphan ownership. Manual commands to its MFCs, four support supplies or
relay are refused while it runs; unrelated background-MFC control is also
refused because every configured MFC is either an explicit axis or locked zero.

Recording errors (open, header/row write, flush, close, or backlog overflow)
appear in `logging.errors` and the event log. The control-page header promotes
one only while the owner of that exact recording stream remains active.
Repeated identical errors are deduplicated. Errors remain visible for the server
session in logging state/history because later successful writes do not repair
missing experiment data.
Recording failure does not add an automatic hardware action or stop a run.
Run and manual recording files are created exclusively. If a timestamp stem is
already present, the logger allocates `_02`, `_03`, and so on for the complete
companion bundle before publishing any handles. Parameters and ellipsometer
sidecars share that stem; adoption and merged output also avoid replacement.
Repeated merged exports append `_02`, `_03`, and so on after
`_reactor_synced`. Analysis resolves each copy through the original run's
identity file, labels it with its merge number, and treats the newest numbered
copy as the latest merged result. Removing a numbered copy leaves the run's
other files intact.

## Browser and persistence

There is no frontend build step. `index.html` loads `control.css` and the ES
module `control.js`; `live-charts.js` owns plotting and chart interaction through
an explicit `createLiveCharts` interface, while `hcpes-editor.js` owns the
Diagnostics characterization builder/monitor. `analysis.html` loads
`analysis.css`, `analysis.js`, reusable `analysis-plot.js`, and the isolated
`hcpes-analysis.js` tab. The latter presents stage current in mA, support-supply
current in A, and defines
acquisition order as condition-completion sequence; its hover supplies every
commanded setpoint plus outcome/provenance.
The Supervisor keeps up to 3600 actual FS-1 measurements for
`/api/ellipsometer/trend`; `control.js` merges that history with live telemetry,
and `ell-chart-data.js` deduplicates points and converts thickness to nm for
the Run and Hardware charts. The history is in memory and clears on server
restart; raw sidecar recording remains the persistent source.
`control-transport.js` owns HTTP/WebSocket lifecycle and gives every restart or
shutdown probe a per-request timeout within one monotonic overall deadline.
`control-run-forms.js` owns parameter persistence/modes plus acknowledged active
values, drafts, revision conflict recovery and operator-visible edit status, and
`control-device-panels.js` owns supply/MFC/valve rendering and commands;
`aperture-card.js` owns the maintenance-history card. Cached
page navigation suspends/resumes transport; final unload disposes handlers.
Static assets revalidate on reload.

Hardware mapping is YAML. Labels, last-commanded valve state, last-started run
name, shared run parameters, the pre-start recipe library, the HCPES plan and
campaign library, and the shared generic-analysis layout are JSON. All state
paths, including the process registry, are supplied through `StatePaths`.
The restart lifecycle journal is JSON Lines because two successive processes
append to it and the replacement imports its recent records.
Machine-local maintenance state uses that boundary too:
`config/aperture_lifetime.json` is a versioned atomic record of observed HCPES
beam time and replacement history. Its owner consumes already-polled Glassman
status plus last-commanded relay state; it never polls or commands hardware.
The supervisor projects its current total into sampled telemetry as
`aperture_lifetime_s`; normal run exports and HCPES raw/qualified and point
records consume that same derived value without another hardware read.
Browser localStorage caches next-run parameters
and stores display preferences. Generic experiment records are CSV/text under
`data/<run>/`; HCPES session/campaign directories are immutable bundles directly
under the configured data directory. Beads' Dolt database tracks development work, not reactor state.
Valve state is commanded state, not measured position, and restoring it never
writes a hardware output.

The server binds to `0.0.0.0` by default. `REACTOR_PASSWORD` enables Basic auth
for pages, API and WebSocket; `--host 127.0.0.1` binds locally. The control page
uses `wss:` when served over HTTPS. See CONTROL_MODEL.md for the exact, explicitly
requested automatic actions and lifecycle behavior.

## Validation

Run `python -m reactor.testing.validate full --require-node` for the complete
Python and browser-module regression suite, or `python -m tests.run_all` for
Python only. The Node harnesses under `tests/js/` cover live charts, bootstrap,
transport/forms/device modules, pre-start and HCPES editors, HCPES analysis,
generic analysis plots and the aperture card. Node is optional at runtime.
These checks use fake hardware and do not validate physical hardware or browser
appearance.

Typed input models in `control/parameters.py` preserve the original raw payload
for settings/reports. Run inputs normalize once before building a recipe.
Pre-start resolves and validates the complete versioned recipe before its first
hardware command, then executes the immutable start and abort snapshots.
