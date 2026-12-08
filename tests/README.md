# Testing methodology: the virtual reactor

How this project verifies control logic without touching real hardware, and
— just as important — what that verification does and does not prove.

## No pytest, on purpose

There is no test framework here. `tests/test_*.py` are plain scripts with a
`main()` that prints `PASS`/`FAIL` lines and returns a process exit code.
Run one directly:

```bash
python -m tests.test_ee_cvd_recipe
```

or all of them:

```bash
python -m tests.run_all
```

This matches how the rest of the project is verified — `tools/*.py` are
also plain scripts, and `CLAUDE.md` has always said "there is no pytest
suite." If a real framework starts pulling its weight (parametrization,
fixtures, parallel runs) that's worth revisiting, but it's a deliberate
choice made once already, not an oversight — bring it up before adding one.

## The core idea: fake the hardware boundary, not the software

The wrong way to test this codebase is to write a stand-in for `Supervisor`
that reimplements what `set_valve`/`set_mfc_setpoint`/etc. are supposed to
do. That tests your understanding of the code, not the code — and it can
pass while the real thing is broken, or fail while the real thing is fine,
because "the fake's `finish_run` zeroes every MFC" and "the real
`finish_run` zeroes every MFC only if `RunSession.end_cleanup` was armed" are two
different claims that happen to look similar from the outside. (This
happened during this project's own development: an earlier ad hoc harness
faked `Supervisor.finish_run()` directly, and every "MFCs zeroed at run
end" check passed — for the wrong reason. It was calling `RecipeRunner`
low-level enough to skip the exact code path that arms that behavior. See
`git log` around 2026-08-06 for the fix.)

The right way — what `reactor/testing/virtual_reactor.py` does — is to fake
the five device classes `Supervisor.start()` actually constructs:
`NiDaqBackend`, `MksMfc`, `ScpiInstrument`/`Mks937B`, `GlassmanFL`, `Keithley2260B`. Everything above that boundary —
`Supervisor` itself, `RecipeRunner`, every method in `recipe.py` — runs
completely unmodified, the exact same code path that runs against the real
reactor. A test doesn't call a look-alike `set_valve`; it calls the real
one, and the real one calls the fake `write_do`.

```
RecipeRunner / Supervisor.set_valve() / start_prestart() / ...   <- REAL, unmodified
        |
        v
Supervisor.daq.write_do()  Supervisor.mfcs["ar"].set_setpoint_sccm()  ...
        |                           |
        v                           v
   FakeDaq (in-memory dict)    FakeMfc (in-memory dict)      <- fake, "no physics"
```

## "No physics" — what that means and why it's fine

The fakes have no timing model, no settling curve, no failure-injection by
default. A digital-output write is readable back the instant it's written.
An MFC's flow tracks its commanded setpoint exactly. This is deliberate,
not a shortcut: what these tests verify is *sequencing and reaction* —
does the recipe open the right valve at the right point in the right
order, does a plasma dropout trigger a reignite, does an abort still close
the dose valve, does the cycle clock actually freeze while gated. None of
that requires modeling a solenoid's response curve. Timing itself is real
— `asyncio.sleep` is never mocked, so a test genuinely takes wall-clock
time and the actual scheduler runs the actual code, which is what caught
timing bugs (like a gas window landing at the wrong point when a cycle
boundary lands mid-tick).

## What this proves, and what it flatly cannot

**Proves:** the software reacts correctly to a given sequence of readings.
Command ordering, timeout/retry cadence, state transitions under an abort
or a pause, whether two independent pieces of logic (a gas schedule and a
reignite watchdog, say) interact correctly when driven by the same clock.

**Cannot prove anything about the physical reactor.** No test here can
tell you whether a valve actually opens when told, how fast, with what
deadband; whether `cDAQ2Mod1/ai1` really is the precursor-1 Baratron;
whether an MFC setpoint write actually round-trips over Modbus; whether the
plasma reignites in 150 ms or 1.5 s. Those are hardware questions. Every
`reactor-*` bd issue phrased as "confirm on real hardware" (channel
labelling, the fill valve, the first live EE-ALD run) stayed open until
someone actually ran the real thing — logic verification here was never
treated as a substitute for that, and it shouldn't be.

