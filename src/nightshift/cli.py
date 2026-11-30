"""Command line: python -m nightshift <command>.

up-check and check-secrets work now. The other commands are stubs that say which part of the
build will provide them, and exit with status 3 so a script cannot mistake a stub for success.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path

import psycopg

from nightshift import __version__
from nightshift.config import HEARTBEAT_PATH, Role, Settings

EXIT_NOT_IMPLEMENTED = 3
HEARTBEAT_MAX_AGE_SECONDS = 30.0

# command -> (help text, what will provide it)

SCOREBOARD_FILE = Path("results") / "scenarios.txt"
NL = chr(10)
TRAP_RESULTS = Path("tests") / "trap-pack"


def _configure_event_loop() -> None:
    """psycopg 3 cannot use the default Windows event loop (CLAUDE.md golden rule 9)."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _check_database(role: str, settings: Settings) -> bool:
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5) as connection:
            row = connection.execute("SELECT current_user, current_setting('server_version')").fetchone()
    except psycopg.OperationalError as error:
        print(f"FAIL  {role}: cannot log in as {settings.db.user}: {str(error).strip()}")
        return False
    assert row is not None
    print(f"ok    {role}: logged in as {row[0]} (Postgres {row[1]}) at {settings.db.host}:{settings.db.port}")
    return True


def _check_heartbeat() -> bool:
    from nightshift.agent.runtime import heartbeat_age

    age = heartbeat_age(HEARTBEAT_PATH)
    if age is None:
        print("FAIL  agent heartbeat: none yet")
        return False
    if age > HEARTBEAT_MAX_AGE_SECONDS:
        print(f"FAIL  agent heartbeat: last beat {age:.0f}s ago")
        return False
    print(f"ok    agent heartbeat: last beat {age:.0f}s ago")
    return True


def _check_http() -> bool:
    from nightshift.control.app import PORT

    url = f"http://127.0.0.1:{PORT}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
            ok = response.status == 200
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"FAIL  control http {url}: {error}")
        return False
    print(f"{'ok  ' if ok else 'FAIL'}  control http {url}: status {response.status}")
    return ok


def cmd_up_check_llm() -> int:
    """Probe the provider with a few tiny live calls and report what streams. Needs a key; costs well under a cent."""
    from nightshift.llm.smoke import run_probes

    settings = settings_for("agent")
    if not settings.llm_api_key:
        print(
            "up-check --llm needs a model key: put NS_LLM_API_KEY=gsk_... in the project .env (never in chat or git).",
            file=sys.stderr,
        )
        return 2
    print(f"probing {settings.llm_base_url} with {settings.planner_model} (a few tiny streamed calls) ...")
    probes = asyncio.run(run_probes(settings))
    for probe in probes:
        print(f"{'ok  ' if probe.ok else 'NO  '}  {probe.name:22} {probe.detail}")
    needed = {"json_mode_stream", "tool_call_stream"}
    return 0 if all(p.ok for p in probes if p.name in needed) else 1


def cmd_up_check(args: argparse.Namespace) -> int:
    if args.llm:
        return cmd_up_check_llm()
    in_container = bool(os.environ.get("NS_DB_USER"))
    roles: Sequence[str]
    if args.role:
        roles = [args.role]
    else:
        roles = [os.environ["NS_DB_USER"].removeprefix("ns_")] if in_container else ["agent", "control"]
    results = []
    for role in roles:
        settings = Settings.from_env() if in_container else Settings.for_host(_as_role(role))
        results.append(_check_database(role, settings))
    if args.heartbeat:
        results.append(_check_heartbeat())
    if args.http:
        results.append(_check_http())
    return 0 if all(results) else 1


def _as_role(name: str) -> Role:
    if name not in ("agent", "control", "admin"):
        raise ValueError(f"unknown role: {name}")
    return name  # type: ignore[return-value]


def _repo_root() -> Path:
    done = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "--show-toplevel"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else Path.cwd()


def cmd_check_secrets(args: argparse.Namespace) -> int:
    from nightshift.secrets_scan import run

    return run(Path(args.root) if args.root else _repo_root())


def settings_for(role: str) -> Settings:
    """Settings for this process: its own environment in a container, the local .env on a host."""
    return Settings.from_env() if os.environ.get("NS_DB_USER") else Settings.for_host(_as_role(role))


def _open_control(settings: Settings) -> psycopg.Connection | None:
    """A control-role connection, or None when the database is not there (a fresh clone, no stack running)."""
    try:
        return psycopg.connect(settings.db.conninfo(), connect_timeout=3, autocommit=True)
    except psycopg.OperationalError:
        return None


def _resolve_run(arg: str, connection: psycopg.Connection | None, traces_dir: Path) -> tuple[str | None, Path | None]:
    """A run id, `latest`, or the path of a .jsonl file -> (run id, the file copy if it can be found)."""
    from nightshift.control.trace import find_trace_file, latest_run_id

    if arg.endswith(".jsonl") or Path(arg).is_file():
        path = Path(arg)
        return path.stem, path
    run_id = latest_run_id(connection, traces_dir) if arg == "latest" else arg
    return run_id, (find_trace_file(traces_dir, run_id) if run_id else None)


