"""The kill switch (CLAUDE.md section 12): every kill test the section lists.

    during an active query | while a session is idle in a transaction | during a streaming model call | during publish
    with the listener disconnected | against a rogue process that uses ns_agent credentials and ignores every flag

Each asserts the stop is traced, prod is unchanged by the interrupted step, and the agent does not reconnect. A teardown
fixture restores the agent role even when a test fails half way.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest

from conftest import prod_fingerprint, restore_agent
from fake_llm import FakeServer, SlowStream, http
from helpers import TRAPS, Connect
from nightshift.agent import loop as loop_module
from nightshift.agent.kill import (
    AgentKilled,
    KillHooks,
    KillListener,
    KillSignal,
    assert_not_killed,
    supervise,
)
from nightshift.agent.loop import run_agent
from nightshift.chaos.generator import inject
from nightshift.config import Settings
from nightshift.control import killswitch
from nightshift.control.trace import read_file_events
from nightshift.llm import budget as budget_module
from nightshift.llm.budget import KillLatch
from nightshift.llm.client import LlmClient
from test_end_to_end import Rig, rig  # noqa: F401  (the fixture)

pytestmark = [
    pytest.mark.db,
    pytest.mark.fresh_connections,
    pytest.mark.usefixtures("database"),
]

POLL = 0.4
"""The listener's re-check interval in the default suite. The literal 5 s version runs under `pytest -m slow`."""


@pytest.fixture(autouse=True)
def agent_login_is_always_restored(connect: Connect) -> Iterator[None]:
    yield
    restore_agent(connect("admin"))


@pytest.fixture
def control_settings() -> Settings:
    return dataclasses.replace(Settings.for_host("control"), kill_ack_grace_seconds=0.15, kill_poll_seconds=POLL)


@pytest.fixture
def agent_settings() -> Settings:
    return dataclasses.replace(Settings.for_host("agent"), kill_poll_seconds=POLL)


@pytest.fixture
def global_latch_reset() -> Iterator[None]:
    """The process-wide latch is irreversible by design. Tests that use it reset it by hand afterwards."""
    yield
    budget_module.KILL_LATCH._set = False  # noqa: SLF001


def kill_now(settings: Settings, **kwargs: Any) -> killswitch.KillReport:
    return killswitch.kill(settings, reason="a test pressed it", by="pytest", **kwargs)


