# Development guide

## Start here

This is a Python/FastAPI controller for a single UHV electron-beam ALD/CVD
reactor, with a browser UI using vanilla JavaScript ES modules and no build step.
[ARCHITECTURE.md](ARCHITECTURE.md) owns the runtime map;
[CONTROL_MODEL.md](CONTROL_MODEL.md) owns requested automatic behavior;
[RUN_PROGRAM.md](RUN_PROGRAM.md) owns recipe semantics;
[HARDWARE.md](HARDWARE.md) owns hardware identification;
[the test guide](../tests/README.md) explains the fake-device harness and its limits.
Use Beads for work history and outstanding tasks.
See [INTEGRATION.md](INTEGRATION.md) for branch provenance, compatibility and rollback.

## Environments

Windows is the supported development, CI and reactor platform. The reactor host
uses NI-DAQmx and instrument drivers; tests inject fake hardware. Use Python 3.12
for a consistent development/CI environment. In PowerShell, create an environment:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m tests.run_all
```

Commands below use `python` to mean
that environment's interpreter. Node is development tooling for browser-module
checks, not a reactor runtime dependency. Do not start the hardware server to
run tests. `python -m reactor --check` validates configuration without serving.

## Change-to-test map

Run a listed Python test as `python -m tests.<module>` (omit `.py`). Paths below
identify the owner; public Supervisor commands remain the hardware boundary.

| Change | Read first | Focused Python modules |
|---|---|---|
| Dependency construction, instance paths and controller contracts | [dependencies.py](../reactor/dependencies.py), [contracts.py](../reactor/control/contracts.py), [supervisor.py](../reactor/supervisor.py) | `test_dependencies`, `test_controller_contracts` |
| Run admission, cancellation and cleanup | [run_coordinator.py](../reactor/control/run_coordinator.py), [supervisor.py](../reactor/supervisor.py), [recipe.py](../reactor/control/recipe.py) | `test_run_admission`, `test_run_lifecycle`, `test_hv_and_prestart_abort` |
| Live edits, reports and instance isolation | [run_coordinator.py](../reactor/control/run_coordinator.py), [recording.py](../reactor/recording.py) | `test_live_params`, `test_merge_integration`, `test_run_export` |
| Pause, bias and simultaneous gases | [recipe.py](../reactor/control/recipe.py) | `test_pause`, `test_sample_bias_bracket`, `test_gas_simultaneous` |
| Process shutdown and recording receipts | [instances.py](../reactor/instances.py), [supervisor.py](../reactor/supervisor.py) | `test_server_shutdown`, `test_shutdown_teardown` |
| Permanent event archive and restart scrollback | [event_history.py](../reactor/event_history.py), [supervisor.py](../reactor/supervisor.py), [control.js](../reactor/server/static/control.js) | `test_event_history`, `test_error_log_clear`, `test_static_assets`, `tests/js/control-bootstrap.mjs` |
| ALD/CVD timing and gas scheduling | [recipe.py](../reactor/control/recipe.py), [recipe_model.py](../reactor/control/recipe_model.py), [clock.py](../reactor/control/clock.py) | `test_ee_ald_recipe`, `test_ee_cvd_recipe`, `test_run_timing`, `test_cycle_numbering`, `test_clock_domains`, `test_merge_acceptance` |
| Timing prototype and production trace compatibility | [timing_prototype.py](../reactor/testing/timing_prototype.py), [recipe.py](../reactor/control/recipe.py), [clock.py](../reactor/control/clock.py) | `test_timing_prototype`, `test_clock_domains` |
| Run and pre-start parameters | [parameters.py](../reactor/control/parameters.py), [recipe_model.py](../reactor/control/recipe_model.py), [prestart_model.py](../reactor/control/prestart_model.py), [prestart.py](../reactor/control/prestart.py) | `test_parameters`, `test_prestart_invalid`, `test_prestart_recipes`, `test_run_admission` |
| Pre-start recipes, persistence, APIs and execution | [prestart_model.py](../reactor/control/prestart_model.py), [prestart_store.py](../reactor/control/prestart_store.py), [prestart.py](../reactor/control/prestart.py), [app.py](../reactor/server/app.py), [supervisor.py](../reactor/supervisor.py) | `test_prestart`, `test_prestart_recipe_api`, `test_prestart_recipes`, `test_prestart_sequence`, `test_keithley_supplies`, `test_hv_and_prestart_abort` |
| HCPES characterization plans, execution, ETA, recording and analysis | [hcpes_model.py](../reactor/control/hcpes_model.py), [hcpes_store.py](../reactor/control/hcpes_store.py), [hcpes.py](../reactor/control/hcpes.py), [hcpes_recording.py](../reactor/hcpes_recording.py), [hcpes_analysis.py](../reactor/server/hcpes_analysis.py) | `test_hcpes_model`, `test_hcpes_controller`, `test_hcpes_recording`, `test_hcpes_api`, `test_hcpes_analysis`, `test_analysis_layout_api` plus `tests/js/hcpes-editor.mjs` and `tests/js/hcpes-analysis.mjs` |
| HCPES aperture lifetime and maintenance history | [aperture_lifetime.py](../reactor/aperture_lifetime.py), [supervisor.py](../reactor/supervisor.py), [aperture-card.js](../reactor/server/static/aperture-card.js) | `test_aperture_lifetime`, `test_aperture_integration`, `test_aperture_api`, plus `tests/js/aperture-card.mjs` |
| Fill regulation, gauge polling and MFC telemetry | [fill.py](../reactor/control/fill.py), [supervisor.py](../reactor/supervisor.py), [nidaq.py](../reactor/devices/nidaq.py), [mks_mfc.py](../reactor/devices/mks_mfc.py) | `test_fill_controller`, `test_gauge_poll`, `test_mfc_flow_flags`, `test_mfc_interlock`, `test_mfc_valve_position`, `test_prestart`, `test_ee_ald_recipe` |
| Valve identification sweep | [sweep.py](../reactor/control/sweep.py), [supervisor.py](../reactor/supervisor.py) | `test_sweep_controller` |
| Recording, run display identity and file formats | [recording.py](../reactor/recording.py), [datalog.py](../reactor/datalog.py), [run_identity.py](../reactor/run_identity.py) | `test_recording_api`, `test_recording_worker`, `test_recording_errors`, `test_run_export`, `test_prestart_recording`, `test_file_naming`, `test_data_routes`, `test_sample_freshness` |
| Saved setup loading | [run_setup.py](../reactor/run_setup.py), [run_setups.py](../reactor/server/run_setups.py), [run_setup_routes.py](../reactor/server/run_setup_routes.py) | `test_run_setup`, `test_run_setups`, `test_run_setup_routes`, `test_file_naming`, `tests/js/run-setup.mjs` |
| Telemetry and data routes | [telemetry.py](../reactor/telemetry.py), [data.py](../reactor/server/data.py) | `test_telemetry`, `test_data_routes`, `test_ellipsometer_merge` |
| FS-1 live charts and reconnect history | [supervisor.py](../reactor/supervisor.py), [telemetry.py](../reactor/telemetry.py), [ell-chart-data.js](../reactor/server/static/ell-chart-data.js), [live-charts.js](../reactor/server/static/live-charts.js) | `test_dependencies`, `test_static_assets`, `tests/js/ell-chart-data.mjs`, `tests/js/control-bootstrap.mjs` |
| Numbered merged-file picker labels and selection | [data.py](../reactor/server/data.py), [analysis.js](../reactor/server/static/analysis.js) | `test_data_routes`, `test_file_naming`, `test_static_assets` |
| Hardware sensor popup and durable compact history | [sensor_archive.py](../reactor/sensor_archive.py), [sensor_plot.py](../reactor/server/sensor_plot.py), [sensor-plot.js](../reactor/server/static/sensor-plot.js), [sensor-plot-data.js](../reactor/server/static/sensor-plot-data.js) | `test_sensor_plot`, `test_static_assets`, `tests/js/sensor-plot.mjs`, `tests/js/control-bootstrap.mjs` |
| Frontend modules | [control.js](../reactor/server/static/control.js), [live-charts.js](../reactor/server/static/live-charts.js), [aperture-card.js](../reactor/server/static/aperture-card.js), [hcpes-editor.js](../reactor/server/static/hcpes-editor.js), [analysis.js](../reactor/server/static/analysis.js), [analysis-plot.js](../reactor/server/static/analysis-plot.js), [hcpes-analysis.js](../reactor/server/static/hcpes-analysis.js) | `test_static_assets` plus Node commands below |
| Documentation and entry guidance | [AGENTS.md](../AGENTS.md), [test guide](../tests/README.md) | `test_docs` |

```sh
python -m compileall -q reactor tests
git diff --check
```

For a localized change, run the directly affected test modules and nearby
integration tests. Do not run the full repository suite by default; it is large
and is appropriate for broad changes, release validation, or a required CI gate.
In Codex's native Windows restricted sandbox, Python's `tempfile` creates
mode-0700 directories that the sandbox process cannot reopen. Run Python test
modules that use `TemporaryDirectory` or `mkdtemp` with escalated command
permissions from the first invocation; changing `TEMP` to a workspace path does
not fix the directory ACL. This applies to `VirtualReactor` tests and validation
groups that include these tests as well.
For example, a restart shutdown change uses `test_server_shutdown`,
`test_keithley_reconnect`, and `test_telemetry`. Use
`python -m reactor.testing.validate control` (or `recording`, `api`,
`frontend`) when the change spans a whole group. Without `--require-node`,
missing Node is reported as skipped. CI requires Node and runs on Windows.

Run the affected baseline before editing, add regression coverage for the
behavior at stake, and run targeted checks after each step and before handoff.
Prefer observed test conditions over guessed
sleep durations. Retain real asynchronous integration tests alongside any
simulated-clock tests. A passing test with fake devices proves software
sequencing, not valve response, physical timing or browser appearance.

## Versioned push and release workflow

Every authorized code push advances the smallest semantic-version component by
default: increment the patch version (`2.0.0` becomes `2.0.1`). If Zach gives an
explicit version for that push, use it instead. Numeric components never have
leading zeroes, so use `2.0.1`, not `2.0.01`.

Before pushing, update both `reactor.__version__` and the version displayed in
`reactor/server/static/index.html`, and include those changes in the same commit.
Push the branch without creating the release tag, monitor the GitHub `Validate`
workflow, and require it to pass. Only then create and push an annotated
`vMAJOR.MINOR.PATCH` tag on that exact green commit and verify the remote branch
and tag refs. If validation fails, fix it in a new versioned commit and repeat;
do not tag a failing commit or move an existing published tag unless Zach
explicitly requests that history rewrite. Tag pushes do not rerun validation,
because the tagged commit already passed before the tag was created.

## Runtime facts that must stay explicit

The last-commanded valve state is not measured valve position. Recording errors
are latched for the server session because a later successful write cannot
restore lost data. Run timing is cooperative software timing, with no verified
upper jitter bound; elapsed exposure and wall timestamps have different purposes.
See the architecture and control documents for details rather than duplicating
hardware specifications or historical run narratives in agent entry files.