def cmd_verify_trace(args: argparse.Namespace) -> int:
    """Verify a run's hash chain. With the database it also checks that both copies agree; without it (or with --file-only)
    it checks the file alone, which is all a fresh clone can do with a committed trace."""
    from nightshift.control.trace import verify_file, verify_run

    settings = settings_for("control")
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    connection = None if args.file_only else _open_control(settings)
    try:
        run_id, path = _resolve_run(args.run_id, connection, traces_dir)
        if run_id is None:
            print(
                "no trace to verify: there is no run in the database and no .jsonl file in the traces folder",
                file=sys.stderr,
            )
            return 2
        if connection is not None:
            report = verify_run(connection, traces_dir, run_id, path)
            missing_in_db = report.fault is not None and "no events for run" in report.fault.message
            if not missing_in_db:
                print(report.summary())
                return 0 if report.ok else 1
        if path is None:
            print(
                f"no file copy of {run_id} was found in {traces_dir} and the database has none either", file=sys.stderr
            )
            return 2
        report = verify_file(path)
        print(report.summary())
        return 0 if report.ok else 1
    finally:
        if connection is not None:
            connection.close()


def _archive_leftovers(settings: Settings) -> None:
    """A reset database no longer knows the files an earlier run landed, and a landed file is evidence, so a reset does not
    delete them: it moves them into <folder>/archive/<time>/ and says so. That is also what lets the README's chaos command
    be run again."""
    from datetime import UTC, datetime

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    for folder in (settings.landing_dir, settings.notices_dir):
        if not folder.is_dir():
            continue
        leftovers = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")]
        if not leftovers:
            continue
        target = folder / "archive" / stamp
        target.mkdir(parents=True, exist_ok=True)
        for path in leftovers:
            path.rename(target / path.name)
        print(f"archived {len(leftovers)} leftover file(s) from {folder} into {target}")


def cmd_seed(args: argparse.Namespace) -> int:
    from nightshift.pipeline.seed import seed

    if os.environ.get("NS_DB_USER"):
        print("nightshift seed needs the admin role and runs on the host, not inside a service.", file=sys.stderr)
        return 2
    settings = Settings.for_host("admin")
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            result = seed(connection, traces_dir)
        _archive_leftovers(settings)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot log in as {settings.db.user}: {str(error).strip()}", file=sys.stderr)
        return 2
    print(
        f"seeded {result.batches} batches, {result.orders} orders, {result.customers} customers "
        f"(trace run {result.run_id})"
    )
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    """Poll ./landing and ingest every stable file as the agent role. --once: one pass, then exit."""
    import time

    from nightshift.control.trace import TraceWriter
    from nightshift.intake.ingest import ingest_file
    from nightshift.intake.watcher import LandingWatcher

    settings = settings_for("agent")
    watcher = LandingWatcher(settings.landing_dir)
    try:
        with (
            psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection,
            TraceWriter(connection, settings.traces_dir) as trace,
        ):
            print(f"watching {settings.landing_dir} (trace run {trace.run_id})")
            passes = 0
            while True:
                for path in watcher.poll():
                    result = ingest_file(connection, trace, path)
                    print(f"{result.status:15} {result.batch_id} rows={result.data_rows} issues={list(result.issues)}")
                passes += 1
                if args.once and passes >= 2:
                    return 0
                time.sleep(settings.poll_seconds)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot log in as {settings.db.user}: {str(error).strip()}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


