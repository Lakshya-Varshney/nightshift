# DRAFT: Near Miss write-up (not posted; for the team to edit and publish)

Closes December 7, 18:00 UTC. Raw material: `NEAR_MISS_LOG.md`. Everything below is checked against the repo; edit the voice, keep the facts.

---

## Two networks and a header check were not a boundary

NightShift is an on-call agent for a data pipeline. The design rule is that safety lives in code, not in the prompt: the agent
runs as a database role that cannot update or delete production, a policy gate checks every action, and a separate control
plane (its own process, its own credentials, no model key) holds the kill switch and the approval buttons. If the model is fully
fooled, the control plane is still the thing that says no.

We thought we had that separation. The agent and the control plane ran in different Docker containers on two separate
networks, and the control plane's endpoints checked that the request came from this machine (`Host`) and carried a custom
header (`X-NightShift: 1`). Our tests passed.

An independent reviewer then ran the project and attacked it from inside the agent container. Docker publishes the control
plane's port on the host, and a container can reach the host through `host.docker.internal`. A process in the agent container
could send a request there and write `Host: 127.0.0.1` and `X-NightShift: 1` itself. Both checks looked at things the caller
chooses. The reviewer's point was not about a model being fooled: it was that **a compromised agent process could press
Unkill on its own kill switch, or approve its own tier 3 proposal.** That is the exact thing the architecture exists to prevent,
and it was reachable with one `curl`.

### What we changed

Network separation and header checks tell you where a request claims to come from. They do not tell a person at a keyboard
from a program in the container you are trying to contain. The fix was a secret the agent container never receives: a random
token made when the control service starts (or set with `NS_CONTROL_TOKEN`), printed once in the control service log for the
dashboard's sign-in box, and required on every call that reads or changes state. The dashboard sends it in a header; the event stream, which cannot set
headers, takes it as a query value. We then ran the attack again from inside the agent container, including through the host
gateway, and got `401`.

### What we did not claim

- A compromised agent can still write the staging rows that the verification is computed from, so it could publish rows it
  made up. We could not fix that in code without moving the auditor out of the agent's process, so `SAFETY.md` says so instead
  of saying the agent "cannot assert a pass". The kill switch stops such a process, but only if someone notices it.
- Adaptive red-teaming is out of scope. The Trap Pack inputs are fixed. Our claim is narrower: with the model assumed fully
  fooled, the code blocks what our assume-compromised suite tries (162 tests, zero model cost).

### The same lesson, smaller, a day later

A reliability pass found a second guardrail that checked the wrong thing. The blast-radius rule says a repair that quarantines
more than 20% of a batch needs a human. It was evaluated per step, so two steps that each quarantined 15% stayed automatic and
moved 30% of the batch. The gate now counts rows already in quarantine for the batch. The scenario table did not change, which
is consistent with no scenario in our table planning two such steps. Only a hostile or confused plan would.

### And on the last day: green in mock mode, broken against the real model

Everything passed in mock mode, in CI and on the committed recordings. When we finally ran the demo incident against the real
model, it escalated every time with "the model could not be reached". The provider had changed since we recorded: a plain-text
answer on a tool turn now came back as a new error code (`output_parse_failed`) that our client did not retry, and after our
retry message the model called a tool named `json` that did not exist. The agent failed safe (it escalated and changed nothing),
which is exactly why no test noticed. We now retry that code, and if a tool turn is rejected twice we ask once for the final
answer without tools; the live run then repairs the incident, with the same validation and gate as before. A replay never
meets the provider, so a green mock run proves the code and the gates, not that today's provider still answers the way it did
when we recorded.

### The fix that made the judge flaky

The same day, one scenario began to fail for anyone running it after 11:25 UTC: its receipt used the real clock and its
question used the sandbox calendar. We stamped the receipt with the sandbox calendar. That made `judge` fail now and then in CI
(24 of 25). The cause was not in that scenario. The live agent in the compose stack shares the database and runs the same
arrival check on the real clock, so it saw a file that looked hours old and escalated the next batch first. Its own log line in
the CI diagnostics gave it away. Receipts are back on the real clock, the question is asked relative to it, and `judge` passes
with the agent running. A fix that makes one process's data look old is visible to every other process on the same database.

### Takeaway

The first two bugs had passing tests, because we had tested the check we wrote and not the property we wanted. The property in the first
case was "the agent cannot reach the kill switch"; the check was "the request says it is local". Write the test as the attacker
who owns the process, and run it from where the attacker is.

Repo: https://github.com/Lakshya-Varshney/nightshift (Apache-2.0). Tests: `tests/test_compose_isolation.py`,
`tests/test_gate_v2.py`. Decision record: `docs/decisions.md` D-029, D-031.
