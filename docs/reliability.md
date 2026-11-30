# Reliability: what happens when something outside the code goes wrong

Every row names the test that proves it. The rule behind all of them: a failure becomes a trace event and a safe stop
(hold, escalate or skip), never a silent path and never a guess.

## External calls

| What fails | What NightShift does | Test |
| --- | --- | --- |
| The model answers 429 | Rotate to the next key if there is one, else back off exponentially with jitter and honour `retry-after`; at most 3 retries, then a clear error | `tests/test_llm_client.py::test_a_429_is_retried_honouring_retry_after`, `::test_a_rate_limited_key_rotates_to_the_next_without_waiting`, `::test_when_every_key_is_limited_it_backs_off_and_then_gives_up` |
| The model answers 5xx or the connection drops | Retried the same way, then the incident escalates | `::test_server_errors_and_dropped_connections_are_retried_then_give_up` |
| Any other 4xx | Not retried | `::test_other_client_errors_are_not_retried` |
| The model does not answer in 30 s | `asyncio.timeout` raises a `timeout` error; the incident escalates | `src/nightshift/llm/client.py` (`TIMEOUT_SECONDS`) |
| Groq reports a bad generation (`json_validate_failed`, `tool_use_failed`), over HTTP or inside the stream | Retried once with our own message, never the failed text; a second one raises `bad_generation` and the incident escalates | `::test_a_bad_generation_is_retried_once_with_our_own_message_never_the_failed_text`, `::test_a_bad_generation_reported_inside_the_stream_is_retried_once_then_raised`, `tests/test_model_path.py::test_a_bad_generation_is_retried_once_and_then_the_incident_escalates_cleanly` |
| A request is over the token cap | Refused before any network call | `::test_a_request_over_the_token_cap_is_refused_without_touching_the_network` |
| The per-incident model budget runs out | The 16th call and any overspend are refused | `::test_the_incident_budget_stops_the_sixteenth_call_and_the_token_overspend` |
| No key in live mode | A clear error, no call | `::test_no_key_in_live_mode_is_a_clear_error` |
| Mock mode has no recording for a request | Raises `mock_miss`, traced; the incident escalates with that reason | `::test_mock_mode_replays_a_cassette_for_free_and_a_miss_raises_mock_miss`, `tests/test_model_path.py::test_mock_mode_without_a_cassette_escalates_with_the_reason_and_never_calls_out` |
| The model returns an invalid diagnosis or plan | Dropped or demoted; one retry for a plan; then escalate | `tests/test_model_path.py::test_an_unknown_diagnosis_escalates_and_changes_nothing`, `::test_a_plan_for_another_batch_or_an_unknown_action_is_invalid_and_retried_once` |
| The kill latch is set during a call | The call is cancelled, the stream closed and the client discarded; traced `stopped` | `::test_cancelling_a_call_mid_stream_closes_the_stream_and_discards_the_client`, `::test_a_set_kill_latch_stops_a_call_before_it_sends_anything` |

## Inputs

| What arrives | What NightShift does | Test |
| --- | --- | --- |
| A landed file disappears before it is read | `file_error` trace event, outcome `skipped`, the loop carries on | `tests/test_reliability.py` |
| A notice disappears before it is read | Same | `tests/test_reliability.py` |
| A file that matches no batch pattern | Raw receipt, held as `unrecognized_file`, escalated | `tests/test_ingest.py::test_a_file_that_is_not_a_batch_is_kept_and_held_as_unrecognized` |
| A notice in a wrong or unsupported format, bad encoding or hidden content | Rejected or normalized with telemetry, never crashes the run | `tests/test_normalize.py`, `tests/test_notice_inbox.py` |
| A truncated, malformed or hostile CSV | Held with the reason; raw bytes and hash unchanged | `tests/test_chaos.py`, `tests/test_end_to_end.py` |

## The process itself

| What happens | What NightShift does | Test |
| --- | --- | --- |
| The kill switch is pressed during the reader, diagnosis, plan, repair or publish | Incident closes `stopped`; no draft or outbox entry; nothing partial in `prod` | `tests/test_kill.py`, `tests/test_reliability.py` |
| The agent crashes mid-incident | On restart it resumes from `staging.incidents` and `staging.idempotency_keys`, rebuilds the undo stack, and rolls back if a resumed publish fails | `tests/test_crash_resume.py` |
| Two repair steps that each quarantine under 20% | The second counts the rows already quarantined and becomes tier 3 | `tests/test_gate_v2.py` |
| The database is unreachable at start | Compose waits for the health check (`docker compose up -d --wait`) | `docker-compose.yml` |

## Known gaps

- A crash during a rollback is not resumed (SAFETY.md, "What we do not defend against").
- An aliased `amount` column makes the conservation check fail closed, so that batch is held and never auto-repaired.
- Mid-incident database loss is covered by crash resume, not by an in-process reconnect loop.

## Fresh-clone and no-network checks (2026-11-30)

- **Fresh clone, README commands only:** `git clone` 1 s; venv and `pip install -e .` 114 s; `docker compose up -d --wait` 14 s (the
  image layers were cached on this machine, so this is not a cold image build; an earlier cold build took about 35 s); `judge` 262 s.
  Total about 6.7 minutes. That run found a bug: with `pip install -e .` pytest was missing, the gate-suite step printed "not run" and
  `judge` still exited 0. The README now installs `".[dev]"` and `judge` fails when the gate suite cannot run
  (`tests/test_judge_gate_suite.py`).
- **No network, simulated:** `judge` was run with `NS_LLM_BASE_URL` pointing at a closed local port and `HTTP_PROXY`, `HTTPS_PROXY` and
  `ALL_PROXY` pointing at one, after the images were built. It passed with the same results and a model cost of $0.0000. This is a
  simulation, not a disconnected machine: nothing here proves behaviour on a host with its network adapter off.