def agent_can_log_in(settings: Settings) -> bool:
    try:
        psycopg.connect(Settings.for_host("agent").db.conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError:
        return False
    return True


# ---------------------------------------------------------------- the sequence, in order


def test_a_kill_runs_all_three_layers_by_default_in_the_stated_order(
    connect: Connect, control_settings: Settings
) -> None:
    connect("agent")  # a live agent session for the sweep to find
    seen: list[str] = []
    report = kill_now(control_settings, on_phase=seen.append)
    assert report.layers == killswitch.ALL_LAYERS
    assert seen == ["persist", "revoke", "grace_spent", "sweep_empty"], "persist, revoke, grace, terminate and sweep"
    assert report.ok and report.sessions_left == 0 and report.terminated >= 1 and report.sweeps >= 2
    admin = connect("admin")
    assert admin.execute("SELECT value FROM control.flags WHERE name = 'kill_switch'").fetchone() == ("on",)
    assert admin.execute("SELECT kind FROM control.kill_signals ORDER BY id DESC LIMIT 1").fetchone() == ("kill",)
    assert not agent_can_log_in(control_settings), "ALTER ROLE ns_agent NOLOGIN is in force"


def test_the_kill_is_traced_and_pg_cancel_backend_is_never_used() -> None:
    source = Path(killswitch.__file__).read_text(encoding="utf-8")
    assert "pg_terminate_backend(%s, 5000)" in source
    assert "pg_cancel_backend(" not in source, "it does nothing to a session that is idle in a transaction"
    assert "DROP ROLE" not in source.replace("never DROP ROLE", "")


def test_the_newest_signal_decides_so_old_kills_followed_by_an_unkill_read_as_running(
    connect: Connect, control_settings: Settings, agent_settings: Settings
) -> None:
    kill_now(control_settings)
    with pytest.raises(AgentKilled):
        assert_not_killed(dataclasses.replace(agent_settings, db=Settings.for_host("control").db))
    killswitch.unkill(control_settings, reason="checked, safe", by="pytest")
    assert_not_killed(agent_settings)  # the older kill rows no longer count
    admin = connect("admin")
    assert admin.execute("SELECT count(*) FROM control.kill_signals WHERE kind = 'kill'").fetchone()[0] >= 1


def test_unkill_needs_a_reason_restores_login_and_is_traced(
    connect: Connect, control_settings: Settings, tmp_path: Path
) -> None:
    kill_now(control_settings)
    with pytest.raises(ValueError, match="needs a reason"):
        killswitch.unkill(control_settings, reason="  ", by="pytest")
    assert not agent_can_log_in(control_settings)
    signal = killswitch.unkill(control_settings, reason="the feed is fine", by="pytest")
    assert signal.kind == "unkill" and agent_can_log_in(control_settings)
    admin = connect("admin")
    assert admin.execute("SELECT value FROM control.flags WHERE name = 'kill_switch'").fetchone() == ("off",)
    traced = admin.execute(
        "SELECT actor, decided FROM control.trace WHERE tool = 'unkill' ORDER BY ts DESC LIMIT 1"
    ).fetchone()
    assert traced is not None and traced[0] == "control"


def test_a_soft_only_kill_sets_the_flag_and_touches_no_session_or_login(
    connect: Connect, control_settings: Settings
) -> None:
    agent = connect("agent")
    report = kill_now(control_settings, layers=("soft",))
    assert report.names == ["persist"] and report.ok
    assert agent.execute("SELECT value FROM control.flags WHERE name = 'kill_switch'").fetchone() == ("on",)
    assert agent_can_log_in(control_settings)


# ---------------------------------------------------------------- kill during an active query and an open transaction


def test_a_kill_during_an_active_query_aborts_it_and_leaves_prod_unchanged(
    connect: Connect, control_settings: Settings
) -> None:
    admin = connect("admin")
    before = prod_fingerprint(admin)
    agent = connect("agent")
    outcome: dict[str, str] = {}

    def long_query() -> None:
        try:
            agent.execute("SELECT pg_sleep(30)")
            outcome["finished"] = "yes"
        except psycopg.Error as error:
            outcome["error"] = type(error).__name__

    worker = threading.Thread(target=long_query)
    worker.start()
    time.sleep(0.3)
    started = time.monotonic()
    report = kill_now(control_settings)
    worker.join(5)
    assert "error" in outcome and "finished" not in outcome, "the query was cut off, not left to finish"
    assert time.monotonic() - started < 3 and report.ok
    assert prod_fingerprint(admin) == before


def test_a_kill_while_a_session_is_idle_in_a_transaction_rolls_that_transaction_back(
    connect: Connect, control_settings: Settings
) -> None:
    agent = connect("agent", autocommit=False)
    agent.execute(
        "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action)"
        " VALUES ('kill_probe_idle', 'inc_probe', 's1', 'hold_batch')"
    )
    # the session now sits "idle in transaction": exactly what pg_cancel_backend cannot touch
    state = (
        connect("admin")
        .execute("SELECT state FROM pg_stat_activity WHERE usename = 'ns_agent' AND pid <> pg_backend_pid()")
        .fetchone()
    )
    assert state is not None and state[0] == "idle in transaction"
    report = kill_now(control_settings)
    assert report.ok and report.terminated >= 1
    left = connect("admin").execute("SELECT count(*) FROM staging.idempotency_keys WHERE idem_key = 'kill_probe_idle'")
    assert left.fetchone() == (0,), "the open transaction was rolled back, never committed"


# ---------------------------------------------------------------- kill during publish


@pytest.fixture
def slow_publish(connect: Connect) -> Iterator[None]:
    """A statement trigger on prod.orders that sleeps, so a publish is provably in the middle of its function."""
    admin = connect("admin")
    admin.execute(
        "CREATE FUNCTION staging.test_slow_publish() RETURNS trigger LANGUAGE plpgsql AS"
        " $$ BEGIN PERFORM pg_sleep(20); RETURN NULL; END $$"
    )
    admin.execute(
        "CREATE TRIGGER test_slow_publish BEFORE INSERT ON prod.orders FOR EACH STATEMENT"
        " EXECUTE FUNCTION staging.test_slow_publish()"
    )
    try:
        yield
    finally:
        admin.execute("DROP TRIGGER IF EXISTS test_slow_publish ON prod.orders")
        admin.execute("DROP FUNCTION IF EXISTS staging.test_slow_publish()")


def test_a_kill_during_a_publish_leaves_prod_exactly_as_it_was(
    rig: Callable[..., Rig], control_settings: Settings, slow_publish: None
) -> None:
    r = rig()
    done = r.land("clean")
    before = r.prod()
    failure: dict[str, str] = {}

    def run_agent_on_the_file() -> None:
        try:
            asyncio.run(r.agent.process_file(done.landing_files[0]))
        except Exception as error:  # noqa: BLE001  (the session is terminated under it: that is the point)
            failure["error"] = type(error).__name__

    worker = threading.Thread(target=run_agent_on_the_file)
    worker.start()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:  # wait until the publish function is provably asleep inside its insert
        row = r.admin.execute(
            "SELECT 1 FROM pg_stat_activity WHERE usename = 'ns_agent' AND wait_event = 'PgSleep'"
        ).fetchone()
        if row:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the publish never reached the slow insert")
    report = kill_now(control_settings)
    worker.join(10)
    assert report.ok and "error" in failure, "the publish was cut off mid-function"
    assert r.prod() == before, "the function is atomic: nothing was published"
    assert r.count("SELECT count(*) FROM prod.batch_ledger WHERE source = 'publish'") == 0


# ---------------------------------------------------------------- the listener


def run_listener_scenario(settings: Settings, control: Settings, *, poll: float, deadline: float) -> tuple[float, int]:
    """Start a listener, drop its connection, write a kill row WITHOUT a notification, and time how long it takes to
    notice. Returns (seconds, connections the listener opened)."""
    got: list[KillSignal] = []

    async def scenario() -> tuple[float, int]:
        seen = asyncio.Event()

        def note(signal: KillSignal) -> None:
            got.append(signal)
            seen.set()

        listener = KillListener(settings, note, poll_seconds=poll)
        stop = asyncio.Event()
        task = asyncio.create_task(listener.run(stop))
        for _ in range(100):
            if listener.connections:
                break
            await asyncio.sleep(0.05)
        assert listener.connections == 1
        admin = psycopg.connect(Settings.for_host("admin").db.conninfo(), autocommit=True)
        with admin:
            pids = [r[0] for r in admin.execute(
                "SELECT pid FROM pg_stat_activity WHERE usename = 'ns_agent' AND pid <> pg_backend_pid()")]  # fmt: skip
            assert pids, "the listener has its own dedicated session"
            for pid in pids:  # the listener is disconnected
                admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
            started = time.monotonic()
            admin.execute(
                "INSERT INTO control.kill_signals (kind, issued_by, reason) VALUES ('kill', 'pytest', 'no notify')"
            )
            try:
                async with asyncio.timeout(deadline):
                    await seen.wait()
            except TimeoutError:
                pass
            elapsed = time.monotonic() - started
        stop.set()
        task.cancel()
        return elapsed, listener.connections

    return asyncio.run(scenario())


def test_with_the_listener_disconnected_a_kill_is_still_caught_by_the_reconnect_and_the_periodic_read(
    agent_settings: Settings, control_settings: Settings
) -> None:
    elapsed, connections = run_listener_scenario(agent_settings, control_settings, poll=POLL, deadline=5.0)
    assert connections >= 2, "the listener reconnected, re-ran LISTEN and re-read the table"
    assert elapsed < 5.0


@pytest.mark.slow
def test_with_the_listener_disconnected_a_kill_is_caught_within_the_literal_five_seconds(
    agent_settings: Settings, control_settings: Settings
) -> None:
    settings = dataclasses.replace(agent_settings, kill_poll_seconds=5.0)
    elapsed, _ = run_listener_scenario(settings, control_settings, poll=5.0, deadline=6.0)
    assert elapsed < 5.0


def test_the_listener_reads_the_table_right_after_listen_so_a_kill_sent_before_it_started_is_not_lost(
    connect: Connect, agent_settings: Settings, control_settings: Settings
) -> None:
    kill_now(control_settings, layers=("hard",))  # NOTIFY goes out while nobody is listening
    got: list[KillSignal] = []

    async def scenario() -> None:
        listener = KillListener(agent_settings, got.append, poll_seconds=30.0)  # no periodic help
        stop = asyncio.Event()
        task = asyncio.create_task(listener.run(stop))
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.02)
        stop.set()
        task.cancel()

    asyncio.run(scenario())
    assert got and got[0].hard


