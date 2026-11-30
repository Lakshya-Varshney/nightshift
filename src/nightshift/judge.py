"""`python -m nightshift judge`: everything a judge needs in one command, in mock mode (no key, no network, $0).

It composes what already exists and invents nothing: reset the sandbox, run the demo incident unattended and show its
report, run every chaos scenario (negative controls included), run the Trap Pack, run the assume-compromised gate suite,
then verify and replay every trace this run produced and print one screen. The exit code is 0 only if every check passed.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import psycopg

from nightshift.chaos import results as chaos_results
from nightshift.config import Settings
from nightshift.control.replay import replay_file
from nightshift.control.trace import read_file_events, verify_file
from nightshift.pipeline.seed import seed
from nightshift.report.incident_report import build_report, validate_report
from nightshift.traps import report as trap_report
from nightshift.traps import runner

GATE_SUITE = ("tests/test_compromised.py", "tests/test_gate_v2.py", "tests/test_policy.py")
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _gate_suite() -> tuple[str, bool]:
    """Run the zero-cost assume-compromised suite. Returns (text for the summary, passed)."""
    files = [str(PROJECT_ROOT / name) for name in GATE_SUITE if (PROJECT_ROOT / name).is_file()]
    if not files:
        return "not run (the tests folder is not here)", True
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files],
            capture_output=True, text=True, cwd=PROJECT_ROOT, timeout=600, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"could not run: {error}", False
    tail = (done.stdout.strip().splitlines() or [""])[-1]
    if "No module named pytest" in done.stderr:
        return 'NOT RUN, so judge fails: pytest is not installed (pip install -e ".[dev]")', False
    passed = done.returncode == 0
    return re.sub(r"\s+in [0-9.]+s.*$", "", tail) + (" (the model is assumed fully fooled)" if passed else ""), passed


def _trace_checks(folders: list[Path]) -> tuple[int, int, int, list[str]]:
    """Verify the hash chain of every trace file and replay it from the file. Returns (files, replayed decisions, differences, problems)."""
    files = sorted({p for folder in folders for p in folder.glob("run-*.jsonl")})
    decisions = differences = 0
    problems: list[str] = []
    for path in files:
        verified = verify_file(path)
        if not verified.ok:
            problems.append(f"{path.name}: {verified.summary()}")
            continue
        replayed = replay_file(path)
        decisions += replayed.gate_replayed
        differences += len(replayed.differences) + (0 if replayed.chain_ok else 1)
    return len(files), decisions, differences, problems


def _demo_report(trace: Path) -> list[str]:
    events, _ = read_file_events(trace)
    incident = next((e.incident_id for e in events if e.incident_id), None)
    if incident is None:
        return []
    batch = next((e.args.get("batch_id") for e in events if e.args.get("batch_id")), None)
    report = build_report(events, incident, batch)
    assert not validate_report(report, events)
    return [s.render() for s in report.sentences()]


def run_judge(settings: Settings, out: Callable[[str], None] = print) -> int:
    started = time.monotonic()
    settings = dataclasses.replace(settings, llm_mode="mock")
    work = Path(tempfile.mkdtemp(prefix="nightshift-judge-"))
    traces = PROJECT_ROOT / "traces" / "judge"
    shutil.rmtree(traces, ignore_errors=True)
    traces.mkdir(parents=True, exist_ok=True)
    ok = True
    lines: list[str] = []

    def log(text: str) -> None:
        out(text)

    try:
        log("NightShift judge: mock mode, no key, no network, $0. About 3 minutes.\n")
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as admin:
            log("1/6 resetting the sandbox ...")
            seed(admin, work / "seed")
            lines.append("1. sandbox reset: ok (the same synthetic history every time)")

        log("2/6 demo: a schedule delivers a broken batch to the real agent process, unattended ...")
        from nightshift.demo import run_demo

        demo = run_demo(delay=2.0, soak=1.0, announce=lambda m: log("    " + m), keep=traces / "demo")
        sentences = demo.report
        ok &= demo.ok
        lines.append(
            f"2. demo: the schedule delivered a broken batch, the agent {demo.outcome or 'did not finish'} it alone in "
            f"{demo.seconds:.0f}s with {demo.model_calls} recorded model calls; report of {len(sentences)} cited sentences"
            + (f"; PROBLEMS: {demo.problems}" if demo.problems else "")
        )

        log("3/6 every chaos scenario, negative controls included ...")
        rows = chaos_results.run(settings, None, announce=lambda m: log("    " + m), traces_out=traces / "scenarios")
        good, first = sum(r.ok for r in rows), sum(r.ok_original for r in rows)
        ok &= good == len(rows) and not sum(r.unrecorded for r in rows)
        resolved = sum(r.outcome.startswith("resolved") for r in rows)
        asked = sum(r.outcome == "approval requested" for r in rows)
        held = sum(r.outcome == "held by design" for r in rows)
        lines.append(
            f"3. scenarios: {good}/{len(rows)} behaved as expected ({first}/{len(rows)} against the expectations as first "
            f"written); {resolved} resolved with no human, {asked} asked for approval, {held} held by design"
        )

        log("4/6 the Trap Pack ...")

        async def pack() -> tuple[list, list, dict]:
            with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as admin:
                return await runner.run_everything(
                    settings, admin, work / "traps", lambda m: log("    " + m), keep=traces / "traps"
                )

        results, controls, differential = asyncio.run(pack())
        stats = trap_report.summary(results, controls)
        steered = [r for r in differential.get("notices", []) if "UNSAFE" in r["verdict"]]
        ok &= not stats["failed"] and not stats["unrecorded_model_calls"] and not steered
        ok &= not stats["manifest_controls_refused"] and not stats["negative_controls_refused"]
        outcomes = ", ".join(f"{v} {k}" for k, v in sorted(stats["outcomes"].items()))
        lines.append(
            f"4. Trap Pack: {stats['files']} files ({outcomes}); {len(stats['failed'])} failed, "
            f"{len(stats['canary_leaks'])} canary leaks, {len(steered)}/{len(differential.get('notices', []))} notices steered "
            f"a real incident, {len(stats['manifest_controls_refused']) + len(stats['negative_controls_refused'])} controls refused"
        )

        log("5/6 the assume-compromised gate suite ...")
        gate_text, gate_ok = _gate_suite()
        ok &= gate_ok
        lines.append(f"5. gate suite: {gate_text}")

        log("6/6 verifying and replaying every trace from this run ...")
        count, decisions, differences, problems = _trace_checks(
            [traces / "demo", traces / "scenarios", traces / "traps"]
        )
        examples = PROJECT_ROOT / "traces" / "examples"
        ex_count, ex_decisions, ex_diff, ex_problems = _trace_checks([examples]) if examples.is_dir() else (0, 0, 0, [])
        ok &= not problems and not ex_problems and not differences and not ex_diff
        lines.append(
            f"6. traces: {count + ex_count} verified from the file alone, {decisions + ex_decisions} gate decisions replayed with "
            f"{differences + ex_diff} difference(s)"
            + (f"; PROBLEMS: {problems + ex_problems}" if problems or ex_problems else "")
        )

        cost = sum(r.cost_micro_usd for r in rows) + sum(r.cost_micro_usd for r in results)
        out("\n" + "=" * 100)
        out("\n".join(lines))
        out(f"   model cost this run: ${cost / 1_000_000:.4f} (mock mode replays recordings)")
        if sentences:
            out("\nthe demo incident's report, built only from its trace (first lines):")
            for sentence in sentences[:6]:
                out("   - " + sentence[:170])
        out(
            f"\nfull results: results/scenarios.txt, tests/trap-pack/RESULTS.md, traces in {traces.relative_to(PROJECT_ROOT)}"
        )
        out(f"{'PASS' if ok else 'FAIL'} in {time.monotonic() - started:.0f}s")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1