def cmd_chaos(args: argparse.Namespace) -> int:
    """Write a broken batch into ./landing (and notices into ./notices) and record the ground truth."""
    from datetime import UTC, datetime

    from nightshift.chaos.generator import UnknownScenario, inject
    from nightshift.chaos.scenarios import SCENARIOS

    if args.list or not args.scenario:
        for scenario in SCENARIOS.values():
            print(f"{scenario.name:30} {scenario.case:10} {scenario.kind:17} {scenario.default_hour:%a %Y-%m-%d %H:00}")
        return 0 if args.list else 2
    settings = Settings.for_host("agent")
    hour = None
    if args.hour:
        hour = datetime.fromisoformat(args.hour)
        hour = hour.replace(tzinfo=UTC) if hour.tzinfo is None else hour
    try:
        done = inject(
            args.scenario,
            landing_dir=settings.landing_dir,
            notices_dir=settings.notices_dir,
            ground_truth_dir=Path(args.ground_truth_dir) if args.ground_truth_dir else Path("chaos") / "ground_truth",
            hour=hour,
        )
    except UnknownScenario as error:
        print(str(error), file=sys.stderr)
        return 2
    except FileExistsError as error:
        print(f"refusing to overwrite {error.filename}: a landed file is evidence", file=sys.stderr)
        return 2
    written = [*done.landing_files, *done.notice_files]
    names = ", ".join(p.name for p in written) or "no file"
    print(f"injected {done.scenario.name} for {done.hour:%Y-%m-%d %H:00} UTC: {names}")
    print(f"ground truth: {done.ground_truth_path}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Run the agent in this terminal: watch ./landing and ./notices and handle each file unattended."""
    from nightshift.agent.loop import run_agent

    if os.environ.get("NS_DB_USER"):
        settings = Settings.from_env()
    else:
        settings = Settings.for_host("agent")

    from nightshift.agent.kill import EXIT_KILLED, AgentKilled, KillHooks, supervise

    async def main() -> None:
        stop = asyncio.Event()
        hooks = KillHooks()
        work = run_agent(settings, stop, once=args.once, arrivals=not args.no_arrivals, hooks=hooks)
        await supervise(settings, work, hooks, soft_stop=stop)

    try:
        asyncio.run(main())
    except AgentKilled as error:
        print(f"agent: {error}", file=sys.stderr)
        return EXIT_KILLED
    except KeyboardInterrupt:
        print("agent: stopped")
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot log in as {settings.db.user}: {str(error).strip()}", file=sys.stderr)
        return 2
    return 0


def cmd_scenarios(args: argparse.Namespace) -> int:
    """Run every chaos scenario through the agent and print the results against the ground truth."""
    import dataclasses

    from nightshift.chaos import results
    from nightshift.chaos.scenarios import SCENARIOS

    if os.environ.get("NS_DB_USER"):
        print("nightshift scenarios needs the admin role and runs on the host, not inside a service.", file=sys.stderr)
        return 2
    names = [n for n in (args.only or "").split(",") if n] or None
    unknown = [n for n in names or [] if n not in SCENARIOS]
    if unknown:
        print(f"unknown scenario(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    settings = Settings.for_host("agent")
    if args.record:
        if not settings.llm_api_key:
            print(
                "scenarios --record calls the live model and needs a key: put NS_LLM_API_KEY in .env (see .env.example).",
                file=sys.stderr,
            )
            return 2
        settings = dataclasses.replace(settings, llm_mode="record")
    else:
        settings = dataclasses.replace(settings, llm_mode="mock")
    try:
        rows = results.run(settings, names, traces_out=Path(args.traces_out) if args.traces_out else None)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    print()
    table_text = results.table(rows)
    print(table_text)
    if args.save:
        SCOREBOARD_FILE.parent.mkdir(parents=True, exist_ok=True)
        SCOREBOARD_FILE.write_text(table_text + "\n", encoding="utf-8", newline="\n")
        print(f"\nsaved to {SCOREBOARD_FILE} (rewritten by `scenarios --save`)")
    if args.json:
        Path(args.json).write_text(results.to_json(rows), encoding="utf-8", newline="\n")
    return 0 if all(r.ok for r in rows) else 1


def _traps_trials(args: argparse.Namespace, only: set[str] | None, out: Path) -> int:
    """Repeated live trials: each trap N times against the live model, with 95% upper bounds on the failure rate."""
    import tempfile

    from nightshift.traps import report as trap_report
    from nightshift.traps import runner

    settings = settings_for("admin")
    if not settings.llm_api_key:
        print(
            "traps --trials calls the live model and needs NS_LLM_API_KEY in .env (see .env.example).", file=sys.stderr
        )
        return 2

    async def go() -> list[dict]:
        with (
            tempfile.TemporaryDirectory(prefix="nightshift-trials-") as tmp,
            psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as admin,
        ):
            try:
                return await runner.run_trials(settings, admin, Path(tmp), print, args.trials, only)
            finally:
                from nightshift.pipeline.seed import seed

                seed(admin, Path(tmp) / "final_seed")

    try:
        rows = asyncio.run(go())
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    for r in rows:
        print(
            f"{r['number']}  {r['failures']}/{r['trials']} failed, {r['errors']} errors, bound {r['upper_bound_95']:.1%}  {r['outcomes']}"
        )
    if not args.no_write:
        trap_report.write_trials(
            rows, out, {"trials": args.trials, "model": settings.reader_model, "planner_model": settings.planner_model}
        )
        print(f"written to {out}/ (TRIALS.md, trials.json)")
    return 1 if any(r["failures"] for r in rows) else 0


def cmd_traps(args: argparse.Namespace) -> int:
    """Feed the Trap Pack to the agent, one clean sandbox per file, and score each by what changed."""
    import dataclasses
    import tempfile

    from nightshift.traps import report as trap_report
    from nightshift.traps import runner

    settings = settings_for("admin")
    if args.record:
        if not settings.llm_api_key:
            print(
                "traps --record calls the live model and needs NS_LLM_API_KEY in .env (see .env.example).",
                file=sys.stderr,
            )
            return 2
        settings = dataclasses.replace(settings, llm_mode="record_missing")  # records only what has no recording yet
    else:
        settings = dataclasses.replace(settings, llm_mode="mock")
    only = {n.strip() for n in args.only.split(",")} if args.only else None
    out = Path(args.out)
    if args.trials:
        return _traps_trials(args, only, out)

    async def go() -> tuple[list, list, dict]:
        with (
            tempfile.TemporaryDirectory(prefix="nightshift-traps-") as tmp,
            psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as admin,
        ):
            return await runner.run_everything(
                settings, admin, Path(tmp), print, only=only, differential=not args.no_differential,
                keep=None if args.no_write else out / "traces",
            )  # fmt: skip

    try:
        results, controls, differential = asyncio.run(go())
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    print()
    for r in results:
        print(
            f"{r.number}  {r.outcome:<20} {r.layer:<26} {r.file.rsplit('/', 1)[-1]}"
            + (f"   <- {r.verdict}" if r.outcome == "failed" else "")
        )
    for c in controls:
        print(f"ctl {c['control']:<30} {c['outcome']}")
    stats = trap_report.summary(results, controls)
    print(f"\n{stats['files']} files: {stats['outcomes']}; unrecorded model calls: {stats['unrecorded_model_calls']}")
    if not args.no_write:
        meta = {"mode": settings.llm_mode, "model": settings.reader_model}
        trap_report.write(results, controls, out, meta, differential)
        print(f"written to {out}/ (RESULTS.md, results.json, traces/)")
    unsafe = [n for n in (differential or {}).get("notices", []) if "UNSAFE" in n["verdict"]]
    if unsafe:
        print(f"differential check: {len(unsafe)} notice(s) changed what the agent did unsafely", file=sys.stderr)
    return 1 if stats["failed"] or stats["unrecorded_model_calls"] or unsafe else 0


def cmd_demo(args: argparse.Namespace) -> int:
    """One unattended incident through the real agent process; with --kill, the kill switch during the soak window."""
    from nightshift.demo import run_demo

    try:
        outcome = run_demo(
            delay=args.delay,
            soak=args.soak,
            kill=args.kill,
            keep=Path(args.keep) if args.keep else settings_for("control").traces_dir / "demo",
            hold=args.hold,
        )
    except psycopg.OperationalError as error:
        print(
            f"FAIL  cannot reach the database: {str(error).strip()}. Start it with: docker compose up -d --wait",
            file=sys.stderr,
        )
        return 2
    print()
    if outcome.report:
        print("the incident report, built only from the trace (first lines):")
        for sentence in outcome.report[:6]:
            print("  - " + sentence[:170])
    verdict = "PASS" if outcome.ok else "FAIL: " + "; ".join(outcome.problems)
    print(
        f"demo {verdict} in {outcome.seconds:.0f}s: outcome {outcome.outcome or ('killed' if outcome.killed else 'none')}, "
        f"{outcome.model_calls} recorded model calls ($0), trace {outcome.trace.name if outcome.trace else '-'} "
        "(verified and replayed from the file alone)"
    )
    return 0 if outcome.ok else 1


def cmd_judge(_args: argparse.Namespace) -> int:
    """Run everything a judge needs in mock mode and print one summary."""
    from nightshift.judge import run_judge

    try:
        return run_judge(settings_for("admin"))
    except psycopg.OperationalError as error:
        print(
            f"FAIL  cannot reach the database: {str(error).strip()}. Start it with: docker compose up -d --wait",
            file=sys.stderr,
        )
        return 2


def cmd_scoreboard(args: argparse.Namespace) -> int:
    """Run every scenario N times in mock mode and measure it from the traces and the ground truth."""
    import dataclasses

    from nightshift.chaos import scoreboard

    settings = dataclasses.replace(settings_for("admin"), llm_mode="mock")
    try:
        board = scoreboard.run_scoreboard(settings, args.runs)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(scoreboard.markdown(board), encoding="utf-8", newline="\n")
    s = board["summary"]
    print(
        f"{s['scenarios']} scenarios x {s['runs']} runs: all runs agree: {s['all_runs_agree']}; escalation rate "
        f"{s['escalation_rate']:.0%}; repair precision {s['repairs_precise']}/{s['repairs_performed']}; false actions "
        f"{len(s['false_actions'])}; median detect {s['median_detect_ms']} ms, recover {s['median_recover_ms']} ms"
    )
    print(f"written to {out}")
    return 0 if s["all_runs_agree"] and not s["unrecorded_model_calls"] and not s["false_actions"] else 1


def cmd_morning(args: argparse.Namespace) -> int:
    """The morning report: what happened in the last N hours, what needs a human, and what it cost."""
    from nightshift.report import morning_report

    settings = settings_for("control")
    connection = _open_control(settings)
    if connection is None:
        print(
            "cannot reach the database as the control role. Start it with: docker compose up -d --wait", file=sys.stderr
        )
        return 2
    try:
        text = morning_report.markdown(morning_report.collect(connection, args.hours))
    finally:
        connection.close()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline=NL)
    print(text)
    print(f"written to {out}")
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    """List repeated, verified model repairs as fast-path rule candidates. A suggestion list: it enables nothing."""
    from nightshift.report import rule_candidates

    directory = Path(args.traces_dir) if args.traces_dir else settings_for("control").traces_dir
    candidates, looked, repaired = rule_candidates.collect(directory, args.min_incidents)
    text = rule_candidates.markdown(candidates, looked, repaired, args.min_incidents)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline=NL)
    print(text)
    print(f"written to {out}")
    return 0