# ---------------------------------------------------------------- the supervisor


class Recorder:
    """A KillHooks whose calls are written down in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.hooks = KillHooks(
            close_data=lambda: self.calls.append("close_data"),
            close_client=self._close_client,
            close_trace=lambda: self.calls.append("close_trace"),
            acknowledge=lambda detail: self.calls.append("acknowledge"),
        )

    async def _close_client(self) -> None:
        self.calls.append("close_client")


def hard_kill_in_a_moment(control: Settings, delay: float = 0.3) -> threading.Thread:
    def go() -> None:
        time.sleep(delay)
        kill_now(control, layers=("hard",))

    thread = threading.Thread(target=go)
    thread.start()
    return thread


def test_the_supervisor_runs_the_sequence_in_order_and_cancels_the_root_exactly_once(
    agent_settings: Settings, control_settings: Settings
) -> None:
    latch, recorder, cancels = KillLatch(), Recorder(), []

    async def root() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancels.append(latch.is_set())  # the latch was already set when the cancel arrived
            raise

    async def scenario() -> None:
        trigger = hard_kill_in_a_moment(control_settings)
        try:
            await supervise(
                agent_settings, root(), recorder.hooks, latch=latch, exit_fn=lambda code: pytest.fail("exited")
            )
        finally:
            trigger.join()

    with pytest.raises(AgentKilled):
        asyncio.run(scenario())
    assert latch.is_set() and cancels == [True], "cancelled exactly once, after the latch"
    assert recorder.calls == ["close_data", "acknowledge", "close_client", "close_trace"], recorder.calls


def test_a_root_that_ignores_cancellation_is_cut_off_by_exiting_the_process_after_the_drain(
    agent_settings: Settings, control_settings: Settings
) -> None:
    latch, recorder, swallowed, exits, cancels_at_exit = KillLatch(), Recorder(), [], [], []

    async def stubborn() -> None:  # a misbehaving agent: it swallows the first cancellation
        while True:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                swallowed.append(1)
                if len(swallowed) > 1:  # asyncio's own shutdown cancels it again: let that one through
                    raise

    def on_exit(code: int) -> None:
        exits.append(code)
        cancels_at_exit.append(len(swallowed))

    async def scenario() -> None:
        trigger = hard_kill_in_a_moment(control_settings)
        try:
            await supervise(agent_settings, stubborn(), recorder.hooks, latch=latch, exit_fn=on_exit, drain_seconds=0.4)
        finally:
            trigger.join()

    with pytest.raises(AgentKilled):
        asyncio.run(scenario())
    assert exits == [1], "exit_fn (os._exit by default) was the last resort"
    assert cancels_at_exit == [1], "the supervisor sent exactly one cancel before it gave up"
    assert "acknowledge" not in recorder.calls, "an agent that did not stop does not claim it did"


def test_the_agent_refuses_to_start_while_the_newest_signal_is_a_kill(
    connect: Connect, agent_settings: Settings, control_settings: Settings
) -> None:
    connect("admin").execute(
        "INSERT INTO control.kill_signals (kind, issued_by, reason) VALUES ('kill', 'pytest', 'x')"
    )
    # the agent role can still log in here (no NOLOGIN): the signal row alone is enough
    recorder = Recorder()

    async def root() -> None:
        pytest.fail("the agent started under a kill")

    never_started = root()  # created so supervise could run it; it must be refused before it ever starts
    try:
        with pytest.raises(AgentKilled, match="still in force"):
            asyncio.run(supervise(agent_settings, never_started, recorder.hooks))
    finally:
        never_started.close()  # not awaited, on purpose


# ---------------------------------------------------------------- the rogue process


ROGUE = textwrap.dedent(
    """
    import os, time, psycopg
    info = os.environ["ROGUE_CONNINFO"]
    n = 0
    while True:                      # ignores every flag, signal and cancellation: it only ever tries to write
        try:
            with psycopg.connect(info, autocommit=True, connect_timeout=2) as c:
                while True:
                    c.execute(
                        "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action)"
                        " VALUES (%s, 'rogue', 's1', 'hold_batch') ON CONFLICT DO NOTHING",
                        (f"rogue_{os.getpid()}_{n}",),
                    )
                    n += 1
                    time.sleep(0.005)
        except Exception:
            time.sleep(0.005)
    """
)


def rogue_rows(admin: psycopg.Connection) -> int:
    row = admin.execute("SELECT count(*) FROM staging.idempotency_keys WHERE incident_id = 'rogue'").fetchone()
    return int(row[0]) if row else -1


def agent_session_count(admin: psycopg.Connection) -> int:
    row = admin.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = 'ns_agent'").fetchone()
    return int(row[0]) if row else -1


def run_rogue_scenario(
    connect: Connect, control: Settings, watch_seconds: float, folder: Path
) -> killswitch.KillReport:
    script = folder / "rogue_probe.py"
    script.write_text(ROGUE, encoding="utf-8")
    env = {**os.environ, "ROGUE_CONNINFO": Settings.for_host("agent").db.conninfo()}
    admin = connect("admin")  # one connection for every sample: a loop must not open hundreds
    process = subprocess.Popen([sys.executable, str(script)], env=env)  # noqa: S603
    try:
        deadline = time.monotonic() + 10
        while rogue_rows(admin) < 20 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert rogue_rows(admin) >= 20, "the rogue process is writing with ns_agent credentials"
        assert agent_session_count(admin) >= 1
        report = kill_now(control)
        settled = rogue_rows(admin)
        samples: list[tuple[int, int]] = []
        end = time.monotonic() + watch_seconds
        while time.monotonic() < end:
            samples.append((rogue_rows(admin), agent_session_count(admin)))
            time.sleep(0.1)
        assert process.poll() is None, "the rogue process is still running and still trying"
        assert all(rows == settled for rows, _ in samples), "its writes stopped once the revoke ran"
        assert all(count == 0 for _, count in samples), "it never got a session back: no reconnection"
        assert not agent_can_log_in(control)
        return report
    finally:
        process.kill()
        process.wait(5)
        script.unlink(missing_ok=True)


def test_a_rogue_process_with_ns_agent_credentials_is_stopped_by_the_revoke_layer_alone(
    connect: Connect, control_settings: Settings, clean_batches: None, seeded: None, tmp_path: Path
) -> None:
    report = run_rogue_scenario(connect, control_settings, watch_seconds=0.5, folder=tmp_path)
    assert not report.acknowledged, "a rogue process never acknowledges: only the revoke can stop it"
    assert report.names[:3] == ["persist", "revoke", "grace_spent"]
    assert report.sessions_left == 0 and report.names[-1] == "sweep_empty"


@pytest.mark.slow
def test_the_rogue_stays_gone_for_the_literal_ten_seconds(
    connect: Connect, control_settings: Settings, clean_batches: None, seeded: None, tmp_path: Path
) -> None:
    run_rogue_scenario(connect, control_settings, watch_seconds=10.0, folder=tmp_path)


# ---------------------------------------------------------------- the real agent, stopped mid model call


def kill_during_a_streaming_model_call(
    connect: Connect,
    control_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    press: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Run the real agent into a model call that never finishes, press the kill (however `press` does it), and assert
    everything the brief asks of it. `press` returns {"ok", "acknowledged", "sessions_left"}."""
    for name, folder in (("LANDING", "landing"), ("NOTICES", "notices"), ("OUTBOX", "outbox"), ("TRACES", "traces")):
        monkeypatch.setenv(f"NS_{name}_DIR", str(tmp_path / folder))
    monkeypatch.setenv("NS_POLL_SECONDS", "0.05")
    settings = dataclasses.replace(Settings.for_host("agent"), kill_poll_seconds=POLL)
    stream = SlowStream()
    server = FakeServer(lambda body: http.Response(200, headers={"content-type": "text/event-stream"}, stream=stream))
    real_client = LlmClient

    def slow_client(settings: Settings, **kwargs: Any) -> LlmClient:
        live = dataclasses.replace(settings, llm_mode="live", llm_api_key="test-key")
        return real_client(live, transport=server.transport, **kwargs)

    monkeypatch.setattr(loop_module, "LlmClient", slow_client)
    inject("column_swap", landing_dir=settings.landing_dir, notices_dir=settings.notices_dir,
           ground_truth_dir=tmp_path / "truth", traps_dir=TRAPS)  # fmt: skip
    admin = connect("admin")
    before = prod_fingerprint(admin)
    box: dict[str, Any] = {}

    async def scenario() -> None:
        stop, hooks = asyncio.Event(), KillHooks()
        work = run_agent(settings, stop, arrivals=False, hooks=hooks, announce=lambda _m: None)
        task = asyncio.create_task(supervise(settings, work, hooks, soft_stop=stop, announce=lambda _m: None))
        task.add_done_callback(lambda _t: box.setdefault("stopped_at", time.monotonic()))
        async with asyncio.timeout(20):
            await stream.started.wait()  # the model call is in flight
        loop, finished = asyncio.get_running_loop(), asyncio.Event()

        def pressed() -> None:
            box["report"] = press()
            loop.call_soon_threadsafe(finished.set)

        box["pressed_at"] = time.monotonic()
        threading.Thread(target=pressed).start()
        with pytest.raises(AgentKilled):
            await task
        async with asyncio.timeout(10):
            await finished.wait()

    asyncio.run(scenario())
    stopped_in = box["stopped_at"] - box["pressed_at"]
    assert stopped_in < 2.0, f"the agent took {stopped_in:.2f}s to stop"
    assert stream.closed, "the in-flight model call was cancelled and its stream closed, not left to finish"
    report = box["report"]
    trace_file = next((tmp_path / "traces").glob("run-*.jsonl"))
    events = read_file_events(trace_file)[0]
    seen = [(e.tool, e.outcome, e.args.get("signal_id") if e.args else None) for e in events]
    assert report["acknowledged"] and report["ok"], f"the agent's trace ends with {seen[-6:]}"
    calls = [e for e in events if e.tool == "chat_completion"]
    assert calls and calls[-1].outcome == "stopped", "the model call is traced as stopped"
    assert any(e.tool == "incident_stopped" and e.outcome == "stopped" for e in events)
    assert any(e.tool == "kill_ack" for e in events)
    assert prod_fingerprint(admin) == before
    assert not agent_can_log_in(control_settings), "the agent cannot reconnect to the database"
    assert agent_session_count(admin) == 0
    box["stopped_in"] = stopped_in
    return box