## How to write a new test

1. `async with VirtualReactor() as vr:` — gives you `vr.sup` (a real
   `Supervisor`), `vr.daq`, `vr.mfcs[id]`, `vr.instruments[id]` (the fakes).
2. Drive the real entry points, not internals — `vr.sup.start_cvd_run(...)`,
   `vr.sup.set_valve(...)`, `vr.sup.start_prestart(...)`. Going in through
   the same door the UI uses is what makes a test trustworthy; see the
   `finish_run`/`RunSession.end_cleanup` story above.
3. If the thing you're testing needs telemetry to flow (the trend buffer,
   the run-export CSV, anything read from `vr.sup.snapshot`), start
   `tests._support.autotick(vr)` — a background task standing in for the
   real `_control_loop`/`_current_loop`, on your own schedule instead of a
   timer's.
4. Poke fake values directly: `vr.instruments["ammeter"].value = 0.0`
   simulates the plasma going out; `vr.daq.raw["gauge.prec1_dose"] = 0.021`
   is a raw-volts Baratron reading (Supervisor applies its own scaling
   curve, same as it would to a real one — see the docstring in
   `virtual_reactor.py` for the exact per-channel-kind semantics).
5. If a check depends on timing relative to *when something actually
   happens* rather than a fixed wall-clock offset (e.g. "the plasma drops
   mid-exposure"), poll for the real condition with
   `tests._support.wait_for(pred)` — it returns False on timeout rather than
   hanging — instead of guessing an offset. `test_ee_ald_recipe.py`'s
   section 2 has a worked example.

   This is the single most common way to write a flaky test here, and it has
   bitten twice. The second time is worth knowing about because it is subtler
   than "the offset drifted": `test_prestart.py` section 3 slept 0.35 s, then
   dropped the sample current for exactly 0.2 s. But `_run_prestart` samples
   current every 0.2 s — so the entire dropout could fall between two samples.
   The sequence then never saw it, completed the hold uninterrupted, and the
   test failed on a race of its own making rather than on anything the reactor
   code did. **An event staged for less than one poll interval may never be
   observed at all**: wait for the code to acknowledge it (a counter moving, a
   state flag flipping) before undoing it.
6. Use `tests._support.Checker` for the `PASS`/`FAIL` bookkeeping so output
   stays consistent across files.
7. One `VirtualReactor` is commonly reused across several sections in a
   file for speed — if you do that, remember state carries over (an MFC
   setpoint set in section 2 is still set in section 3). Snapshot a
   "before" count (`len(vr.daq.do_writes)`, `len(vr.sup.events)`) and slice
   from there, or use an explicit sentinel value, rather than asserting a
   fresh-looking baseline. `test_prestart.py` section 4 has an example of
   getting this wrong and then fixed.

## Two safety guarantees the virtual reactor gives you for free

Both are load-bearing, not incidental — a test that forgets everything
else still can't damage the real project:

- `cfg.site.data_dir` is redirected to a throwaway temp directory, so the
  data logger and the automatic run-export never touch the project's real
  `data/`.
- Each Supervisor receives its own `StatePaths` and `DeviceFactory`. VirtualReactor
  supplies temporary paths and fake factories through the real startup/shutdown
  lifecycle, without monkeypatching global paths. Two instances can coexist.
  Manual polling is the default; `VirtualReactor(background_tasks=True)` exercises
  the production polling and reconnect tasks. Context-manager exit disconnects
  devices and removes temporary files even after a test failure.

## What's covered today

The runner discovers `tests/test_*.py` automatically. Tests below include real
Supervisor integration with fake devices and isolated file/number processing.

| File | Covers |
|---|---|
| `test_ee_ald_recipe.py` | Pulsed-beam mode: per-cycle beam pulse, gas lead/handoff off the single overlap, reignite mid-exposure, abort mid-dose |
| `test_ee_cvd_recipe.py` | Continuous-beam mode: beam on/off lifecycle, reignite watchdog, the cycle-clock gas schedule staying locked across a reignite, abort |
| `test_dose_pulses.py` | ALD/CVD repeated precursor dose counts, closed-valve waits, and cycle duration |
| `test_gauge_poll.py` | Precursor Baratron fast poll remains separate from thermocouple polling and the run-row clock |
| `test_prestart.py` | The operator pre-start sequence: happy path, unlimited-retry strike, a drop mid-hold restarting the hold, grounding the beam however it ends |
| `test_prestart_recipes.py` | Pre-start schema/capability coverage, protected Current recipe parity, typed parameter resolution and fail-closed target/action validation |
| `test_prestart_recording.py` | Named pre-start trace covers primed samples, events and live FS-1 points; run handoff, failure and abort close it correctly |
| `test_prestart_recipe_api.py` | Recipe CRUD/select/preview APIs, revision conflicts, restart persistence, corrupt-schema refusal and atomic/concurrent writes without hardware construction |
| `test_prestart_sequence.py` | Capability-driven custom execution, immutable launch/cleanup snapshots, alternate targets, partial-failure cleanup, abort idempotence and stale-review refusal before commands |
| `test_run_export.py` | The automatic per-run files: run CSV opens on start and closes on completion/abort, back-to-back runs don't collide, EE-ALD/EE-CVD rows retain aperture lifetime seconds, and the run-parameters report has a correct gas-schedule summary in both modes |
| `test_run_setup.py` | Versioned setup snapshots retain editable settings and detect gas identity differences |
| `test_run_setups.py` | New run setup discovery, file containment and invalid saved data |
| `test_run_setup_routes.py` | Review and apply checks require gas acknowledgement and reject stale or active-run requests |
| `test_mfc_interlock.py` | The Ar MFC isolation interlock — the one check no earlier ad hoc harness could exercise, because it lives in `Supervisor` itself, which every earlier fake replaced wholesale |
| `test_mfc_flow_flags.py` | Two-second MFC settling grace, one Error Log flag per flow excursion, and recovery without repeated events |
| `test_mfc_valve_position.py` | MKS G50 valve-position percent register, missing-register handling and unscaled HTTP fallback |
| `test_cycle_numbering.py` | Fractional cycle numbers: the clock freezing on a reignite/pause, monotonicity across a cycle boundary, the by-cycle export dropping frozen samples, and `recipe_step` naming a freeze itself (`reignite` vs `pause`) rather than a separate 0/1 column |
| `test_ellipsometer_decode.py` | The FS-1 wire format: record decoding against real captured bytes, resync past garbage, field-name-keyed parsing |
| `test_ellipsometer_merge.py` | The post-run join: dyn-file parsing (both shapes, minutes vs seconds), the time-map fit, the combined by-cycle merge and its warnings |
| `test_event_history.py` | Events append before a run, survive restart, restore only 72 hours of visible scrollback, and remain in the permanent archive |
| `test_docs.py` | The docs still describe THIS program: poll rates, hardware addresses, the channel map, MFC register addresses and run-file names quoted in prose are checked against the config and code, every module and test is listed where it should be, and superseded claims plus HCPES mA/acquisition-order and active-only header-error semantics are pinned. Reads files only |
| `test_sample_freshness.py` | The run export blanking a channel on rows where it was not resampled: state columns always filled, a slow channel blank on the ticks it missed and present on the ones it made, and the run-name prefix reaching the filename |
| `test_keithley_supplies.py` | The four DC supplies: *IDN? parsing, and above all WHEN their outputs are switched — coils on at pre-start, off at run end/abort, untouched by a reignite; the sample bias only *armed* at pre-start since 2026-08-26. The "not cycled by a reignite" assertion is the load-bearing one |
| `test_keithley_reconnect.py` | Failed serial handshake cleanup, COM renumbering on retry, and malformed poll recovery without output commands |
| `test_mks_937b.py` | Read-only Auger pressure protocol, invalid statuses, serial loss, telemetry and manual logging |
| `test_sensor_plot.py` | Popup series allowlist, durable compact sensor scrollback across readers, and live-history projection that retains extrema and gaps |
| `test_sample_bias_bracket.py` | The sample bias following the beam (2026-08-26, so the stage thermocouple reads clean while the beam is off): it comes up a lead time before every beam and drops a trail time after, once per beam in EE-ALD and once per run in EE-CVD, a reignite does not cycle it, the bracket does not lengthen a cycle, and an abort drops it at once with no queued flip able to bring it back |
| `test_analysis_layout_api.py` | `/api/analysis_layout` — the Analysis page's plot grid being server-owned (2026-08-26) so every machine sees the same plots: round trip, last-write-wins between browsers, and a damaged file degrading to "nothing saved" rather than a 500. Drives the real FastAPI app over raw ASGI **without** running its lifespan, so it never touches the DAQ or the serial ports |
| `test_gas_simultaneous.py` | The Simultaneous gas order (2026-08-26): two gases sharing the whole window instead of dividing it — each at its own flow, nothing switching mid-exposure, on once for the run in EE-CVD, and a lone Simultaneous gas refusing the run before it starts |
| `test_shutdown_teardown.py` | `Supervisor.stop()` finishing even when a device will not disconnect (2026-08-27): every step bounded and named, the DAQ still released, and the whole teardown well inside the hard deadline in `__main__`. Written after the Shut down button left a zombie holding the DAQ and COM8-COM12 |
| `test_soft_open.py` | The Ar pneumatic being pulsed open rather than flipped open (2026-08-26): the pulse train's shape and timing, that it comes out of *every* open — manual, pre-start, recipe — that the pulses' closes do not zero a live Ar setpoint the way a real close does, and that zero pulses turns it back off |
| `test_glassman_fl.py` | The HV supply's protocol codec, checked against byte strings printed in the vendor manual (and two captured off the real supply) rather than against itself, plus the readings reaching the snapshot and the run CSV |
| `test_run_timing.py` | ALD and off-grid CVD cycle durations within a 0.1 s software budget; countdown accuracy, plasma-loss freeze, and CVD pump pause/resume/abort. Written after Mo-015 ran 124 s long on 150 cycles |
| `test_merge_acceptance.py` | Event/error stream open/write/flush/close faults, report rewrite failure, nested diagnostic snapshots and bias scheduling across wall-clock jumps |
| `test_server_shutdown.py` | Shutdown/restart lifecycle: a WebSocket that never closes cannot park bounded teardown; the entry point always exits; the Windows parent waiter observes a real child process; restart requires one non-browser-opening child's readiness handshake before teardown; launch failures stay logged and retryable; the API identifies the replacement target/version for same-tab confirmation. |
| `test_param_migration.py` | The 2026-09-09 channel rename's escape hatch: run parameters saved as `h2_gas_*`, or posted by a browser still holding the old page, are renamed onto `mfc1_gas_*` on every read path with their values intact - and the old names never come back. Drives the real FastAPI app over raw ASGI |
| `test_pause.py` | Pause stopping the ACTION as well as the clock (2026-09-01): a wait step's countdown holding still, the dose valve closing and reopening with the rest of its pulse intact, the beam relay grounding and re-striking with the exposure budget frozen across it - and the two things pause deliberately does NOT touch, the sample bias and the scheduled gases |
| `test_live_params.py` | Changing run parameters mid-run (2026-09-01): a gas flow reaching the MFC immediately rather than at the next window, cycle length and the countdown re-derived, the fill regulator retuned rather than restarted, a lowered cycle count finishing the cycle in progress and stopping, every edit landing in the parameters report's CHANGES section - plus setpoint-vs-measurement warnings appearing, clearing themselves, and never refusing a value |
| `test_run_estimate.py` | `/api/run/estimate` — the run length shown on an idle Run tab (2026-08-28): that it is the *same* builder's `cycle_seconds` the countdown will start from rather than a second copy of the arithmetic, that EE-CVD comes out shorter, that teardown stays out of it, and that a half-typed gas schedule answers "no number" instead of a 500. Raw ASGI, no lifespan |
| `test_hv_and_prestart_abort.py` | The two actuation changes of 2026-08-21: HV commanded off however a run ends, without disturbing the front-panel levels; and `abort_prestart` undoing a pre-start (Ar, fill, relay de-energised, HV off) both after the plasma has struck and mid-strike |
| `test_file_naming.py` | One run = one folder and stem, including its readable report and loadable JSON setup; the run name reaches every file, an ellipsometer sidecar opened before Start run is adopted without losing a point, and the merged CSV has no doubled line terminators |

Three real bugs have been found and fixed via this suite. On 2026-08-06:
`RecipeRunner._apply_cvd_gas` not being called at a cycle boundary (a gas
window could be skipped and a gas left stranded on), and
`Supervisor.stop_prestart()` discarding the phase/done/strike-count info
`_run_prestart`'s own finally block had just set, so an operator-initiated
stop always reported back as bare "idle" instead of what actually happened.
On 2026-08-11, `test_run_export.py` section 5 was added after a maintenance
sweep found `DataLogger` still summarising the gas schedule via a
`GasSchedule.lead_s` field deleted when per-gas leads became one shared
overlap — every gas-scheduled run threw an `AttributeError` and silently lost
its parameter record. The lesson generalises: a code path whose failure is
swallowed into an event-log line needs a test, because nothing else will
notice it broke.

The same sweep fixed two flaky tests, both of which had been passing on luck:
`test_run_export.py` section 3 (two runs in the same second collide on the
one-second filename stamp — `reactor-cod`) and `test_prestart.py` section 3
(the poll-interval race described above). A test that fails once in ten runs
is worse than no test, because it teaches you to ignore a red suite.

## Architecture regression checks (2026-09-06)

All tests run on fake hardware and temporary files. The virtual reactor now
isolates `last_run.json` as well as labels and commanded valve state; the naming
test no longer requires a pre-existing repository `data/` directory.

| Module | Behavior checked |
|---|---|
| `test_aperture_lifetime.py` | Versioned human-readable state validates and replaces atomically; monotonic active spans, gaps, restart, corrupt/future files, write failure and duplicate replacement preserve history |
| `test_aperture_integration.py` | Existing Glassman/relay observations start and stop timing across grounded pulses, HV-off cleanup and disconnect gaps without extra reads or hardware writes |
| `test_aperture_api.py` | State exposure and confirmed identity-guarded replacement are idempotent, reject active timing, and never actuate the DAQ |
| `test_run_admission.py` | Duplicate and competing starts preserve accepted metadata; file recipes respect pre-start; abort cancels file preparation before hardware starts |
| `test_recording_errors.py` | Failed header/row writes, flushes and closes produce telemetry/events, close sibling handles, and leave control usable |
| `test_recording_worker.py` | Stalled disk does not block acquisition/commands; queued data is copied; backlog is bounded and overflow visible; accepted rows drain before close |
| `test_hcpes_model.py` | Versioned HCPES grids validate every configured gas/supply target, expand lazily in reviewed order, estimate duration, and link only compatible polarity sessions |
| `test_hcpes_controller.py` | Exclusive HCPES ownership, independent initial-plasma condition, restricted prestart, retry/establishment/parameter timers, repeated recovery after settling dropout, long-baseline spike-resistant drift, point drift through the final qualified reading, next-fresh-reading collection with aperture lifetime telemetry, inaccessible continuation, cleanup, and cancellation-safe recording preparation |
| `test_hcpes_recording.py` | Raw and qualified streams stay ordered and durable; plain-text summary, concise timeline CSV and point-section YAML stay readable (stage current in mA; steering/collimating settings in A); point tables retain gate/telemetry metadata including aperture lifetime seconds; linked polarity campaigns preserve both zero-bias rows |
| `test_hcpes_api.py` | Server-owned plans are revisioned and previewed without hardware; only a saved reviewed revision launches; completed opposite-polarity runs automatically derive a signed linked campaign |
| `test_hcpes_analysis.py` | Read-only analysis discovers completed/partial sessions and linked campaigns, types point telemetry with provenance, preserves signed zero ordering, reconstructs condition-completion order, exposes filtered raw intervals, and flags incompatible sources |
| `test_data_routes.py` | HTTP file listing, containment, refit and sidecar-only merging retain their contracts; repeated merges keep their run identity, merged type, ordinal, and separate deletion target; analysis work does not block concurrent requests |
| `test_error_log_clear.py` | Clearing the shared Error Log removes old entries across browsers and restarts while retaining event history and showing new errors |
| `test_telemetry.py` | Frames are stable snapshots; slow clients receive only the newest four frames |
| `test_static_assets.py` | Served HTML, CSS, page modules and transitive module imports are reachable without a build |

The optional development command `node tests/js/live-charts.mjs` runs chart
rendering, label updates, drag zoom, independent chart windows, follow-live and
keyboard checks against a small canvas/DOM harness. Node is not needed to run
the reactor or the Python suite. This harness does not prove browser appearance.

Live code submits copied samples through RecordingService. Use
`await sup.recording.drain()` before inspecting a file while recording is still
active; completed/aborted runs already drain their export. Standalone DataLogger
format tests may call its synchronous methods directly when no worker is active.

`node tests/js/control-bootstrap.mjs` also loads the real control page's ES
modules against its actual HTML element IDs, checks server-setting/history
bootstrap and chart integration, verifies the HTTPS WebSocket URL, and delivers
a telemetry frame to check Run readouts, Hardware pressure, plot drawing, and
FS-1 chart history restoration. `node tests/js/ell-chart-data.mjs` checks
actual-point deduplication, nm conversion, and acquisition breaks.

`node tests/js/aperture-card.mjs` checks lifetime/history formatting, cancel and
confirmed replacement behavior, unavailable/active guards and teardown.
`node tests/js/analysis-plot.mjs` pins exact auto-fit extents and independent
nearest-finite sample selection for sparse/asynchronous plotted series.
`node tests/js/hcpes-editor.mjs` checks plan editing, stage-current versus
support-supply unit boundaries,
settle/recovery help, progress/ETA and retry naming. `node
tests/js/hcpes-analysis.mjs` checks signed ordering, stage-current mA display,
support-supply A display, heat-map colour mapping,
full-condition hover data, filters, slices and heat cells. `node
tests/js/prestart-editor.mjs` checks visual pre-start recipe editing.

`test_dependencies.py` checks simultaneous instance isolation, read-only startup,
real polling task startup/shutdown, fake-device disconnection, and DMM current
responses normalized from explicit A/mA/µA forms into base amperes. It also
checks sparse FS-1 chart history and its read-only recovery endpoint.

## Maintenance regression checks

- `test_controller_contracts.py`: recipe execution and admission against minimal hosts.
- `test_fill_controller.py`: pulses, warnings, recovery and stop through real commands.
- `test_sweep_controller.py`: identification order, marking, bounded stop/error release,
  and ownership retained while adapter calls resist cancellation.
- `test_validation.py`: focused groups, discovered JS checks and failure reporting.
- `test_timing_prototype.py`: deterministic comparison with production exposure traces.

`python -m reactor.testing.validate full` runs the Python suite and all discovered
`tests/js/*.mjs` harnesses. Focus with `control`, `recording`, `api` or `frontend`.
Missing Node is reported as a skip locally; `--require-node` makes it a failure
for full/frontend checks. CI runs full strict checks on Windows.

- `test_parameters.py`: typed input defaults, coercions, raw report payloads and pre-start stages.
- `test_clock_domains.py`: monotonic duration/deadline clocks remain independent of
  forward/backward wall jumps, including CVD plasma-loss gating and overlapping pauses.
- `test_prestart_invalid.py`: invalid staged inputs clean up without commands and allow a later start.
- `test_recording_api.py`: explicit recording operations, copied data and ordered lifecycle.

- `test_run_lifecycle.py`: explicit admission/session phases, primed handover and cleanup before disk drain.
- `test_merge_integration.py`: live-edit report stalls cannot delay hardware cleanup;
  accepted reports drain in order; gas names, frozen telemetry and settings belong
  to their own reactor instance.

Shutdown tests replace process termination and registry access with isolated
test boundaries. The local Windows symlink test uses a resolved-path adapter if
the OS denies symlink creation; otherwise it exercises a real symlink.

`node tests/js/control-modules.mjs` covers transport reconnect/disposal, forms,
ordered device commands and browser back-forward-cache lifecycle.
