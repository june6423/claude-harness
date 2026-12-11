# Research Harness for Claude Code

A multi-agent harness that runs ML research experiments with Claude Code. Long-lived Claude Code sessions, called **towers**, divide the work: one plans the research with the researcher, one implements and runs it on remote GPU servers, and one independently checks the work before and after each expensive run. A project can run several of these tower cycles in parallel, in **silos**, under one **main tower** that keeps the project narrative. The towers talk to each other through cross-session messages, but every decision that carries authority goes through a small, deterministic Python CLI that validates it, hashes it, and stores it as an immutable record.

The goal is reliability, not autonomy for its own sake. An agent can propose, implement, and review, but it cannot approve its own plan, start a full training run without an independent check, or accept its own result.

- Python standard library only. No database, no external service, no package to install.
- One data root per hub and per silo, each with its own Git history.
- The model of each tower and of its subagents is set in `config.json` (`towers.models`, `towers.subagent_model`).

## Architecture

```text
                               researcher
        (decides research questions, approves each plan in the silo session)
              │ Korean                           │ Korean (Remote Control)
              ▼                                  ▼
   ┌──────────────────────┐  brief, answer  ┌────────────────────────────────┐
   │ hub                  │────────────────▶│ silo N (one per parallel line) │
   │ dt_main              │◀────────────────│  dt ◀──▶ et ◀──▶ vt            │
   │ role forks (slides,  │ question,       │  handoff  task    verdict      │
   │ discussion)          │ verdict, result │  directive report              │
   │ PROJECT_STATE,       │                 └───────────────┬────────────────┘
   │ archive, reports     │                                 │
   └──────────────────────┘                                 ▼
                              ┌───────────────────────────────────────────────────┐
                              │ bin/harness (CLI)                                 │
                              │ validate schema and authority → assign ID →       │
                              │ SHA-256 → store immutable record → append journal │
                              └─────────────────────────┬─────────────────────────┘
                                                        │ task records
                                                        ▼
                              ┌───────────────────────────────────────────────────┐
                              │ executor daemon (one systemd unit per data root)  │
                              │ re-check task and GPU allocation → preflight →    │
                              │ run over SSH (docker exec or direct) → poll →     │
                              │ result record; keep towers alive, rotate sessions │
                              └─────────────────────────┬─────────────────────────┘
                                                        ▼
                                              remote GPU servers
```

### Towers

| Tower | Rules | Role | Can | Cannot |
|---|---|---|---|---|
| **dt_main** | `towers/dt.md`, `towers/dt_main.md` | Main tower of a project hub: decides with the researcher which experiment runs in which silo, gives the silo GPUs and an experiment brief, keeps the project narrative | Write briefs, publish directives in a silo, assign GPUs, message the dt and vt of its silos | Publish a handoff; publish in the hub; message an et |
| **DT** — Discussion Tower (`dt_silo<N>`) | `towers/dt.md` | Experiment design and interpretation in its silo | Write, review, and publish handoffs, directives, and grants; read the workspace and records | Change code; publish an APPROVED plan without the researcher's own words in its session |
| **ET** — Engineering Tower (`et_silo<N>`) | `towers/et.md` | Implementation, tests, remote runs, monitoring | Change and commit code, publish tasks and reports, reach configured servers over SSH | Push except through `harness git`; start a FULL run without a VALID verdict from VT |
| **VT** — Validation Tower (`vt_silo<N>`) | `towers/vt.md` | Independent review of designs, code, runs, and claims | Read everything, run local checks, start blind subagents, publish verdicts | Change code or records of other towers |
| **main_\<label\>** (forks) | `towers/roles/*.md` | Side discussion (`discuss`) or meeting slides (`slides`), forked from dt_main | Read the hub and the silos, write documents | Publish, send messages, or change state or GPUs |

Each tower is a background Claude Code session (`claude --bg --agent <name> --name <name>`) with its own agent definition (`.claude/agents/`), rules file (`towers/`, plus a generated silo section), and settings (`settings/<tower>.json`, rendered for each data root). `config.json` chooses the model of each tower, the model of its subagents, and which towers are reachable from a phone through Claude Code Remote Control (by default dt_main, the forks, and the dt of each silo).

### Records

All shared state is a set of records in the data root of a silo. A record is never edited; a change is a new record or a new revision.