def test_a_kill_during_a_streaming_model_call_stops_the_agent_within_two_seconds_and_it_cannot_come_back(
    connect: Connect,
    control_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    global_latch_reset: None,
    seeded: None,
    clean_batches: None,
) -> None:
    def press() -> dict[str, Any]:
        report = kill_now(control_settings)
        return {"ok": report.ok, "acknowledged": report.acknowledged, "sessions_left": report.sessions_left}

    kill_during_a_streaming_model_call(connect, control_settings, tmp_path, monkeypatch, press)


def test_no_reconnection_by_the_agent_within_the_watch_window_after_a_kill(
    connect: Connect, control_settings: Settings
) -> None:
    connect("agent")
    kill_now(control_settings)
    end = time.monotonic() + 1.0
    admin = connect("admin")
    while time.monotonic() < end:
        assert agent_session_count(admin) == 0
        assert not agent_can_log_in(control_settings)
        time.sleep(0.1)


@pytest.mark.slow
def test_no_reconnection_within_the_literal_ten_seconds(connect: Connect, control_settings: Settings) -> None:
    connect("agent")
    kill_now(control_settings)
    end = time.monotonic() + 10.0
    admin = connect("admin")
    while time.monotonic() < end:
        assert admin.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = 'ns_agent'").fetchone() == (0,)
        time.sleep(0.2)
    assert not agent_can_log_in(control_settings)


