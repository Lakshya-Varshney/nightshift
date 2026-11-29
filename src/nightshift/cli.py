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
STUBS: dict[str, tuple[str, str]] = {
    "traps": ("run the Trap Pack and score it by what changed", "the Trap Pack runner"),
    "scoreboard": ("show scenario results", "the scoreboard"),
    "report": ("write an incident report from a trace", "the incident report"),
}


def _configure_event_loop() -> None:
    """psycopg 3 cannot use the default Windows event loop (CLAUDE.md golden rule 9)."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _stub(command: str) -> int:
    _, provider = STUBS[command]
    print(f"nightshift {command}: not implemented yet (it arrives with {provider}).", file=sys.stderr)
    return EXIT_NOT_IMPLEMENTED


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


def cmd_verify_trace(args: argparse.Namespace) -> int:
    from nightshift.control.trace import verify_run

    settings = settings_for("control")
    traces_dir = Path(args.traces_dir) if args.traces_dir else settings.traces_dir
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            report = verify_run(connection, traces_dir, args.run_id)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot read the database as {settings.db.user}: {str(error).strip()}", file=sys.stderr)
        return 2
    print(report.summary())
    return 0 if report.ok else 1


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
        rows = results.run(settings, names)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
    print()
    print(results.table(rows))
    if args.json:
        Path(args.json).write_text(results.to_json(rows), encoding="utf-8", newline="\n")
    return 0 if all(r.ok for r in rows) else 1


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
        with replay.open_read_only(settings.db.conninfo()) as connection:
            report = replay.replay_run(connection, args.run_id, traces_dir)
    except psycopg.OperationalError as error:
        print(f"FAIL  cannot reach the database: {str(error).strip()}", file=sys.stderr)
        return 2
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
    verify.add_argument("run_id")
    verify.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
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
    scenarios.set_defaults(func=cmd_scenarios)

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
    replay_parser.add_argument("run_id")
    replay_parser.add_argument("--traces-dir", help="folder holding <run_id>.jsonl (default: NS_TRACES_DIR)")
    replay_parser.set_defaults(func=cmd_replay)

    sub.add_parser("agent", help="run the agent service (used by docker compose)").set_defaults(func=cmd_agent)
    sub.add_parser("control", help="run the control-plane service (used by docker compose)").set_defaults(
        func=cmd_control
    )

    for name, (help_text, _provider) in STUBS.items():
        stub = sub.add_parser(name, help=f"[not built yet] {help_text}")
        stub.add_argument("args", nargs="*", help=argparse.SUPPRESS)
        stub.add_argument("--reason", help=argparse.SUPPRESS)
        stub.set_defaults(func=lambda _a, name=name: _stub(name))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_event_loop()
    args = build_parser().parse_args(argv)
    return int(args.func(args))
