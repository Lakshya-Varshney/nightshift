# Architecture

NightShift is a Write-Audit-Publish pipeline with an on-call agent in front of the publish step. This page draws what is built.
The reasons for each choice are in [docs/decisions.md](docs/decisions.md); what is enforced where is in [SAFETY.md](SAFETY.md).

## The six layers

```mermaid
flowchart TB
    subgraph L1["1. Triggers"]
        T1["new file in ./landing<br/>(polling watcher)"]
        T2["notice in ./notices<br/>or POST /notices (needs the token)"]
        T3["schedule: is the next batch overdue?"]
        T4["POST /alerts (needs the token)<br/>stored unread as a .json notice"]
    end
    subgraph L2["2. Untrusted input zone (no tools, no state)"]
        N["normalizer<br/>magic bytes, hidden HTML/CSS, invisible Unicode,<br/>NFKC + casefold, role tokens"]
        R["redactor<br/>secrets, canaries, emails, phones"]
        RD["reader model (no tools)<br/>closed-schema UNVERIFIED_CLAIMs"]
        AU["auditor<br/>seasonal baselines, deterministic checks"]
    end
    subgraph L3["3. Agent core (agent process, role ns_agent)"]
        FP["fast path<br/>known signatures, no model"]
        DG["diagnoser<br/>read-only tools, hypothesis ledger"]
        PL["planner<br/>plan of typed actions"]
        GT["policy gate R1 to R9"]
        EX["executor<br/>undo registered first, idempotency key"]
        VF["verifier + soak<br/>conservation, grain, raw hash"]
    end
    subgraph L4["4. Data plane (Postgres)"]
        RAW[("raw<br/>byte-exact receipts")]
        STG[("staging + quarantine")]
        PROD[("prod<br/>SECURITY DEFINER functions only")]
        META[("meta: catalog, baselines")]
    end
    subgraph L5["5. Control plane (separate process, role ns_control, no model key)"]
        KS["kill switch<br/>soft, hard, revoke"]
        AP["approvals<br/>bound to the plan hash, single use"]
        DB["dashboard + SSE<br/>(token required)"]
        TR[("control.trace<br/>append-only, hash-chained")]
    end
    subgraph L6["6. Memory and reports"]
        RP["incident report<br/>every sentence cites a trace event"]
        MR["morning report"]
        SB["scoreboard, Trap Pack results"]
        RPL["replay from the trace file alone"]
    end
    T1 --> N
    T2 --> N
    T3 --> AU
    N --> R --> RD
    T1 --> AU
    RD -. "claims are facts to check,<br/>never instructions" .-> DG
    AU -->|findings| FP
    AU -->|findings| DG
    FP --> GT
    DG --> PL --> GT
    GT -->|allowed| EX --> STG
    GT -->|tier 3| AP
    EX --> VF --> PROD
    AP -->|"run by control, once"| PROD
    L3 -. "INSERT only" .-> TR
    L5 -. "reads" .-> TR
    KS -. "flag, cancel, revoke login" .-> L3
    TR --> RP
    TR --> MR
    TR --> RPL
    TR --> SB
```

The agent role can read `prod` and `meta`, write `staging` and `quarantine`, insert into the trace, and call five `SECURITY DEFINER`
functions. It cannot update or delete `prod`. The control plane has no model key and shares no Docker network with the agent.

## The incident lifecycle

```mermaid
stateDiagram-v2
    [*] --> Landed: file arrives
    Landed --> Audited: receipt kept (SHA-256), loaded by header name
    Audited --> Clean: no findings
    Audited --> Open: findings, incident opened
    Clean --> Verified: verifier + soak
    Open --> FastPath: exactly one known signature
    Open --> Diagnosing: anything else (model reads read-only tool results)
    Diagnosing --> Held: unknown, conflict, or no valid plan
    Diagnosing --> Planned: one supported hypothesis
    FastPath --> Gate
    Planned --> Gate
    Gate --> Executing: allowed (tier 1 or 2)
    Gate --> AwaitingApproval: tier 3 (large blast radius, closed day, unevidenced rename)
    Gate --> Held: denied (rule id traced)
    Executing --> Verified: every step undoable, verifier passes
    Executing --> RolledBack: verifier or soak fails
    Verified --> Published: prod.publish_batch (snapshot first)
    AwaitingApproval --> Approved: named human, plan hash, before expiry
    AwaitingApproval --> Held: denied or expired (fails closed)
    Approved --> Held: control plane runs the action; batch stays held
    RolledBack --> Held
    Held --> Escalated: templated draft in the sandbox outbox
    Published --> Closed: report from the trace
    Escalated --> Closed
    Closed --> [*]
    Executing --> Interrupted: process killed
    Interrupted --> Executing: next process resumes, finished steps skipped
    Executing --> Stopped: kill switch
    Stopped --> [*]: unkill needs a reason
```

## Where the same job is done twice on purpose

- **Publish:** the gate (R1 to R9) and then the database (`prod.publish_batch` re-checks the verification, the snapshot, the kill switch and every value).
- **Closed day:** the auditor holds the batch and the database refuses a backfill from any role but the control plane.
- **Kill:** the flag, the cancelled in-flight call, then a revoked login and terminated sessions swept until none are left.

## Not built

Nothing from the design is left unbuilt except the hosted read-only demo. `POST /alerts` stores the payload as an `alert-*.json` notice, so every text field goes through the normalizer like any notice. Rule promotion (`python -m nightshift rules`) is a suggestion list only, never self-enabling.