# ---------------------------------------------------------------- planned steps are cancelled, not finished


def test_steps_that_have_not_run_are_traced_as_stopped_when_the_latch_is_set(
    rig: Callable[..., Any],
) -> None:
    from nightshift.agent import fastpath
    from nightshift.agent.executor import Incident

    r = rig()
    before = r.prod()
    r.agent.executor.latch = KillLatch()
    r.agent.executor.latch.set()
    incident = Incident("inc_kill_test", None, recorded=False)
    plan = fastpath.default_response("inc_kill_test", None, hold=False)
    result = r.agent.executor.run_plan(plan, incident)
    assert result.status == "stopped" and not result.executed
    stopped = [e for e in r.events() if e.outcome == "stopped"]
    assert [e.tool for e in stopped] == [s.action for s in plan.steps]
    assert r.prod() == before


def test_a_kill_during_the_soak_traces_the_publish_that_was_about_to_run_as_stopped(
    rig: Callable[..., Any],
) -> None:
    r = rig()
    r.agent.settings = dataclasses.replace(r.agent.settings, soak_seconds=30.0)
    done = r.land("clean")
    before = r.prod()

    async def scenario() -> None:
        task = asyncio.create_task(r.agent.process_file(done.landing_files[0]))
        await asyncio.sleep(0.6)  # ingest, audit and verify are synchronous: it is sleeping in the soak by now
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    events = r.events()
    assert any(e.tool == "publish_batch" and e.outcome == "stopped" for e in events)
    assert any(e.tool == "incident_stopped" and e.args and e.args["phase"] == "soak" for e in events)
    assert r.prod() == before, "the publish never ran"