| Record | Written by | Purpose |
|---|---|---|
| `handoff` | DT | The experiment plan: question, design, gates for VT, budget, and the authorization (`IMPLEMENT_ONLY`, `VALIDATION_RUN`, `FULL_RUN`). APPROVED only with the researcher's verbatim approval text. |
| `task` | ET | One unit of remote work (`run`, `inspect`, `gpu-status`, ...) with an exact commit, an entrypoint, and the required outputs. |
| `result` | executor | The outcome of a task: exit code, required outputs with size and SHA-256, logs, and fetched artifacts. |
| `report` | ET | What ET did and what it claims, with references to tasks and results. |
| `verdict` | VT | `DESIGN` (before the approval), `PRE_RUN` (before a FULL run), or `POST_RUN` (before DT accepts a result), with VALID or NOT_VALID for each check or gate. |
| `directive` | DT, dt_main | An instruction outside a handoff: from the researcher (checked against the transcript) or an engineering decision of DT. |
| `grant` / `revoke` | DT | A standing permission for ET or VT inside the scope of a handoff, and its removal. |
| `cancel` | DT, ET, researcher | Stop a running task. The executor kills the process group and writes a CANCELLED result. |

A reference to a record is `ID@sha256:<hex>`, so a message or a later record always points to exactly one version.

## How the towers interact

A typical experiment:

1. **Brief.** The researcher and dt_main decide the question and the silo. dt_main gives the silo GPUs and writes an experiment brief (question, hypotheses, the researcher's own words, constraints, time limit) in the hub's `archive/reports/`.
2. **Plan.** The dt of the silo writes the handoff with an intent part and a procedure part and publishes it as a DRAFT. VT gives only the procedure to a blind subagent, which states what question the experiment answers, and compares that reading and the most direct measurement with the stated hypotheses (a `DESIGN` verdict). The researcher approves the plan in the dt session of the silo, in their own words, and accepts any open finding explicitly.
3. **Implement.** ET implements and tests the change, commits it to a branch with the silo prefix, and pushes through `bin/harness git`.
4. **Pilot.** ET runs the same script at the same commit with `PILOT=1` as a `VALIDATION` task. The pilot goes through every stage of the full run on a small subset, but trains for only two optimizer steps (save after the first, resume for the second) at the full micro-batch size and the longest inputs. It measures memory and the time per micro-batch for the full-run projection.
5. **Pre-run review.** ET publishes a report and asks VT for a review. A second blind subagent reads only the code and says what experiment it runs; VT maps each procedure item to the code and checks each `PRE_RUN` gate.
6. **Full run.** Right after the pilot passes, ET publishes the `FULL` task with the pre-run verdict `PENDING`, so the GPUs do not stand idle during the review. The executor checks the pilot and the GPU allocation before it launches, and cancels the run as soon as VT gives a NOT_VALID `PRE_RUN` verdict for its commit. A result counts only with a VALID `PRE_RUN` and a VALID `POST_RUN` verdict.
7. **Post-run review and acceptance.** VT checks the outputs and claims against the `POST_RUN` gates. The dt of the silo accepts a result only with a VALID `POST_RUN` verdict, reports it to the researcher in Korean, and tells dt_main, which updates the project narrative.

Messages carry only a type (`HANDOFF_READY`, `REVIEW_REQUEST`, `VERDICT_READY`, `QUESTION`, `ANSWER`, `STATUS`, ...) and record references, never the content of a record. A tower sends a message only when the receiver must act; progress goes to its worklog, and dt_main reads a silo with `bin/harness silo <N> status`. A hook writes every sent and received message to the message ledger and blocks a message across silos or projects.

## What the design takes care of

### Authority lives in records, not in messages
A tower ignores any claim of authority in message text ("the researcher said ..."). Authority exists only as a record that the harness checked: an APPROVED handoff with verbatim researcher text, a directive, or a grant. A hook compares the approval text with the messages that the researcher typed in the publishing session, including messages typed while the tower was working, and never with messages from other towers. Deterministic code makes each authorization decision; an agent never decides alone whether it is allowed to do something.

### Independent validation gates
VT is a separate session with its own context and no write access to code. It reviews the design before the approval and the code before the FULL run with blind subagents, and the result after the run. A FULL run needs a passing pilot and runs while VT reviews its commit; a NOT_VALID `PRE_RUN` verdict cancels it, and a result needs a VALID `PRE_RUN` and a VALID `POST_RUN` verdict. VT gives NOT_VALID only for a finding that changes a conclusion or a number, that the approved plan did not already accept, and that acts differently on the compared conditions, with evidence; everything else is a note. After a code fix, VT binds the new commit in a new verdict under the same handoff.

### Findings in proportion
A new finding is reported as a new fact, a limit of the interpretation, or a decision for the researcher. It is a decision only when it names the decision it changes, the decision did not know it, it is asymmetric across the compared conditions (or makes a number wrong), and the tower examined the evidence itself. Reports to the researcher use these three sections, so a new fact does not read as a reason to change the plan.

### Deterministic remote execution
No agent runs on a GPU server. A `run` task executes a declared entrypoint at an exact commit:

- **Preflight** on the host and in the container: clean checkout, the commit is on `origin/<branch>`, detached checkout, executable entrypoint, writable output root.
- **Launch** with `setsid` inside a running container (`docker exec`) or directly on the host (for machines without Docker). A wrapper writes the PID, logs, and exit code. The allowed GPUs of the silo are given to the run as `HARNESS_ALLOWED_GPUS`.
- **Supervise.** Poll, copy logs back, stop the process group at the timeout or on a cancel record.
- **Finish.** The outcome is the exit code plus the presence, size, and SHA-256 of each required output.
- **Recover.** A live receipt lets a new worker reattach to a running job instead of launching it twice. The daemon can restart without stopping running jobs.

### Hub, silos, and GPU allocation
A machine-wide registry (`~/harness-data/registry.json`) lists the data roots of each project, and an allocation table (`allocation.json`, filled from `~/.ssh/config` and `nvidia-smi`) gives each GPU to at most one silo. In `enforce` mode the harness refuses a run task on a GPU of another silo. `bin/harness silo init <N> <workspace>=<commit>` makes a silo from the hub configuration: its own data root, workspace clones at a chosen commit, a branch prefix `<project>/s<N>/`, and server checkouts and output paths of its own, so two silos never share a branch or a checkout.

### Budgets
Each handoff revision has limits on run tasks, FULL tasks, and recovery attempts (`config.json` `limits`). When a budget is used up, the harness refuses the next task and only the researcher can approve more.

### A local safety boundary
Every tower runs in Claude Code `dontAsk` mode inside a Bash sandbox (bubblewrap, with an AppArmor profile in `ops/apparmor/`). A sandboxed command needs no allow rule. Each form of `git push` is denied; network Git goes only through `bin/harness git`, which accepts only the configured origin, the branch prefix of the silo, and no force push. Only ET may reach the configured servers with `ssh`, `scp`, and `rsync`. dt_main cannot publish a handoff.

### Long-running sessions and token use
Towers run for weeks, so their context must stay small and their memory must survive a restart:

- **Rotation.** A hook measures the context after each turn. Above the limit of the tower (`limits.context_rotate_tokens`, 300k by default, per tower in `context_rotate_tokens_by_tower`), the tower writes a handover and the executor daemon starts a fresh session.
- **One summary.** The handover draft becomes `worklog/<tower>-summary.md`, the only summary that the next session reads (8,000 characters; a longer draft is refused). The earlier summary and the session entries move to the archive.
- **Layered record.** `state/PROJECT_STATE.md` is the short research narrative (five fixed sections, 9,000 characters). `archive/` holds the full history of each closed experiment, with an index.
- **Short status.** `bin/harness status` shows a finished experiment in one line that names its archive file; `--all` shows everything.
- **Search.** `bin/harness archive search [--hub]` is a stdlib BM25 search over the archive and the record bodies, with Korean support.
- **Cost.** Each API call reads the whole context, so a tower sends messages only when the receiver must act, rotation limits stay moderate, and subagents run on the model in `towers.subagent_model`. `ops/token_usage.py` reports the token use of each tower.
- **Liveness.** The daemon revives a tower whose process stopped and keeps the Remote Control link of the towers that have one.
- **Tidiness.** Documents for the researcher go to `archive/reports/` (in Git, date-first names). At each handover the harness deletes old scratch drafts that no kept file names, keeps virtual environments, and moves never-published record drafts to `archive/unpublished/`.

### Clear writing for agents and for people
Machine-read documents (handoffs, reports, verdicts, tower rules) and cross-session messages use English in ASD-STE100 Simplified Technical English (the `harness-writing` and `asd-ste100` skills), so another agent cannot misread them. Everything for the researcher is in Korean, with times in KST, in the order: the number, what it means, and the limit of the evidence.

## Repository layout

```text
bin/harness              CLI entry point
harness/                 record store, schemas, executor, tower control, silos, GPU allocation (stdlib Python)
hooks/                   Claude Code hooks: dt_guard (approval checks), context_guard (rotation),
                         message_ledger (message log and routing)
towers/                  tower rules: dt, et, vt, dt_main, roles/ (fork roles)
.claude/agents/          tower agent definitions
.claude/skills/          harness-writing, asd-ste100, harness-archive
settings/                per-tower Claude Code settings: permissions, sandbox, hooks (templates)
ops/                     systemd units for the executor (one per data root), AppArmor profile, token usage report
docs/                    DESIGN.md (decisions and reasons), SETUP.md, OPERATIONS.md, config example
tests/                   unit and integration tests
```

## Data root layout

The harness repository holds no research data. Each project has a hub data root, for example `~/harness-data/<project>/`, and one data root for each silo, `~/harness-data/<project>-silo<N>/`:

```text
config.json            servers, workspaces, repositories, tower models, limits
records/<kind>/        immutable records (silos)
artifacts/<task-id>/   small outputs fetched from the servers
state/PROJECT_STATE.md research narrative (hub) or the state of the silo's experiments
worklog/               tower summaries and session logs
archive/               closed experiments, session logs, reports and briefs for the researcher
journal.jsonl          append-only event log
messages.jsonl         cross-session message ledger
workspace/<repo>/      Git clones of the research code (not in the data root Git)
runtime/               executor queue, live receipts, logs, rendered tower rules and settings, drafts (not in Git)
```

`~/harness-data/registry.json` and `~/harness-data/allocation.json` are shared by all data roots on the machine.

## Getting started

Requirements: Linux, Python 3.10 or later, Claude Code CLI (logged in), bubblewrap and socat for the sandbox, and SSH access to the GPU servers.

```bash
bin/harness init ~/harness-data/<project>          # create the hub data root
# edit <data-root>/config.json: servers, workspaces, tower models (see docs/config.example.json)
bin/harness registry add <project> --path ~/harness-data/<project> --project <project> --kinds hub
                                                   # register the hub in ~/harness-data/registry.json
bin/harness alloc sync                             # read the GPUs of the servers in ~/.ssh/config
mkdir -p ~/.config/systemd/user
cp ops/systemd/harness-executor*.service ~/.config/systemd/user/
systemctl --user enable --now harness-executor     # executor daemon of the hub
bin/harness tower start dt_main                    # the main tower of the project

bin/harness silo init 1 <workspace>=<commit>       # a silo for one line of experiments
bin/harness alloc set <server> <gpus> --cycle <project>/s1
bin/harness silo start 1                           # its daemon and its dt, et, and vt
```

Then talk to dt_main about the project, and to the dt of a silo about its experiment. The full installation guide is `docs/SETUP.md`, and the researcher's operating guide is `docs/OPERATIONS.md` (both in Korean).

## Command reference

| Command | Purpose |
|---|---|
| `init`, `root` | Create a data root; print its path |
| `publish <kind> <draft> --actor <A> [--dry-run]` | Validate a draft and store it as a record (prints `ID@sha256:<hex>`) |
| `handoff-draft <EXP> --out <file>` | Start the next handoff revision from the latest one |
| `status [--all \| --experiment <ID>]`, `list`, `show` | Overview of experiments; list records; print a record, its front matter, one section, or the procedure only |
| `verify` | Check hashes, journal, schemas, and references |
| `message`, `messages` | Format a cross-session message; print the ledger |
| `executor watch \| status` | Run the executor daemon; show its state |
| `wait <task-id>` | Wait for a result and print it |
| `cancel <task-id> --reason ... --actor ...` | Stop a running task |
| `grants` | List active standing grants |
| `git <repo> <verb> ...` | Network Git for ET, origin and silo branch prefix only |
| `handover <tower> <draft>` | Write the handover summary and request a fresh session |
| `drafts prune <tower> [--dry-run]` | Clean old scratch drafts now |
| `archive search [--hub] <words>` | Search the archive and the record bodies |
| `registry show \| add` | The data roots: project, hub or cycle, allocation check mode |
| `alloc sync \| show \| set \| free \| server` | The GPU allocation table of the servers in `~/.ssh/config` |
| `silo init \| start \| list \| <N> <command>` | Silos of a project hub: parallel dt, et, vt cycles |
| `fork open \| close \| list` | Role forks of dt_main: side discussions and slides |
| `tower start \| restart \| stop \| status \| fork` | Manage tower sessions (`--resume` keeps the conversation) |

## Tests

```bash
python3 -m unittest discover -s tests -t .
```

## Documentation

- `docs/DESIGN.md` — every design decision (D1 to D41) with its date and reason.
- `docs/SETUP.md` — installation (Korean).
- `docs/OPERATIONS.md` — operating guide for the researcher (Korean).
- `THIRD_PARTY.md` — vendored and adapted material and its licenses.