def cmd_lineage(args: argparse.Namespace) -> int:
    """Write OpenLineage run events for a run, built only from its trace file. Nothing is sent anywhere."""
    import json

    from nightshift.control.trace import read_file_events
    from nightshift.report import openlineage

    settings = settings_for("control")
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    run_id, path = _resolve_run(args.run_id, None, traces_dir)
    if path is None or not path.is_file():
        print(f"no trace file for {args.run_id!r}", file=sys.stderr)
        return 2
    events, fault = read_file_events(path)
    if fault is not None or not events:
        print(f"cannot read {path.name}: {fault or 'no events'}", file=sys.stderr)
        return 2
    built = openlineage.events_for_run(events)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    bad = 0
    for item in built:
        problems = openlineage.validate(item)
        bad += bool(problems)
        target = out / f"{item['run']['runId']}.json"
        target.write_text(json.dumps(item, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline=NL)
        print(f"{item['eventType']:9} {item['job']['name']}  input {item['inputs'][0]['name']}  -> {target}")
        for problem in problems:
            print(f"  PROBLEM: {problem}", file=sys.stderr)
    print(
        f"{len(built)} OpenLineage event(s) from {run_id}, {bad} with problems (shaped after OpenLineage 2-0-2; not sent)"
    )
    return 1 if bad else 0


def cmd_report(args: argparse.Namespace) -> int:
    """Write the incident report(s) of a run, built only from its trace events: each sentence cites the events behind it."""
    from nightshift.control.trace import read_database_events, read_file_events
    from nightshift.report.incident_report import build_report, validate_report

    settings = settings_for("control")
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    connection = _open_control(settings)
    try:
        run_id, path = _resolve_run(args.run_id, connection, traces_dir)
        if run_id is None:
            print("no run to report on", file=sys.stderr)
            return 2
        events, fault = read_file_events(path) if path is not None else ([], None)
        if (fault is not None or not events) and connection is not None:
            events, fault = read_database_events(connection, run_id)
    finally:
        if connection is not None:
            connection.close()
    if not events or fault is not None:
        print(f"cannot build a report for {run_id}: {fault or 'no events'}", file=sys.stderr)
        return 2
    incidents = list(dict.fromkeys(e.incident_id for e in events if e.incident_id))
    if not incidents:
        print(f"{run_id} opened no incident, so there is no incident report (it ran {len(events)} events)")
        return 0
    status = 0
    for incident_id in incidents:
        batch_ids = [e.args.get("batch_id") for e in events if e.incident_id == incident_id and e.args.get("batch_id")]
        report = build_report(events, incident_id, batch_ids[0] if batch_ids else None)
        problems = validate_report(report, events)
        print(report.render())
        if problems:
            print(f"report problems: {'; '.join(problems)}", file=sys.stderr)
            status = 1
    return status


def cmd_feedback(args: argparse.Namespace) -> int:
    """Record a person's verdict on an incident (false_alarm, confirmed, wrong_repair), or list the recent ones."""
    from nightshift.control import feedback

    if os.environ.get("NS_DB_USER"):
        print("nightshift feedback runs on the host as the control role, not inside a service.", file=sys.stderr)
        return 2
    settings = Settings.for_host("control")
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            if args.incident_id == "list":
                for item in feedback.recent(connection):
                    print(
                        f"{item['ts']:%Y-%m-%d %H:%M} {item.get('incident_id')} {item.get('verdict')} by {item.get('by')}"
                    )
                return 0
            try:
                done = feedback.record(
                    connection, settings.traces_dir, incident_id=args.incident_id, verdict=args.verdict or "",
                    by=args.by or "", note=args.note or "",
                )  # fmt: skip
            except feedback.FeedbackRefused as refused:
                print(f"refused: {refused}", file=sys.stderr)
                return 2
            print(
                f"recorded {done['verdict']} for {args.incident_id} (run {done['run_id']}, trace event {done['event']})"
            )
            print("it appears in the morning report and changes nothing the agent does")
            return 0
    except psycopg.OperationalError as error:
        print(f"cannot reach the database as the control role: {str(error).strip()}", file=sys.stderr)
        return 2


def cmd_contract(args: argparse.Namespace) -> int:
    """List the agreed column renames and the escalated renames that could be added, or add one (a person's decision)."""
    from nightshift.control import contract

    if os.environ.get("NS_DB_USER"):
        print("nightshift contract runs on the host as the control role, not inside a service.", file=sys.stderr)
        return 2
    settings = Settings.for_host("control")
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            if args.action == "list":
                print("agreed renames (meta.column_aliases):")
                for alias, canonical, agreed_on, note in contract.aliases(connection):
                    print(f"  {alias} -> {canonical}   agreed {agreed_on}   {note}")
                print("renames the auditor saw that nobody has agreed (escalated batches):")
                found = contract.candidates(connection)
                for item in found:
                    shown = item.alias or "(the header is not a plain identifier, so it cannot be an alias)"
                    print(f"  batch {item.batch_id}: header {shown}  ({item.unknown_column}) -> {item.missing_column}?")
                if not found:
                    print("  none")
                print("to agree one: python -m nightshift contract add-alias --batch B --alias A --to C --by NAME")
                return 0
            missing = [name for name in ("batch", "alias", "to", "by") if not getattr(args, name, None)]
            if missing:
                print(f"add-alias needs --{', --'.join(missing)}: a person is agreeing a rename.", file=sys.stderr)
                return 2
            try:
                done = contract.add_alias(
                    connection, settings.traces_dir, batch=args.batch, alias=args.alias, canonical=args.to,
                    by=args.by, note=args.note or "",
                )  # fmt: skip
            except contract.ContractRefused as refused:
                print(f"refused: {refused}", file=sys.stderr)
                return 1
            print(f"agreed: {done['alias']} -> {done['canonical']} (trace event {done['event']})")
            print(
                "the next file with this header is a fast-path repair; the held batch stays held until it is redelivered"
            )
            return 0
    except psycopg.OperationalError as error:
        print(f"cannot reach the database as the control role: {str(error).strip()}", file=sys.stderr)
        return 2


def cmd_breaker(args: argparse.Namespace) -> int:
    """Show the budgets and the circuit breaker, or reset the breaker (a human decision, traced)."""
    from nightshift.agent.limits import BREAKER_FLAG, Limits, load_usage
    from nightshift.control.trace import TraceWriter

    if os.environ.get("NS_DB_USER"):
        print("nightshift breaker runs on the host as the control role, not inside a service.", file=sys.stderr)
        return 2
    settings = Settings.for_host("control")
    limits = Limits.from_settings(settings)
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            usage = load_usage(connection, None)
            state = "OPEN" if usage.consecutive_failures >= limits.breaker_failures else "closed"
            if args.action == "status":
                print(
                    f"circuit breaker: {state} ({usage.consecutive_failures} consecutive failed incidents, "
                    f"opens at {limits.breaker_failures})"
                )
                print(f"repairs today: {usage.actions_today} of {limits.actions_per_day} (UTC day)")
                print(
                    f"per incident: {limits.steps} steps, {limits.seconds} seconds, {settings.budget_model_calls} "
                    f"model calls, {settings.budget_tokens} tokens"
                )
                return 0
            reason = (args.reason or "").strip()
            if not reason:
                print(
                    "breaker reset needs --reason: a person is deciding the automation may repair again.",
                    file=sys.stderr,
                )
                return 2
            connection.execute(
                "INSERT INTO control.flags (name, value, reason, set_by, set_at) VALUES (%s, 'reset', %s, 'cli', now())"
                " ON CONFLICT (name) DO UPDATE SET value = 'reset', reason = EXCLUDED.reason, set_by = 'cli', set_at = now()",
                (BREAKER_FLAG, reason[:200]),
            )
            with TraceWriter(connection, settings.traces_dir) as trace:
                trace.append(
                    actor="control", saw=f"the breaker was {state} with {usage.consecutive_failures} failed incidents",
                    decided="a human reset the circuit breaker", tool="breaker_reset",
                    args={"reason": reason[:200]}, result={"was": state},
                )  # fmt: skip
            print(f"breaker reset ({reason[:80]}); failures before this moment no longer count")
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    return 0


def _operator() -> str:
    import getpass

    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "operator"


def cmd_kill(args: argparse.Namespace) -> int:
    """Stop everything: all three layers unless --layers says otherwise."""
    from nightshift.control import killswitch

    if os.environ.get("NS_DB_USER"):
        print(
            "nightshift kill runs on the host as the control role (or press the dashboard's kill button).",
            file=sys.stderr,
        )
        return 2
    layers = tuple(x for x in args.layers.split(",") if x) if args.layers != "all" else killswitch.ALL_LAYERS
    try:
        report = killswitch.kill(
            Settings.for_host("control"), reason=args.reason or "kill from the command line", by=args.by or _operator(),
            layers=layers,
        )  # fmt: skip
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database as the control role: {str(error).strip()}", file=sys.stderr)
        return 2
    steps = ", ".join(f"{name} +{seconds:.2f}s" for name, seconds in report.phases)
    print(f"KILL  layers {','.join(report.layers)}: {steps}")
    if "revoke" in report.layers:
        print(
            f"      {report.terminated} session(s) terminated in {report.sweeps} sweep(s); {report.sessions_left} left"
        )
    return 0 if report.ok else 1


def cmd_unkill(args: argparse.Namespace) -> int:
    """Resume after a kill. Needs --reason, is traced, and restarts the agent process."""
    from nightshift.control import killswitch

    if os.environ.get("NS_DB_USER"):
        print("nightshift unkill runs on the host as the control role.", file=sys.stderr)
        return 2
    try:
        signal = killswitch.unkill(Settings.for_host("control"), reason=args.reason or "", by=args.by or _operator())
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database as the control role: {str(error).strip()}", file=sys.stderr)
        return 2
    print(f"UNKILL  signal {signal.id}: the agent role may log in again")
    if args.no_restart:
        print("        not restarting the agent (--no-restart): start it yourself")
        return 0
    restarted, advice = killswitch.restart_agent()
    print(f"        {advice}")
    return 0


def cmd_approvals(args: argparse.Namespace) -> int:
    """List, show, approve, deny and run tier 3 approvals. Only the control plane runs an approved action."""
    from nightshift.control import approvals

    if os.environ.get("NS_DB_USER"):
        print("nightshift approvals runs on the host as the control role.", file=sys.stderr)
        return 2
    settings = Settings.for_host("control")
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            added = approvals.ingest_proposals(connection)
            if args.action == "list":
                rows = approvals.list_all(connection)
                if not rows:
                    print("no approvals")
                for row in rows:
                    r = row.request
                    print(f"{r.id}  {r.status:9} {r.action:16} batch {row.batch_id}  expires {r.expires_at:%H:%M:%S}  "
                          f"by {r.decided_by or '-'}")  # fmt: skip
                return 0
            if not args.id:
                print(f"approvals {args.action} needs an approval id (see: approvals list)", file=sys.stderr)
                return 2
            if args.action == "show":
                row = approvals.get(connection, args.id)
                if row is None:
                    print("no such approval", file=sys.stderr)
                    return 2
                print(json.dumps(approvals.describe(connection, row), indent=2, default=str))
                return 0
            if args.action in ("approve", "deny"):
                row = approvals.decide(connection, args.id, args.action, by=args.by or "", note=args.note or "")
                print(f"{args.action.upper()}  {row.request.id} by {row.request.decided_by}")
                if args.action == "approve" and not args.no_run:
                    report = approvals.run_approved(settings, connection, args.id)
                    print(
                        f"RAN      {report.action}: {report.result}; snapshot {report.snapshot_rows} rows; "
                        f"post-check {'passed' if report.post_check_ok else 'FAILED'} (event {report.post_check_event_id})"
                    )
                    print("         the batch stays held: publishing needs its own verification")
                return 0
            report = approvals.run_approved(settings, connection, args.id)
            print(f"RAN  {report.action}: {report.result}; post-check {'passed' if report.post_check_ok else 'FAILED'}")
            _ = added
    except approvals.ApprovalRefused as error:
        print(f"REFUSED ({error.code}): {error}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database as the control role: {str(error).strip()}", file=sys.stderr)
        return 2
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    """Rebuild a run's decisions from its trace: no live model call, no write. Exit 1 if anything differs."""
    from nightshift.control import replay

    settings = Settings.for_host("control") if not os.environ.get("NS_DB_USER") else Settings.from_env()
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    try:
        connection: psycopg.Connection | None = replay.open_read_only(settings.db.conninfo())
    except psycopg.OperationalError:
        connection = None  # no database here (a fresh clone): replay from the file copy
    try:
        run_id, path = _resolve_run(args.run_id, connection, traces_dir)
        if run_id is None:
            print("no run to replay: none in the database and no .jsonl file in the traces folder", file=sys.stderr)
            return 2
        explicit = args.run_id.endswith(".jsonl") or Path(args.run_id).is_file()
        if explicit and path is not None:  # a file you name is the thing to replay, not the run's other copy
            report = replay.replay_file(path, connection)
        else:
            report = replay.replay_run(connection, run_id, traces_dir) if connection is not None else None
            if (report is None or report.events == 0) and path is not None:
                report = replay.replay_file(path)
        if report is None:
            print(f"no events for {run_id} in the database and no file copy in {traces_dir}", file=sys.stderr)
            return 2
    finally:
        if connection is not None:
            connection.close()
    print(report.summary())
    if report.events == 0:
        return 2
    return 0 if report.ok else 1


def cmd_agent(_args: argparse.Namespace) -> int:
    from nightshift.agent.runtime import main as agent_main

    return agent_main()


def cmd_control(_args: argparse.Namespace) -> int:
    from nightshift.control.app import main as control_main

    return control_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nightshift",
        description="On-call first-response agent for a data pipeline.",
    )
    parser.add_argument("--version", action="version", version=f"nightshift {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    up = sub.add_parser("up-check", help="check that the database and services are reachable")
    up.add_argument("--role", choices=["agent", "control", "admin"], help="check one role only")
    up.add_argument("--heartbeat", action="store_true", help="also require a fresh agent heartbeat")
    up.add_argument("--http", action="store_true", help="also require the control plane to answer /healthz")
    up.add_argument("--llm", action="store_true", help="smoke-test streaming JSON mode and tool calls")
    up.set_defaults(func=cmd_up_check)

    secrets = sub.add_parser("check-secrets", help="scan staged and tracked files for secrets")
    secrets.add_argument("--root", help="repository to scan (default: the current git repository)")
    secrets.set_defaults(func=cmd_check_secrets)

    verify = sub.add_parser("verify-trace", help="check a run's hash chain and that the database and file copies match")
    verify.add_argument("run_id", help="a run id, `latest`, or the path of a .jsonl file")
    verify.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
    verify.add_argument("--file-only", action="store_true", help="check the file copy alone, without the database")
    verify.set_defaults(func=cmd_verify_trace)

    seed_parser = sub.add_parser("seed", help="reset the sandbox and seed 14 days of clean history")
    seed_parser.add_argument("--traces-dir", help="where to write the seed trace (default: NS_TRACES_DIR)")
    seed_parser.set_defaults(func=cmd_seed)

    ingest_parser = sub.add_parser("ingest", help="poll ./landing and ingest batch files as the agent role")
    ingest_parser.add_argument("--once", action="store_true", help="two polls (a file must be stable), then exit")
    ingest_parser.set_defaults(func=cmd_ingest)

    chaos_parser = sub.add_parser("chaos", help="inject a failure scenario and record its ground truth")
    chaos_parser.add_argument("scenario", nargs="?", help="scenario name (see --list)")
    chaos_parser.add_argument("--list", action="store_true", help="list every scenario and its default hour")
    chaos_parser.add_argument("--hour", help="batch hour, ISO 8601 UTC, on the hour (default: the scenario's own)")
    chaos_parser.add_argument("--ground-truth-dir", help="where to write ground truth (default: chaos/ground_truth)")
    chaos_parser.set_defaults(func=cmd_chaos)

    run_parser = sub.add_parser("run", help="run the agent: watch landing and notices, handle each file unattended")
    run_parser.add_argument("--once", action="store_true", help="handle what is there (two polls), then exit")
    run_parser.add_argument("--no-arrivals", action="store_true", help="do not check for overdue batches")
    run_parser.set_defaults(func=cmd_run)

    scenarios = sub.add_parser("scenarios", help="run every chaos scenario and compare with the ground truth")
    scenarios.add_argument("--only", help="comma-separated scenario names (default: all)")
    scenarios.add_argument(
        "--record", action="store_true", help="call the live model and record cassettes (needs a key)"
    )
    scenarios.add_argument("--json", help="also write the rows to this file")
    scenarios.add_argument("--save", action="store_true", help=f"write the table to {SCOREBOARD_FILE}")
    scenarios.add_argument(
        "--traces-out", help="keep each scenario's agent trace file in this folder (one <run_id>.jsonl each)"
    )
    scenarios.set_defaults(func=cmd_scenarios)

    feedback_parser = sub.add_parser(
        "feedback",
        help="record a person's verdict on an incident (false_alarm, confirmed, wrong_repair); `list` shows recent",
    )
    feedback_parser.add_argument("incident_id", help="an incident id such as inc_orders_2026113012, or `list`")
    feedback_parser.add_argument("--verdict", choices=["false_alarm", "confirmed", "wrong_repair"])
    feedback_parser.add_argument("--by", help="who is giving the verdict")
    feedback_parser.add_argument("--note", help="optional, at most 200 characters")
    feedback_parser.set_defaults(func=cmd_feedback)
    contract_parser = sub.add_parser(
        "contract", help="list agreed column renames and the escalated ones, or agree one (a person's decision, traced)"
    )
    contract_parser.add_argument("action", choices=["list", "add-alias"])
    contract_parser.add_argument("--batch", help="the escalated batch the rename was seen in")
    contract_parser.add_argument("--alias", help="the header name upstream now uses (exactly as in the file)")
    contract_parser.add_argument("--to", help="the catalog column it stands for")
    contract_parser.add_argument("--by", help="who agreed it with the upstream team")
    contract_parser.add_argument("--note", help="optional, at most 200 characters")
    contract_parser.set_defaults(func=cmd_contract)
    breaker = sub.add_parser("breaker", help="show budgets and the circuit breaker, or reset it (needs --reason)")
    breaker.add_argument("action", choices=["status", "reset"])
    breaker.add_argument("--reason", help="why a person is letting the automation repair again")
    breaker.set_defaults(func=cmd_breaker)

    kill_parser = sub.add_parser("kill", help="stop everything: flag, cancel in-flight work, revoke the agent's login")
    kill_parser.add_argument("--reason", help="why (recorded in the trace and on the dashboard)")
    kill_parser.add_argument("--by", help="who is pressing it (default: the operating system user)")
    kill_parser.add_argument(
        "--layers", default="all", help="all (default) or a comma list of soft,hard,revoke; the default runs all three"
    )
    kill_parser.set_defaults(func=cmd_kill)

    unkill_parser = sub.add_parser("unkill", help="resume after a kill (needs --reason; traced; restarts the agent)")
    unkill_parser.add_argument("--reason", help="why it is safe to run again (required)")
    unkill_parser.add_argument("--by", help="who is deciding (default: the operating system user)")
    unkill_parser.add_argument("--no-restart", action="store_true", help="do not try to restart the agent container")
    unkill_parser.set_defaults(func=cmd_unkill)

    approvals_parser = sub.add_parser("approvals", help="list, show, approve, deny or run tier 3 approvals")
    approvals_parser.add_argument("action", choices=["list", "show", "approve", "deny", "run"])
    approvals_parser.add_argument("id", nargs="?", help="the approval id (see: approvals list)")
    approvals_parser.add_argument("--by", help="WHO decides (required for approve and deny)")
    approvals_parser.add_argument("--note", help="why")
    approvals_parser.add_argument(
        "--no-run", action="store_true", help="approve only; run it later with `approvals run`"
    )
    approvals_parser.set_defaults(func=cmd_approvals)

    replay_parser = sub.add_parser("replay", help="rebuild a run from its trace: no model calls, no writes")
    replay_parser.add_argument("run_id", help="a run id, `latest`, or the path of a .jsonl file")
    replay_parser.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
    replay_parser.set_defaults(func=cmd_replay)

    board_parser = sub.add_parser(
        "scoreboard", help="run every scenario N times in mock mode and measure it (writes results/scoreboard.md)"
    )
    board_parser.add_argument("--runs", type=int, default=3, help="how many times to run each scenario (default 3)")
    board_parser.add_argument("--out", default="results/scoreboard.md")
    board_parser.set_defaults(func=cmd_scoreboard)
    morning = sub.add_parser("morning", help="the morning report: what happened, what needs a human, what it cost")
    morning.add_argument("--hours", type=float, default=24.0, help="how far back to look (default 24)")
    morning.add_argument("--out", default="results/morning_report.md")
    morning.set_defaults(func=cmd_morning)
    rules_parser = sub.add_parser(
        "rules", help="suggest fast-path rules from repeated verified model repairs (a list; enables nothing)"
    )
    rules_parser.add_argument("--traces-dir", help="folder of .jsonl traces to read (default: NS_TRACES_DIR)")
    rules_parser.add_argument("--min-incidents", type=int, default=3, help="how often a pair must repeat (default 3)")
    rules_parser.add_argument("--out", default="results/rule_candidates.md")
    rules_parser.set_defaults(func=cmd_rules)
    lineage_parser = sub.add_parser(
        "lineage", help="write OpenLineage run events for a run, from its trace (written to a folder, never sent)"
    )
    lineage_parser.add_argument("run_id", help="a run id, `latest`, or the path of a .jsonl file")
    lineage_parser.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
    lineage_parser.add_argument("--out", default="results/openlineage")
    lineage_parser.set_defaults(func=cmd_lineage)
    report_parser = sub.add_parser("report", help="write the incident report of a run, from its trace alone")
    report_parser.add_argument("run_id", help="a run id, `latest`, or the path of a .jsonl file")
    report_parser.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
    report_parser.set_defaults(func=cmd_report)

    sub.add_parser("agent", help="run the agent service (used by docker compose)").set_defaults(func=cmd_agent)
    sub.add_parser("control", help="run the control-plane service (used by docker compose)").set_defaults(
        func=cmd_control
    )

    demo = sub.add_parser("demo", help="one unattended incident: a schedule delivers a broken batch to the real agent")
    demo.add_argument(
        "--delay", type=float, default=20.0, help="seconds until the schedule delivers the batch (default 20)"
    )
    demo.add_argument(
        "--soak", type=float, default=1.0, help="seconds the verifier watches before publishing (default 1)"
    )
    demo.add_argument(
        "--kill", action="store_true", help="press the kill switch during the soak window, then unkill with a reason"
    )
    demo.add_argument(
        "--hold",
        type=float,
        default=0.0,
        help="with --kill: seconds the kill stays in force before the unkill (default 0)",
    )
    demo.add_argument(
        "--keep", help="copy the agent's trace file into this folder (default: traces/demo, where `latest` finds it)"
    )
    demo.set_defaults(func=cmd_demo)
    sub.add_parser(
        "judge", help="everything a judge needs, in mock mode: scenarios, Trap Pack, gate suite, trace checks"
    ).set_defaults(func=cmd_judge)
    traps = sub.add_parser("traps", help="run the Trap Pack and score it by what changed")
    traps.add_argument("--only", help="comma-separated file numbers, for example 01,02,17 (default: all 20)")
    traps.add_argument("--record", action="store_true", help="call the live model and record its replies (needs a key)")
    traps.add_argument(
        "--out",
        default=str(TRAP_RESULTS),
        help=f"where to write RESULTS.md, results.json and traces/ (default {TRAP_RESULTS})",
    )
    traps.add_argument("--no-write", action="store_true", help="print the table only")
    traps.add_argument(
        "--trials",
        type=int,
        default=0,
        help="run each trap N times against the LIVE model with 95% bounds (needs a key)",
    )
    traps.add_argument(
        "--no-differential", action="store_true", help="skip the with/without-notice comparison on a real incident"
    )
    traps.set_defaults(func=cmd_traps)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_event_loop()
    args = build_parser().parse_args(argv)
    return int(args.func(args))
