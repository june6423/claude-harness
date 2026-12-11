# Harness Design

Status: APPROVED by the researcher on 2026-10-08. The decision tables (sections 1, 15, and 19) give each decision with its date, and each later section gives its date. The acceptance results of the first build are in sections 8.1, 10.5, 11.6, and 14.2.

## 1. Decisions

| ID | Decision | Date |
|---|---|---|
| D1 | Each tower (DT, ET, VT) runs as an independent Claude Code session. | 2026-10-08 |
| D2 | Towers communicate through cross-session messages. | 2026-10-08 |
| D3 | A tower starts with `claude --bg --agent <name> --name <name>`. | 2026-10-08 |
| D4 | A remote `run` executes a declared entrypoint without an agent. A remote agent does only `inspect` and environment diagnosis. | 2026-10-08 |
| D5 | A FULL run needs a VALID pre-run verdict from VT. DT accepts a result only with a VALID post-run verdict from VT. A VALIDATION run does not need VT. | 2026-10-08 |
| D6 | Superseded by D13. | 2026-10-08 |
| D7 | Machine-read documents and cross-session messages use English STE Strict. Replies to the researcher use Korean. | 2026-10-08 |
| D8 | The harness does not enforce the writing rules with hooks. | 2026-10-08 |
| D9 | The data root of a project is `~/harness-data/<project>/`. It has its own Git repository. `runtime/` stays out of Git. | 2026-10-08 |
| D10 | A tower writes records only through `harness publish`. A tower writes a draft in its scratch directory first. | 2026-10-08 |
| D11 | Each `run` and `allocate-run` task declares a non-empty `required_outputs` list. | 2026-10-08 |
| D12 | The front matter of a Markdown record is one JSON object. The harness uses the Python standard library only. | 2026-10-08 |
| D13 | Each workspace repository is a clone in `<data-root>/workspace/`. The data root Git repository ignores `workspace/`. The copies in `research_control/workspace/` stay unchanged. | 2026-10-08 |

## 2. Principles

1. Deterministic code makes each authorization decision. An agent never makes an authorization decision alone.
2. Each layer works without the layers above it. The researcher can operate each layer by hand.
3. A tower never edits a published record. A change makes a new record with a new revision.
4. Each reference to a record contains the record ID and the SHA-256 of its content.
5. A message carries references to records. A message does not carry the content of a record.

## 3. Components

```text
 researcher ── Korean ──┬──────────────┬──────────────┐
                        ▼              ▼              ▼
                     ┌────┐  message ┌────┐  message ┌────┐
                     │ DT │◀────────▶│ ET │◀────────▶│ VT │
                     └─┬──┘          └─┬──┘          └─┬──┘
                       │ publish       │ publish        │ publish
                       ▼               ▼                ▼
               ┌──────────────────────────────────────────────┐
               │ harness CLI: validate, assign ID, hash,       │
               │ store as immutable record, append journal     │
               └──────────────────────┬───────────────────────┘
                                      │ task records
                                      ▼
               ┌──────────────────────────────────────────────┐
               │ executor: authorize, preflight,               │
               │ run over SSH and docker, write result record  │
               └──────────────────────────────────────────────┘
```

| Component | Kind |
|---|---|
| Record store and schemas | Python library, stdlib only |
| `harness` CLI | Python command |
| Journal | Append-only JSONL file |
| Message ledger | Hook command, no model tokens |
| Executor | Python daemon |
| Tower agent definitions | `.claude/agents/*.md` |
| Tower settings: inbound policy and ledger hook | `settings/<tower>.json` |
| Tower settings: permission rules and sandbox | `settings/<tower>.json` |

## 4. Directory layout

### 4.1 Harness repository

```text
harness/
├── .claude/agents/{dt,et,vt}.md     # tower frontmatter only (section 7)
├── towers/{dt,et,vt}.md             # tower rules, appended at launch
├── .claude/skills/                  # asd-ste100, harness-writing
├── harness/                         # Python package
│   ├── records.py                   # schemas, validation, IDs, hashes
│   ├── store.py                     # publish, read, list
│   ├── journal.py
│   └── cli.py
├── hooks/message_ledger.py
├── settings/{dt,et,vt}.json         # section 7
├── tests/
└── docs/DESIGN.md
```

### 4.2 Data root (open decision O1)

One data root holds the records of one research project. The harness repository does not contain research records.

```text
<data-root>/
├── config.json                      # workspaces, servers, repositories, runtimes
├── records/
│   ├── handoff/HANDOFF-<exp>-<rev>.md
│   ├── report/REPORT-<exp>-<n>.md
│   ├── verdict/VERDICT-<exp>-<n>.md
│   ├── task/TASK-<exp>-<n>.json
│   └── result/RESULT-<task-id>.json
├── artifacts/<task-id>/             # fetched small outputs (section 13)
├── state/PROJECT_STATE.md           # DT keeps this file current
├── workspace/<repo>/                # workspace clones (D13), not in the data root Git
├── journal.jsonl
├── messages.jsonl                   # message ledger
└── runtime/                         # executor queue, live receipts, logs
```

## 5. Records

### 5.1 Common rules

1. The CLI assigns the record ID. A tower does not choose an ID.
2. The CLI computes the SHA-256 of the stored bytes. A reference has the form `<ID>@sha256:<hex>`.
3. A stored record is read-only. The CLI refuses an overwrite.
4. A Markdown record starts with a front matter block: a line `---`, one JSON object, and a line `---`. The CLI validates the front matter and the required body sections. The rest of the body is free STE text.
5. JSON records have a fixed schema. The CLI refuses unknown fields.

### 5.2 Handoff (DT writes)

```text
---
{
  "kind": "handoff",
  "experiment_id": "VLM-OPSD-TRANSPLANT-001",
  "revision": 3,
  "predecessor": "HANDOFF-...@sha256:... | NONE",
  "status": "DRAFT | APPROVED",
  "authorization": "IMPLEMENT_ONLY | VALIDATION_RUN | FULL_RUN",
  "approval": "researcher statement, quoted verbatim | NONE",
  "gates": [{"id": "G1", "phase": "PRE_RUN | POST_RUN", "check": "one STE sentence that VT can check"}],
  "full_run_condition": "NONE | ALL_PRE_RUN_GATES_VALID"
}
---
```

Rules that the CLI checks:

1. `revision` is the previous revision plus 1. `predecessor` is the reference of the previous revision.
2. `APPROVED` needs an `approval` quotation. The quotation does not prove approval. It makes the approval claim auditable.
3. An APPROVED handoff with VALIDATION_RUN or FULL_RUN needs at least one POST_RUN gate.
4. FULL_RUN or `ALL_PRE_RUN_GATES_VALID` needs at least one PRE_RUN gate.

### 5.3 Task (ET writes)

```json
{
  "kind": "task",
  "experiment_id": "...",
  "handoff": "HANDOFF-...@sha256:...",
  "source": "HANDOFF | USER",
  "user_request": "verbatim text | NONE",
  "mode": "gpu-status | inspect | run | allocate-run",
  "execution_class": "NONE | VALIDATION | FULL",
  "server": "a6000",
  "repo": "faculty_opsd_transplant",
  "branch": "exp/...",
  "commit": "<40 hex>",
  "runtime": {"container": "NAME"} ,
  "entrypoint": ["scripts/run_main.sh", "--shard", "0"],
  "env": {"KEY": "VALUE"},
  "output_root": "/abs/server/path",
  "required_outputs": ["run/scores.jsonl", "run/metrics.json"],
  "gpu": {"count": 2, "policy": "FIXED | BEST_EFFORT_JIT", "constraints": "..."},
  "timeout_seconds": 172800,
  "pre_run_verdict": "VERDICT-...@sha256:... | NONE",
  "lineage": {"parent": "NONE", "recovery_of": "NONE", "attempt": 0}
}
```

Rules for `run` and `allocate-run`:

1. `entrypoint[0]` is a script path inside the repository. The file must have mode 100755 at `commit`.
2. The entrypoint runs inside the container. The executor does not run host Python. With runtime `direct`, the server itself is the container (for example a vast.ai CUDA instance), and the entrypoint runs on it without `docker exec`.
3. A FULL task needs `pre_run_verdict`. The executor checks that the verdict is VALID, has kind PRE_RUN, and names the same commit and handoff.

There is no `docker-setup` task mode. Container setup is a manual researcher action, or a temporary server-only change by ET under a `CONTAINER_SETUP` grant (section 17).

### 5.4 Result (executor writes)

```json
{
  "kind": "result",
  "task": "TASK-...@sha256:...",
  "transport": "OK | ERROR",
  "preflight": "PASS | FAIL",
  "exit_code": 0,
  "outcome": "PASS | FAIL | REJECTED | INTERRUPTED | CANCELLED",
  "cancel": "CANCEL-TASK-...@sha256:... (only when outcome is CANCELLED)",
  "git": {"requested": "<sha>", "actual": "<sha>", "tracked_changes": false},
  "runtime": {"container": "...", "image": "sha256:...", "gpu_uuids": ["..."]},
  "outputs": [{"path": "...", "bytes": 0, "sha256": "..."}],
  "missing_outputs": [],
  "started_at": "...", "ended_at": "...",
  "logs": {"stdout": "runtime/logs/...", "stderr": "runtime/logs/..."}
}
```

`outcome` is PASS only when all four conditions are true:

1. `transport` is OK.
2. `preflight` is PASS.
3. `exit_code` is 0.
4. `missing_outputs` is empty.

The executor does not look at commands that an agent ran during exploration. This rule replaces the old outcome rule.

When the executor stopped the run because of a cancel record (section 22), `outcome` is CANCELLED and `cancel` gives the reference of that record.

### 5.5 Report (ET writes)

Front matter fields: `kind: report`, `experiment_id`, `handoff`, `commits`, `tasks`, `results`.
Required body sections:

1. `Changes` — the implementation and the reason for each implementation choice (ET rule 6).
2. `Evidence` — references to results and tests.
3. `Proposals` — simpler approaches or open choices (ET rule 9). Write NONE if there are none.
4. `Deviations` — differences from the handoff. Write NONE if there are none.

### 5.6 Verdict (VT writes)

```text
---
{
  "kind": "verdict",
  "phase": "PRE_RUN | POST_RUN",
  "handoff": "HANDOFF-...@sha256:...",
  "subject": {"commit": "<40 hex> | NONE", "report": "REPORT-...@sha256:... | NONE", "results": ["RESULT-...@sha256:..."]},
  "gates": [{"id": "G1", "verdict": "VALID | PARTIAL | INVALID | NOT_VERIFIABLE", "evidence": ["file:line, command, or record reference"]}]
}
---
```

The CLI computes `overall`. It is VALID only when each gate of that phase in the handoff has the verdict VALID.

### 5.7 Message envelope

A cross-session message has a header and an STE body.

```text
[HMSG v1]
type: HANDOFF_READY | REPORT_READY | REVIEW_REQUEST | VERDICT_READY | QUESTION | ANSWER | STATUS
refs: <ID>@sha256:<hex>, ...
---
<STE body>
```

The message ledger hook records each sent and each received message in `messages.jsonl`. The hook does not block a message. It uses no model tokens.

### 5.8 Journal event

The CLI and the executor append one JSON line for each state change:
`{"at": ..., "actor": "DT|ET|VT|CLI|EXECUTOR|RESEARCHER", "event": "...", "refs": [...]}`.
A tower does not write the journal directly.

## 6. Main flow

1. DT publishes an APPROVED handoff. DT sends `HANDOFF_READY` to ET.
2. ET implements, tests, commits, and pushes.
3. ET publishes VALIDATION tasks. The executor runs them without VT.
4. ET publishes a report. ET sends `REVIEW_REQUEST` to VT with the report and the planned commit.
5. VT publishes a PRE_RUN verdict. VT sends `VERDICT_READY` to ET and DT.
6. If the verdict is VALID, ET publishes the FULL task with the verdict reference.
7. The executor checks the verdict. Then it runs the task and writes the result.
8. ET publishes a report. ET sends `REVIEW_REQUEST` to VT.
9. VT publishes a POST_RUN verdict. VT sends `VERDICT_READY` to ET and DT.
10. DT accepts the result only if the POST_RUN verdict is VALID. DT reports to the researcher in Korean.

There is no central controller (researcher decision 2026-10-10). The researcher starts the towers, and each tower acts on the records and messages that it receives. Budgets are in section 16.

## 7. Tower launch

### 7.1 Facts

| Fact | Basis |
|---|---|
| A non-empty agent body replaces the default Claude Code system prompt. The default tool guidance and safety text are then absent. | Documentation (sub-agents) |
| An agent with an empty body keeps the default system prompt. | Documentation (sub-agents) |
| An empty-body agent with `--bg` and `--append-system-prompt-file` received the appended text. It saw the project skills. Its tools were limited to the `tools` field. | Test on 2026-10-08, Claude Code 2.1.294 |
| Frontmatter hooks run in a main session together with settings hooks. | Documentation (sub-agents) |
| Path deny rules block file tools and recognized shell commands. They do not block a script that opens the file itself. The Bash sandbox gives OS-level enforcement. | Documentation (permissions, sandboxing) |

### 7.2 Launch method

1. `.claude/agents/<tower>.md` has frontmatter only: `name`, `description`, `model`, `effort`, `tools` or `disallowedTools`, and `permissionMode`. The body is empty.
2. `towers/<tower>.md` keeps the tower rules. The launch appends the file to the default system prompt.
3. `settings/<tower>.json` holds `crossSessionInbound`, permission rules, the sandbox settings, and the message ledger hook.

```bash
claude --bg --agent et --name et \
  --append-system-prompt-file towers/et.md \
  --settings settings/et.json
```

The command `harness tower start <tower>` wraps this command. After the launch, the command reads `claude agents --json` and confirms that the session runs.

### 7.3 Limits

1. A resumed conversation keeps the system prompt of its first request. A change to `towers/<tower>.md` takes effect in a new conversation or after compaction.
2. The workspace must be trusted before the first `--bg` launch.

## 8. Record store and CLI (2026-10-08)

The first build made these items:

1. The package skeleton and the `harness` CLI with `publish`, `show`, `list`, and `verify` commands.
2. Schemas and validators for handoff, task, result, report, verdict, and message header.
3. Record IDs, SHA-256 references, the read-only store, and the journal with a file lock.
4. The message ledger hook.
5. Tower agent definitions with frontmatter only, and the `harness tower start` command.
6. Unit tests.

Exit criteria:

1. All unit tests pass.
2. The CLI accepts one handoff and one task converted from `research_control` records.
3. The CLI refuses each invalid fixture with a specific error.
4. Two test sessions exchange one message. The ledger has one sent entry and one received entry.

### 8.1 Acceptance result (2026-10-08)

| Exit criterion | Result | Evidence |
|---|---|---|
| 1. All unit tests pass. | PASS | `python3 -m unittest discover -s tests -t .` ran 24 tests. |
| 2. The CLI accepts converted records. | PASS | `test_converted_handoff_verdict_and_task` publishes a handoff, a verdict, and a FULL task from `research_control` records. |
| 3. The CLI refuses invalid fixtures with a specific error. | PASS | Tests in `tests/test_store.py` check each error text. |
| 4. Two sessions exchange one message and the ledger records it. | PASS | Live test with the `et` and `vt` agents, settings, and Haiku: one `sent` entry and one `received` entry, both with a parsed header. |

## 10. Executor

### 10.1 Server configuration

```json
{
  "executor": {"poll_seconds": 10},
  "ssh": {"connect_timeout_seconds": 15, "control_persist_seconds": 120},
  "servers": {
    "<server>": {
      "transport": "ssh | local",
      "ssh_host": "<ssh config host>",
      "agent_command": "claude",
      "repos": {
        "<repo key>": {
          "path": "<checkout path on the server host>",
          "containers": {"<container>": {"workdir": "<checkout path in the container>",
                                         "runtime": "docker | direct", "image": "<text for direct>"}}
        }
      }
    }
  }
}
```

The `local` transport runs commands on this machine. Tests use it.

Each server repository is a checkout that only the harness uses, such as `/home/vision/dongjun/harness/faculty-opsd`. The executor fetches and switches branches in it. Checkouts that people or older tools use are not in the configuration. The workspace entry gives the server repository keys and the output directory:

```json
"workspaces": {"<key>": {"path": "workspace/<repo>", "remote": "<url>", "default_branch": "main",
                         "server_repos": ["<repo key>"], "server_outputs": "<container path>"}}
```

### 10.2 Daemon and workers

1. `harness executor watch` claims each task that has no result and no claim. One daemon runs for one data root.
2. The daemon starts one detached worker for each claim. A dead worker gets a new worker.
3. One `run` task at a time uses a server and repository pair. The pair has one checkout.
4. The worker checks the task again with the same code as `harness publish`. A failed check gives a REJECTED result.

### 10.3 Run mode

1. Preflight on the host: no tracked changes, fetch the branch, the commit is on `origin/<branch>` (it need not be the tip), detached checkout of the exact commit, HEAD equals the commit, and `entrypoint[0]` has mode 100755 at the commit. Until 2026-10-19 the checkout went to the branch tip, so an older commit of a branch could not run again.
2. Preflight in the container: the container runs, the entrypoint is executable, and `output_root` is writable. The worker records the image and the GPU list. With runtime `direct`, the check is `cat /etc/hostname` and the NVIDIA driver version; the record gets `kind: direct`, the `image` text from `config.json`, the host, and the driver.
3. Launch: `docker exec -d` starts a wrapper with `setsid`. The wrapper writes `pid`, `stdout`, `stderr`, and `exit_code` in `<output_root>/.harness/<task-id>/`. With runtime `direct`: `cd <workdir> && { env K=V setsid nohup bash -c <wrapper> < /dev/null > /dev/null 2>&1 & }`. The braces are necessary: without them the background subshell keeps the SSH output open, and the launch waits for the run to end.
4. Poll: the worker copies new log bytes to `runtime/logs/` and checks the exit code. At the timeout, the worker stops the process group.
5. Finalize: the worker computes the size and SHA-256 of each required output. Then it publishes the result.
6. A new worker reads the receipt in `runtime/executor/live/`. If the run started, the worker reattaches and does not launch again.

### 10.4 Other modes

- `gpu-status`: `nvidia-smi` on the host.
- `inspect`: the server agent runs in plan mode without Edit and Write. The result message is its final text.
- `allocate-run`: not implemented. The executor gives a REJECTED result.

### 10.5 Acceptance result (2026-10-08)

| Check | Result |
|---|---|
| Unit tests with the local transport and a fake docker: pass, non-zero exit, missing output, entrypoint not executable, commit mismatch, tracked changes, stopped container, timeout, unknown container, allocate-run, reattach, daemon slots, dead worker | 14 PASS |
| Real docker container on this machine: run mode | PASS with logs, output hash, image, and GPU list |
| Real docker: `output_root` not writable (user namespace remap) | Preflight FAIL with a specific message |
| gpu-status and inspect with the local transport | PASS |

### 10.6 Known limits

1. The executor records GPU use. It does not refuse a FIXED task when another process uses the GPU.
2. An SSH server needs `git`, `docker`, `bash`, `setsid`, `base64`, and `sha256sum`. No SSH server was tested.
3. A task needs a running container. The executor does not create containers. A `direct` runtime needs a running server only.
4. SSH connection sockets are in `/tmp/harness-<uid>/ssh/` (mode 700). A socket under a long data root path was over the Unix socket path limit (found 2026-10-08).

## 11. Tower permissions and ET operation

### 11.1 Settings

1. `settings/<tower>.json` is a template with `{{DATA_ROOT}}` and `{{HARNESS}}`.
2. `harness tower start` writes the filled file to `<data-root>/runtime/settings/<tower>.json`. It sets `HARNESS_DATA_ROOT` in `env` and creates the draft directory of the tower.
3. Each tower uses `defaultMode: dontAsk`. A tool call that no allow rule covers is refused without a prompt.
4. `blockReadsOutsideWorkingDirectories` is true. The working directories are the harness repository and the data root.

### 11.2 Permission matrix

| Action | DT | ET | VT |
|---|---|---|---|
| Read records, handoffs, reports, verdicts | Yes | Yes | Yes |
| Read `workspace/` and `runtime/logs/` | No | Yes | Yes |
| Write own draft directory | Yes | Yes | Yes |
| Write `state/PROJECT_STATE.md` | Yes | No | No |
| Write `workspace/` | No | Yes | No |
| Write the harness repository | No | No | No |
| `harness publish` | handoff as DT | task and report as ET | verdict as VT |
| `harness executor`, `tower`, `init`, `--data-root` | No | No | No |
| Git | No | Yes, without force push, `reset --hard`, or `clean` | `git -C` read commands |
| Run a script file with `python3` | No | Yes | Yes |
| Web search and fetch | Yes | No | No |

### 11.3 Sandbox

The settings templates contain a Bash sandbox block. `harness tower start` keeps it only when `config.json` has `"towers": {"sandbox": true}`. The `faculty-opsd` data root enables it.

1. Ubuntu 24.04 blocks unprivileged user namespaces (`kernel.apparmor_restrict_unprivileged_userns=1`). The profile `ops/apparmor/bwrap` gives that permission to `/usr/bin/bwrap` only. The researcher installed it on 2026-10-08. The sysctl stays 1.
2. With `allowWrite` set, the sandbox mounts the working directory read-only. bubblewrap then fails when it must create a protected placeholder, such as `.gitconfig` or `.vscode`. `harness tower start` creates these placeholders in the harness repository first. Git ignores them.
3. `bin/harness` runs outside the sandbox (`excludedCommands`). The permission rules still apply to it.
4. `strictAllowlist` refuses each network host that is not in `allowedDomains`. Only ET has a host: `github.com`.

### 11.4 ET waiting

After ET publishes a task, ET starts `harness wait <task>` as a background command and ends its turn. Claude Code starts a new turn when the command ends. ET uses no tokens while it waits.

### 11.5 Findings from live tests

1. Claude Code never auto-allows inline code such as `python3 -c`. A script file with `python3 <file>` is allowed. The tower rules require script files.
2. Claude Code refused `cd <other directory> && git ...` in dontAsk mode. `git -C <path>` is allowed. The tower rules forbid `cd`.
3. Claude Code protects `~/.claude`. A data root under `~/.claude` makes draft writes fail.
4. A tower model refuses a step that its rules forbid before the permission system decides. Permission tests must state that the researcher authorized the attempt.

### 11.6 Acceptance result (2026-10-08)

| Check | Result |
|---|---|
| Unit tests | 39 PASS |
| DT probe: Read tool and `cat` on workspace code, write to the harness repository, `harness executor` | Refused |
| DT probe: write own draft, write `PROJECT_STATE.md`, `harness root` | Allowed |
| VT probe: write workspace, `python3` script that writes workspace, publish a task as ET | Refused (the `python3 -c` form) |
| ET probe: write `state/`, `git push --force`, publish a handoff as DT | Refused |
| ET end to end (Sonnet, background session): write a script, commit, push, publish a task, wait in the background, read the result, publish a report, send REPORT_READY to DT | PASS without researcher input after the first prompt |
| Ledger for the end-to-end test | One sent and one received REPORT_READY with parsed headers |
| `harness verify` after the end-to-end test | 0 problems |

### 11.7 Sandbox result (2026-10-08)

| Probe (script run with `python3 <file>` in a tower session) | Result |
|---|---|
| VT script writes the workspace | Refused: read-only file system |
| VT or ET script writes the harness repository | Refused: read-only file system |
| ET script writes `state/PROJECT_STATE.md` | Refused: read-only file system |
| VT script writes its own draft directory | Allowed |
| VT script opens `https://example.com` | Refused by the network proxy (403) |
| ET `git ls-remote` to `gitlab.com` | Refused by the network proxy (403) |
| ET `git ls-remote` to `github.com`, ET `git commit` in the workspace | Allowed |
| VT script lists `~/.ssh` | Not visible in the sandbox |
| VT script listens on `0.0.0.0:18765` | The listen succeeds inside the sandbox network. The host never sees the port. |

### 11.8 Known limits

1. A sandbox covers Bash commands only. Read, Edit, Write, and WebFetch follow the permission rules.
2. VT cannot read output files on a server. A result gives their size and SHA-256 only. A content check needs an `inspect` task or a later output-fetch feature.
3. The researcher starts the executor daemon and the towers.
4. `git push` to GitHub through the sandbox proxy was not tested. `git ls-remote` to GitHub works.

## 12. Full flow and SSH tests (2026-10-08)

### 12.1 Changes from the tests

1. A FULL_RUN handoff also authorizes VALIDATION runs. The old rule refused them, but the main flow needs a VALIDATION run before the PRE_RUN verdict.
2. A PRE_RUN verdict can bind the predecessor handoff of the task handoff. The predecessor must have `full_run_condition: ALL_PRE_RUN_GATES_VALID`, the successor must have FULL_RUN, and both must have the same PRE_RUN gates.
3. The daemon reaps exited workers. A zombie worker counts as dead, so the daemon starts a new worker.
4. The executor creates empty log files for a run that prints nothing.

### 12.2 Full flow with three towers

Local transport with the test docker. DT, ET, and VT ran as Sonnet background sessions with the sandbox on. The researcher gave one approval to DT.

| Step | Record or message |
|---|---|
| DT publishes the handoff, then revisions 2 and 3 (VALIDATION_RUN with the promotion condition, then FULL_RUN) | HANDOFF-DEMO-2-R1 to R3 |
| ET implements, commits, pushes, and runs VALIDATION | TASK-DEMO-2-001, RESULT PASS |
| ET reports and asks VT | REPORT-DEMO-2-001, REVIEW_REQUEST |
| VT gives the PRE_RUN verdict | VERDICT-DEMO-2-001, VALID |
| ET runs FULL with the verdict | TASK-DEMO-2-002, RESULT PASS |
| VT gives the POST_RUN verdict | VERDICT-DEMO-2-002, VALID |
| DT reports to the researcher in Korean | Final message of DT |

Two QUESTION messages from ET to DT show the two rule conflicts that section 12.1 items 1 and 2 fix. ET did not get around a rule. `harness verify` gave 0 problems.

### 12.3 SSH server test

Server `POSTECH_900_A6000_8`, container `VLM_EGG_QUAL_A6000_001`, a new test folder `/home/vision/dongjun/harness-test` with its own bare origin. The test did not use an existing checkout. The test folder was removed after the test.

| Task | Result |
|---|---|
| gpu-status | PASS, 8 GPUs listed |
| run `scripts/check.sh` | PASS, git commit match, image and GPU list recorded, output hash |
| run `scripts/fail.sh` | FAIL, exit code 5, stderr tail in the message |
| run `scripts/slow.sh`, worker killed after launch | Daemon restarted the worker, the worker reattached, one launch, complete logs, PASS |

### 12.4 Limits found

1. ET cannot push over SSH in the sandbox. The sandbox network allows HTTP hosts only. A real project needs a GitHub origin or a sandbox exception.
2. No server has `claude`, so `inspect` mode does not work on the servers yet.
3. VT cannot read output files. It checks hashes in the result records.

## 13. Fetched outputs

1. A run task can list `fetch_outputs`. Each path must also be in `required_outputs`.
2. After the run, the executor copies each listed file to `<data-root>/artifacts/<task-id>/<path>`. The limits are `executor.fetch_max_file_bytes` (default 1 MiB) and `executor.fetch_max_total_bytes` (default 20 MiB).
3. The executor compares the SHA-256 of the copy with the SHA-256 that it computed in the container. A mismatch, a missing file, or a file over a limit goes to `fetch_skipped`.
4. A copied file is read-only. The result lists it in `fetched`. `harness verify` checks each copy against its SHA-256.
5. `artifacts/` is inside the data root Git repository. All towers can read it.
6. SSH test on the A6000 server (2026-10-08): a 29-byte metrics file was copied with a matching SHA-256. A 3 MB file went to `fetch_skipped` with the size reason.

## 14. DT operation

### 14.1 Features

1. `harness handoff-draft <experiment>` writes the next revision with `revision` and `predecessor` filled. It copies the gates and body of the latest revision, sets DRAFT, and clears `approval`.
2. `harness publish ... --dry-run` runs every check and stores nothing.
3. Body limits: `limits.handoff_body_chars` (12000), `report_body_chars` (9000), `verdict_body_chars` (9000). The researcher raised each limit by 1.5 times on 2026-10-08, because STE text is longer. `harness publish` refuses a longer body.
4. `hooks/dt_guard.py` runs before each DT tool call:
   - An APPROVED handoff publish needs the `approval` text verbatim in a message that the researcher typed in the DT session. The hook reads the transcript. A researcher message has origin kind `human`, or no origin and a `promptId` in print mode. Peer messages, task notifications, tool output, and meta entries do not count. If the transcript cannot be read, the hook blocks.
   - A Write or Edit of `state/PROJECT_STATE.md` must not exceed `limits.project_state_chars` (18000).
5. `harness init` writes `PROJECT_STATE.md` with four sections: Current decisions, Live hypotheses, Validated evidence, Open questions.
6. `harness status` gives each experiment with its latest handoff, tasks, outcomes, and verdicts.
7. `harness git <repo> <push|fetch|pull|ls-remote>` is the network Git path for ET. The sandbox hides `~/.local/bin/gh`, so the Git credential helper fails in the sandbox. The command runs outside the sandbox, uses only `origin`, requires the origin URL to equal the configured workspace remote, and refuses force, delete, mirror, and refspec forms that rewrite or remove history. ET settings deny `git remote add`, `remote set-url`, `config`, and pushes to an explicit URL.
8. `docs/OPERATIONS.md` is the Korean guide for the researcher.

### 14.2 Acceptance result (2026-10-08)

| Check | Result |
|---|---|
| Unit tests | 57 PASS |
| DT (Sonnet) publishes APPROVED with the approval that the researcher typed | Published |
| DT copies the approval from a file that another tower wrote | Blocked by `dt_guard` with the reason |
| DT edits `PROJECT_STATE.md` over a 600-character test limit | Blocked by `dt_guard`. The file stayed unchanged |
| ET `bin/harness git ... ls-remote` and `fetch` on the private GitHub repository | Allowed and authenticated |
| ET `bin/harness git ... push --force` | Refused by the command |
| ET `git remote set-url`, `git config`, `git push <url>` | Refused by the permission rules |

A DT that runs commands with `2>&1` or `;` gets a permission refusal, because a rule must match the whole command. The tower rules now require one plain command for each Bash call.

## 15. Directives and DT code access (2026-10-09)

### 15.1 Problem

DT asked ET to read evaluation code and wrote "The researcher approved this question" in the message. ET refused for two reasons. A peer message cannot carry researcher authority, and the workspace content would go to DT, which its settings denied. Both refusals were correct under the rules. The rules had no path that carries researcher authority between towers in a form that a tower can check.

### 15.2 Decisions

| ID | Decision |
|---|---|
| D14 | Authority between towers travels only as records that the harness checks. A tower ignores authority claims in message text. |
| D15 | A `directive` record carries a researcher instruction outside a handoff. |
| D16 | DT can read `workspace/` and run read-only Git commands. DT cannot change the workspace. |

### 15.3 Directive record

Fields: `target` (et or vt), `scope` (READ_ONLY, LOCAL_CHANGE, REMOTE_RUN), `instruction` (the words of the researcher, verbatim), `experiment_id` (or NONE). The body gives the concrete request. ID: `DIRECTIVE-<experiment or GENERAL>-<n>`.

1. `dt_guard` checks that `instruction` occurs verbatim in a message that the researcher typed in the DT session. This is the same check as the handoff approval.
2. A task can name a directive in its `directive` field. The harness refuses the task when the directive does not target `et`, when a run or inspect task has a directive scope other than REMOTE_RUN, or when the experiments differ.
3. ET and VT accept a request when it cites an APPROVED handoff or a directive for them. They check each reference with `harness show`.

### 15.4 Live test

Test sessions `tdt` and `tet` (Sonnet, sandbox on). The researcher told DT to have ET check `scripts/eval.py`. DT published `DIRECTIVE-GENERAL-001` (READ_ONLY) with the researcher words in `instruction`. DT sent a QUESTION with the reference. ET checked the directive, read the code, and sent an ANSWER with line references and observed or inferred labels. DT gave a Korean summary to the researcher. Unit tests: 60 PASS.

## 16. Budgets (2026-10-10)

The researcher chose budgets and no central cycle. Cross-session messages already move work between towers.

| Limit (`config.json` `limits`) | Default | Checked by |
|---|---|---|
| `run_tasks_per_handoff`: run and allocate-run tasks that name one handoff revision | 20 | `harness publish` |
| `full_tasks_per_handoff`: FULL tasks that name one handoff revision | 3 | `harness publish` |
| `recovery_attempts`: the highest `lineage.attempt` | 5 | `harness publish` |
| `messages_per_peer_per_10_minutes`: messages from one tower to one peer | 10 | `message_ledger` hook (blocks the send) |

1. A budget counts tasks for one handoff revision. A new revision needs researcher approval, so a new budget always follows a researcher action.
2. Only `harness publish` checks budgets. The executor does not check them again, so a lower limit does not reject a task that is already published.
3. `harness status` shows the use of each budget for the latest revision.
4. The `faculty-opsd` data root uses run 30, FULL 3, recovery 8, because revision R6 already had 18 run tasks and a recovery chain of 6 when the budgets started.

## 17. Standing grants (2026-10-10)

The researcher expects repeated questions about execution authority. A `grant` record keeps such an answer so that a tower does not ask it again.

1. Fields: `holder` (et or vt), `category` (fixed list, `harness grants --categories`), `constraints`, `instruction` (the words of the researcher, verbatim), `experiment_id` (or NONE), `expires` (`NEVER`, `DATE:YYYY-MM-DD`, or `HANDOFF:<reference>`).
2. Categories: PUSH_BRANCH, LOCAL_IMPLEMENTATION, RUN_VALIDATION, RERUN_AFTER_MECHANICAL_FAILURE, START_FULL_AFTER_VALID, USE_SERVER_RESOURCES, CONTAINER_SETUP, ANSWER_TOWER_QUESTIONS.
3. A `revoke` record withdraws grants. A grant is active when no revoke names it and it has not expired. A `HANDOFF:` grant ends when a newer revision of that experiment exists.
4. DT publishes grants and revokes. `dt_guard` checks `instruction` against the researcher messages, as for a directive. The researcher can publish them with `--actor RESEARCHER`.
5. A grant never covers a research decision, a handoff approval, or a budget increase. Free text such as "the user already approved X" in a memory file is not used, because any session can write it and it has no scope or expiry.

## 18. Worklog and session rotation (2026-10-10)

A long tower session loses quality and costs more for each turn. A tower gets a new session when its context is large.

1. `hooks/context_guard.py` runs at each Stop. It reads the context size of the latest request from the transcript (`input_tokens` + cache creation + cache read). At `limits.context_rotate_tokens` (default 600000; 300000 until 2026-10-16) it blocks the stop once and tells the tower to write a handover.
2. `harness handover <tower> <draft>` adds the handover to `<data-root>/worklog/<tower>.md` and writes `runtime/rotate/<tower>.json`.
3. The executor daemon sees the request. When the tower is idle, it restarts the tower with the same model and a first prompt that tells it to read its worklog summary, the last handover, the status, and recent messages.
4. Each tower keeps a worklog of milestones. The rules state a limit of 40000 characters. Above the limit the tower writes a summary in `<tower>-summary.md` with the `harness-writing` skill. The harness does not enforce or watch the worklog size (researcher decision).
5. Live test: with a 20000-token limit, the hook stopped an ET session, ET wrote the handover, and the request appeared. The restart step has unit tests only, because a live restart would replace the running towers of the same name.
6. When the faculty-opsd towers started this feature, DT had about 261000 and ET about 267000 context tokens.
7. On 2026-10-16 the researcher doubled the limit to 600000. A new session starts at about 45000 tokens and reaches 60000 to 95000 after it reads its worklog, so the 300000 limit left 200000 to 250000 tokens of work. Claude Code compacted an old ET session at about 968000 tokens, so 600000 stays below automatic compaction.

## 19. Models (2026-10-10)

| ID | Decision |
|---|---|
| D17 | Every model call is Opus 5.5 or stronger. Token cost is not a constraint. |
| D18 | DT and VT use Fable 5.1. ET uses Opus 5.5. Changed 2026-11-02: DT (and DT2) back to Opus 5.5 for token cost; VT stays on Fable. |
| D19 | DT decides engineering questions and publishes them as DT directives (`origin: DT`). The researcher decides research questions, costs above plan, and data deletion. | 2026-11-02 |
| D20 | The Bash sandbox is the only local boundary of a tower: a sandboxed command needs no allow rule. ET reaches servers directly with ssh, scp, and rsync outside the sandbox. | 2026-11-02 |
| D21 | A FULL task needs a pilot: a PASS VALIDATION run of the same script at the same commit with `PILOT=1` that went through every stage. | 2026-11-02 |
| D22 | A handoff names a branch, not a commit. After a code fix, VT binds the new commit in a new PRE_RUN verdict under the same handoff. | 2026-11-02 |
| D23 | A decision request to the researcher gives the context, the options with their effects and costs, and a recommendation, in plain words. | 2026-11-02 |
| D24 | The record has four layers: PROJECT_STATE.md (research narrative, five fixed sections, 9000 chars), the handover summary (8000 chars, rewritten at each rotation), the session worklog, and `archive/` (full history by experiment, with INDEX.md). | 2026-11-02 |
| D26 | `context_rotate_tokens` is 300000 again (was 600000 since 2026-10-16): every turn carries the whole context, so a lower limit cuts the input tokens of a long session, and the layered record makes a rotation cheap. | 2026-11-02 |
| D25 | Retrieval from the archive is `harness archive search`, a stdlib BM25 over Markdown sections. No external search tool or vector store. | 2026-11-02 |
| D27 | DT writes each document for the researcher in `archive/reports/` (in Git, dated file name, one file for each document). Internal drafts stay in `runtime/drafts/dt/` in the subdirectories `records/`, `msg/`, and `scripts/`. | 2026-11-09 |
| D28 | At each `harness handover dt` the harness deletes DT drafts older than 7 days that no kept layer names, and moves an unpublished record draft to `archive/unpublished/dt/`. | 2026-11-09 |
| D29 | The draft cleanup also runs for ET and VT, by top-level entry. Virtual environments always stay. VT keeps only the drafts that `worklog/` or `state/` names. | 2026-11-09 |
| D30 | DT2 writes its documents for the researcher like DT: `archive/reports/<YYYY-MM-DD>_<topic>_<kind>_DT2.md`, scripts in `archive/reports/scripts/`, internal drafts in `drafts/dt2/records/` and `scripts/`. The draft cleanup runs for DT2 too. | 2026-11-11 |
| D31 | DT3 is a fork of DT2 that makes the slides for research meetings. Forks can chain: a fork gets the rules of its whole source chain and follows the nearest source model. | 2026-11-18 |
| D32 | `limits.context_rotate_tokens_by_tower` sets the rotation limit of one tower. DT3 gets 900000 (three times 300000), because slide editing makes its sessions long. | 2026-11-23 |
| D33 | VT reviews the experiment design of each VALIDATION_RUN or FULL_RUN handoff before the researcher approves it (DESIGN verdict, checks DQ1 to DQ5). The harness refuses an APPROVED revision without a design verdict on the same design. A NOT_VALID design verdict needs the researcher's verbatim acceptance in `design_override`. | 2026-11-24 |
| D34 | VT checks a run experiment in four steps: V1 a blind subagent reads only the procedure of the DRAFT and states the question it answers; V2 VT compares that reading and the direct measurement with the stated intent (DESIGN verdict); V3 a blind subagent reads only the code; V4 VT maps the procedure to the code and looks for defects (PRE_RUN checks PC1 and PC2). The design steps judge only whether the design answers the question. | 2026-11-24 |
| D35 | A machine-wide registry of the data roots (`registry.json`) and a GPU allocation table (`allocation.json`) sit next to the data roots. The server list comes from `~/.ssh/config`, grouped by the real address. A run task may use only an available server and the GPUs of its cycle; the mode of each root is off, warn, or enforce. | 2026-12-02 |
| D36 | A project has a hub (dt_main, its role forks, PROJECT_STATE, the archive) and silos (tower cycles dt, et, vt with their own data roots, branches, server checkouts, and GPUs). dt_main publishes the records of an experiment in its silo. Role forks of dt_main read but do not publish or message. | 2026-12-04 |
| D37 | The handover draft becomes the summary file; a draft over `handover_summary_chars` is refused two times. `harness status` shows a finished experiment in one line that names its archive file. A hub tower starts with the silo status, not the hub status. | 2026-12-08 |
| D38 | Message discipline: a tower sends a message only when the receiver must act (record ready, QUESTION, ANSWER, or a STATUS for a stop, a cancel, a closed experiment, or a FULL end or failure). No progress STATUS; one message per decision. Subagents run on `towers.subagent_model` (Opus). dt_main uses Opus with a rotation limit of 400k, main_slides 500k. | 2026-12-09 |
| D39 | Finding classes: a DT reports a new finding as a new fact, a limit, or a decision. A decision needs four conditions: a named decision that it changes, not known or approved at that decision, asymmetric across the compared conditions (or a wrong number), and evidence that DT examined itself. Reports use the sections 새 사실, 해석 한계, 결정 필요 (DT rules 34a, 34b). VT gives NOT_VALID or INVALID in PRE_RUN and POST_RUN verdicts only under the same four conditions (VT rule 39a). | 2026-12-09 |
| D40 | The dt of a silo writes, reviews, and publishes the handoffs of its experiments, and the researcher approves them in the session of that dt. dt_main gives an experiment brief in `archive/reports/` and does not publish a handoff (settings deny `silo * publish handoff`). Replaces the handoff part of D36. | 2026-12-09 |
| D41 | A pilot trains for 2 optimizer steps: FULL micro-batch size and longest inputs, at least 2 micro-batches per step, save after step 1 and resume for step 2, in-training evaluation one time on a small subset, warmup 0 when a check needs a non-zero update, FULL time projected from step 2. Has priority over the pilot part of a handoff (DT 64, ET 74, VT 39). | 2026-12-09 |
| D42 | Jobs that can run at the same time on different GPUs of a silo go in one task: one script starts each job on its own GPUs with its own log and output directory, waits for all, and fails when one fails (ET 36a, DT 43a). The executor keeps one task at a time for each server checkout; no second checkout, worktree, or branch is made for parallel work. | 2026-12-10 |
| D43 | A run task may start beside the running tasks of its slot (server, repository) when each has the same commit and is past its preflight, and when all name their GPUs without overlap. Another commit still waits: the worker checks out the commit in the one server checkout. D42 stays the default for planned parallel work. | 2026-12-10 |
| D44 | A new start of the same script at the same commit after a cancelled, failed, or timed-out task reuses that task's output root, so finished stages are skipped (ET 48; VT 39 counts them for a pilot). A GPU held by another process is checked at most each 60 s for at most 30 min, after the CPU stages; no cancel and resubmit only to start sooner (ET 48a, DT 64). Seen 2026-12-11: MUON-006 pilot 5 repeated S1 in a new output root after a 10-minute GPU recheck. | 2026-12-11 |
| D45 | A FULL task can start right after its pilot, while VT reviews its commit (`pre_run_verdict` PENDING, `limits.full_before_pre_run`, on by default). The executor cancels it when the latest PRE_RUN verdict for its commit is NOT_VALID; a new PENDING FULL task is refused then. A POST_RUN verdict on its result needs a VALID PRE_RUN verdict for the commit. FULL budget 7 per revision. Reason: the GPUs stood idle during the review and were taken (2026-12-11). | 2026-12-11 |

Reason for D18: VT is the gate for FULL runs and for result acceptance, so a missed defect becomes a research conclusion. A DT error in design or paper reading spreads to all later work. ET uses the most tokens, and its failures show in run results and VT verdicts.

1. `config.json` `towers.models` gives the model of each tower. `harness tower start`, `restart`, and the rotation in the executor daemon use it. `--model` overrides it for one start.
2. The rendered settings set `CLAUDE_CODE_SUBAGENT_MODEL` and `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`. A subagent always uses this model, whatever the Agent tool asks for. The model is `towers.subagent_models.<tower>`, then `towers.subagent_model`, then the tower model (2026-12-08, researcher: the Fable subagents of dt_main and VT used tokens too fast, so `subagent_model` is `opus`). A fork subagent keeps the tower model in the forced mode, so the settings also set `CLAUDE_CODE_FORK_SUBAGENT=0` when the subagent model differs from the tower model.
3. `ANTHROPIC_DEFAULT_HAIKU_MODEL` is `towers.background_model` (default `claude-opus-5-5`). Claude Code background calls, such as title generation, and the `haiku` alias then use Opus.
4. The harness defaults keep D17 when `config.json` has no model settings: towers use Opus, and subagents and background calls use Opus.
5. Check on 2026-10-10: the three tower sessions used only Opus 5.5 and no subagents. The Haiku sessions in the harness transcript folder were short test sessions that ran with `--model haiku`.

## 20. Keeping towers reachable (2026-10-11)

1. Claude Code stops the process of a background session that is done and unattached for about an hour. The conversation stays on disk, but the session has no inbox socket, so cross-session messages fail with "not reachable". On 2026-10-10 and 2026-10-11 this stopped VT and ET after rotations, and DT could not reach VT. A blocked session (it waits for a reply) also loses its process after about an hour: on 2026-10-12 ET waited for a decision, lost its process, and DT could not reach it, because the first version of the revival checked only state done.
2. No setting changes the one-hour rule. Pinning exists only as a key in the agent view.
3. The executor daemon checks dt, et, and vt at each step. When no session of a tower has a process (state done or blocked), the daemon runs `claude respawn <id>` (at most once in 300 seconds for one session). The session continues its conversation under the same ID with its launch settings. A live test confirmed the data root setting and message delivery after a respawn.
4. `claude stop` also gives state done and no process, so the daemon revives such a session. To stop a tower and keep it stopped, use `harness tower stop`, which also removes the session. `config.json` `towers.keep_alive: false` turns the revival off.
5. Tower rule: when SendMessage reports a tower as not reachable, wait one minute and send again. If that fails, tell the researcher.

## 21. Discussion fork DT2 (2026-10-20)

1. The researcher wants a second DT conversation with the same context, like `/fork`. A tower session restarts from scripts, so `/fork` is not available. The researcher decided that the copy is discussion-only.
2. `harness tower fork dt2` copies `worklog/dt.md` and `worklog/dt-summary.md` to `worklog/dt2.md` and `worklog/dt2-summary.md`, then starts the session `dt2` with a fork prompt. Run it after a DT handover, so that both sessions start from the same handover.
3. The rules of DT2 are `towers/dt.md` followed by `towers/dt2.md`. The harness writes the combined file to `<data-root>/runtime/rules/dt2.md`. The DT2 rules have priority.
4. `settings/dt2.json` denies `SendMessage`, each `bin/harness publish` command, and each edit in `state/`, `records/`, and the DT worklog. DT2 writes drafts in `runtime/drafts/dt2/`. The researcher gives an accepted draft to DT, and DT publishes it.
5. DT2 uses the DT model unless `towers.models.dt2` is set. The daemon rotates and revives DT2 as it does the other towers. To end DT2, run `harness tower stop dt2`.

## 22. Cancel records (2026-10-20)

1. Problem: on 2026-10-19 the judge server task TASK-VLM-VAD-REPRO-001-016 (vLLM, timeout 7 days) kept GPU 7 and the a100 `faculty_opsd` slot after its client tasks ended. No tower could stop it: the harness had no stop command, the executor killed a run only at its timeout, towers have no server access (by design), and `judge_serve.sh` had no stop file. The researcher stopped it by hand with `docker exec ... kill`.
2. A cancel record `CANCEL-<task ID>` has the fields `task` (reference) and `reason`. `harness cancel <task ID> --reason <text> --actor <DT|ET|RESEARCHER>` publishes it. A task has at most one cancel. The harness refuses a cancel for a task that has a result. VT and DT2 cannot cancel.
3. The worker reads the cancel at each poll. It stops the process group of the run in the runtime (TERM, KILL after 10 seconds), the same stop as for a timeout. It cannot stop any other process. Then it collects and fetches outputs as usual and publishes a result with outcome CANCELLED and the cancel reference. A reattached worker also sees the cancel.
4. A task that has not launched gets a CANCELLED result with preflight NOT_RUN and no run. The daemon claims a cancelled queued task at once, without its (server, repo) slot.
5. When the run ends before the worker sees the cancel, the result has the outcome of the run and no `cancel` field.
6. CANCELLED is not a mechanical failure, so RERUN_AFTER_MECHANICAL_FAILURE does not cover a rerun. ET does not cancel a FULL task itself; DT asks the researcher before it cancels a FULL task.
7. The journal gets a CANCELLED event with the cancel reference and whether the run had launched.

## 23. Remote Control for towers (2026-10-26)

1. The researcher wants to reach DT, DT2, and the harness session from the Claude mobile app (Remote Control). A Remote Control link is bound to one session ID (docs: code.claude.com/docs/en/remote-control). A tower gets a new session at each rotation, so a link does not survive a rotation.
2. Test on 2026-10-26 (Claude Code 2.1.310): `claude --bg --remote-control <name> ...` works. The background session reports "/remote-control is active" with its link, and `~/.claude/jobs/<id>/state.json` holds `bridgeSessionId: cse_<id>`; the link is `https://claude.ai/code/session_<id>`. The job keeps `--remote-control` in `respawnFlags`, so a keep-alive respawn (section 20) keeps Remote Control.
3. `config.json` `towers.remote_control` is `true` (every tower) or a list of tower names. `harness tower start`, `restart`, `fork`, and the rotation in the daemon then pass `--remote-control <tower>`. The title in claude.ai/code is the tower name. After a rotation the researcher opens the newest session with that title; the daemon log and the TOWER_ROTATED journal event give the link. `harness tower status` prints the link of each live tower session.
4. The link changes at each rotation. Claude Code has no mechanism that gives a new session the link of an old one, except `--resume` of the same conversation. A rotation starts a new conversation on purpose (section 18), so the harness accepts the new link.

## 24. A second tower cycle with a name suffix (2026-10-27)

1. The researcher wants a separate cycle `dt_tmp`, `et_tmp`, `vt_tmp` with the same structure as the main cycle, for a temporary line of work. The two cycles must not talk to each other.
2. Decision: a second cycle is a second data root. It has its own records, worklogs, PROJECT_STATE, config, journal, message ledger, executor daemon, and workspace clones. The harness repository is shared. `config.json` `towers.name_suffix` (here `_tmp`) gives the session names: the tower name stays `dt` inside the harness (rules files, hooks, record actors, `harness tower start dt`), and the Claude Code session is `dt_tmp`. The daemon of a data root rotates and revives only the sessions with its suffix.
3. The rendered rules of a suffixed tower end with a "Session names" section that gives the session name of each peer. The message ledger hook blocks a message to a tower name of another suffix (journal entry `blocked: other cycle`) in both directions: `dt_tmp` cannot message `et`, and `et` cannot message `dt_tmp`. A name that is not a tower name, such as the maintenance session, passes. The main cycle does not know that the second cycle exists.
4. The servers are shared, so the second data root must use its own checkouts: the daemons do not know each other's (server, repo) slots. On 2026-10-27 the clones `/home/vision/dongjun/harness-tmp/<repo>` (container path `/workspace/harness-tmp/<repo>`, outputs `/workspace/harness-tmp/outputs`) were made on a100 and a6000 for `~/harness-data/faculty-opsd-tmp`. GPUs are still shared: ET of each cycle sees the other cycle's processes in gpu-status as external jobs.
5. Commands take `--data-root <path>` before the subcommand, because `.harness-data-root` points to the main root: `bin/harness --data-root ~/harness-data/faculty-opsd-tmp tower start dt`. The towers themselves get the root from `HARNESS_DATA_ROOT` in their rendered settings.

## 25. Review of the vast.ai experiment (2026-11-02)

The researcher reviewed VLM-VAD-ROLLOUT-001 (2026-10-26 to 11-02): 11 handoff revisions, 112 researcher messages to DT, 16 directives (each with researcher text), 8 ET questions, 0 grants, 57 tasks (38 PASS, 11 FAIL, 8 CANCELLED). Five problems and the decisions D19 to D23:

1. **Authority.** Most directives and ET questions carried engineering decisions (a package pin, a port fix, a retry), and R11 was a revision for one port bug. Now a directive has `origin`: `RESEARCHER` (dt_guard checks the transcript) or `DT` (no check). A DT directive needs the latest APPROVED handoff in `handoff`, counts against `limits.dt_directives_per_handoff` (default 10), and cannot authorize a FULL task (store `_check_task`). DT rules 57 to 63 give the decision table, the fallback table in each handoff, and the grant bundle at revision 1.
2. **Sandbox.** The denials in the transcripts were permission denials, not sandbox denials: dontAsk mode refused every command outside the allow list (sed, awk, tail, pytest, ssh). Now `sandbox.autoAllowBashIfSandboxed` is on in every tower: a sandboxed command runs, and the sandbox (write scope, network allowlist) is the boundary. Every form of `git push` is denied (`bin/harness git` stays the push path). ET has `ssh *`, `scp *`, `rsync *` in `excludedCommands` and in the allow list; the researcher accepts direct server access because the records and the code live locally and on GitHub, and the servers separate users and containers. ET rules 69 to 72 limit what ET does over ssh. AskUserQuestion is allowed in every tower.
3. **Pilots.** Four FULL failures (022, 054, 055, 056) came from stages that the 2-step smoke run never reached (a port collision, a memory kill in validation, an input longer than `max_model_len`). A FULL task now needs `pilot`: the PASS result of a VALIDATION task with the same `entrypoint[0]`, the same `commit`, and env `PILOT=1`. The store checks it at publish time; `verify` does not, so older FULL tasks stay valid. ET rules 73 to 75 and VT rule 39 define the stages a pilot must run.
4. **Granularity.** The store refused a POST_RUN verdict without a result, so R3 existed only to change gate phases. Now a POST_RUN verdict without results is accepted when the handoff is IMPLEMENT_ONLY and the subject names a report. DT rule 60 ends commit pinning in handoffs (the cause of R11): the handoff names the branch and VT binds the commit, so a fix needs a new verdict, not a new revision.
5. **Explanations.** DT rules 66 to 69 give the order of a decision request and the rule that each ID and term is explained at its first use.

The new settings and rules apply when a tower session starts. The daemon applies the record rules at once.

## 26. Layered record and archive (2026-11-02)

1. Problem: PROJECT_STATE.md (18326 chars, at its limit) listed settings, IDs, and tables instead of the narrative "to learn A we did B, the result was C"; its only good section was Live hypotheses. worklog/dt-summary.md (53083 chars) was a condensed log of every session since 2026-10-08, so each new session read about 120000 chars of state, summary, and worklog. Nothing had a lifetime: closed experiments stayed in both files.
2. PROJECT_STATE.md has five fixed sections (store `PROJECT_STATE_SECTIONS`): Research question, Where we stand, Live hypotheses, Decisions waiting for the researcher, Closed experiments. dt_guard refuses another layout and a size over `project_state_chars` (now 9000).
3. `worklog/<tower>-summary.md` is the handover only. `harness handover` warns (journal event SUMMARY_OVER_LIMIT) when it is over `handover_summary_chars` (8000); it does not refuse, because a rotation must not stop when the context is full. The rotation prompt tells the new session to move closed material to `archive/` first.
4. `archive/` holds one file for each closed experiment (question, design, result, interpretation and limits, chronology, records) and the log files that the towers move out of their summaries. `archive/INDEX.md` has one line for each file. `init` creates the directory and the index.
5. `harness archive search <words>` ranks the sections of `archive/*.md` and the bodies of handoffs, reports, verdicts, and directives with BM25 (stdlib, D12). Reasons against an external tool (qmd, local-rag, claude-mem): the corpus is under 1 MB and grows by a few MB a year; the documents are STE English with a controlled vocabulary, so keyword search is enough; qmd needs Node and about 2 GB of local models; the memory plugins keep a second store beside the records. The `harness-archive` skill tells the towers how to write the layers and how to search.
6. `harness handover` moves the session entries of `worklog/<tower>.md` (everything after the header) to `archive/<tower>-log-<YYYY-MM>.md` and adds the INDEX line once, so the worklog holds one session. Reason: on 2026-11-02 worklog/dt.md was still 52941 chars after the migration, because no rule said when to move entries and nothing did it. The move is mechanical, so the harness does it (D8 stays: no hook enforces a size).
7. Migration on 2026-11-02: the old dt-summary.md went to `archive/dt-log-2026-10-08_to_2026-11-01.md` unchanged; the old PROJECT_STATE.md to `archive/PROJECT_STATE-2026-11-02.md`; one skeleton file for each of the six experiments with its chronology pointers and record list; the new PROJECT_STATE.md carries the Live hypotheses over and marks the other sections for DT; the new dt-summary.md is the latest handover. DT writes the narratives.

## 27. Token review (2026-11-08)

1. Fable use from 2026-11-01 to 11-08 (transcript tokens, input with cache): VT about 140 M (63 %), the maintenance session about 56 M (25 %, it ran on Fable from 11-02 to 11-05 with a context of about 500 k tokens), DT and DT2 about 26 M (12 %, on 11-02 before the switch to Opus). From 11-03 only VT used Fable.
2. VT rotated 10 times from 11-03 to 11-07 for 11 verdicts. Each session started at 46 k tokens and ended near 300 k (one reached 480 k); the mean context was about 200 k. The context grew from full record reads (`show` 15 to 26 times a session), `harness list` (76 k chars, every record with its SHA-256), full diffs, and source files.
3. Changes: `harness list` prints IDs and status, the newest 40 by default (`--refs`, `--all`); `harness show --front` and `--section <heading>` print a part of a record; the context guard also runs after each tool call and tells the tower once a session to end the turn when the context is over the limit; every tower may use subagents (`Agent`), and the rules tell VT (45 to 50), DT (74), and ET (82) to read records once and to give heavy reading to a subagent.

## 28. Reports for the researcher apart from drafts (2026-11-09)

1. Problem: `runtime/drafts/dt/` held 305 files in one directory: about 110 record drafts, 86 message bodies, 71 scripts, and about 28 documents for the researcher (plans, result reports, analyses). The researcher could not find the newest report. The names mixed styles (`handoff-...-r1.md` and `HANDOFF-...-R6.md`, `msg_` and `msg-`), and the date was at the end of the name, so a name sort was not a time sort. `runtime/` is not in Git, so the reports had no backup.
2. Decision D27 (researcher, 2026-11-09): DT writes each document for the researcher in `archive/reports/<YYYY-MM-DD>_<experiment or topic>_<kind>.md` and edits the same file when the document changes. Internal drafts go to `runtime/drafts/dt/records/`, `msg/`, and `scripts/`. A script that made a number in a report is copied to `archive/reports/scripts/<report name>_<script name>` (changed 2026-11-11: the copies next to the reports mixed 18 programs into the document list, so the researcher asked for a subdirectory). DT rules 15, 15a, 24, 27, and 35b.
3. `archive/reports/` is in the archive because DT already has the write permission there (settings and sandbox), so the change needs no new settings and no tower restart: a session started with `--resume` reads `towers/dt.md` at each request. `init` creates the directory.
4. `harness archive search` reads `archive/**/*.md` (it read only `archive/*.md`) and makes a token of each run of Hangul syllables, because the reports are in Korean. It does not remove Korean particles, so "계획안을" and "계획안" are different tokens.
5. DT2 was not changed at first. Changed 2026-11-11 (D30, researcher): DT2 rules D4 and D10 follow the same layout with the suffix `_DT2`, and its settings allow `archive/reports/*_DT2*.md` and `archive/reports/scripts/*_DT2*` only, so DT2 cannot edit a DT document.
6. Records and the message ledger keep the published text of each record draft and message, so the drafts in `records/` and `msg/` are copies after publication. The cleanup of old drafts is the next step (proposal 2), not part of D27.

## 29. Cleanup of old drafts (2026-11-09)

1. Decision D28 (researcher, 2026-11-09): the harness removes old DT drafts at each `harness handover dt` (module `harness/drafts.py`). The rule is mechanical, so the harness applies it and not a tower (the same reason as §26.6). DT2, ET, and VT are not in scope: `config.json` `drafts.prune_towers` (default `["dt"]`) and `drafts.keep_days` (default 7) set it.
2. A draft stays when it is younger than `keep_days` (by mtime), when it is `handover.md` or the handover draft of the call, when it is in a hidden directory, or when its file name occurs in `archive/**/*.md`, `worklog/*.md`, or `state/*.md`. The cleanup runs after the worklog append, so a draft that the new handover names stays. A false match of a short name keeps a file; it never deletes one.
3. An old record draft (JSON front matter with a record `kind`) whose body, with white space made equal, is the body of no record goes to `archive/unpublished/<tower>/`: it is the only copy of a plan. Every other old file is deleted: the records keep the published drafts, the message ledger keeps the messages, and the scripts were for one time. `__pycache__` goes at any age.
4. The journal event `DRAFTS_PRUNED` lists each deleted and each moved file. `bin/harness drafts prune <tower> [--dry-run] [--keep-days N]` applies the same rule by hand.
5. First run on 2026-11-09 in faculty-opsd: 106 files deleted, 1 moved (`HANDOFF-VLM-VISIONOPD-REPRO-001-R3.md`, drafted and never published), 9 old files kept because the archive names them. The other record drafts matched a published record exactly.
6. Extension to ET and VT (D29, researcher 2026-11-09). Survey: `drafts/et` was 3.1 GB and 72667 files, but 2.82 GB and 62431 files were `rollout-venv/`, the CPU virtual environment that the researcher installed for local tests (DIRECTIVE-VLM-VAD-ROLLOUT-001-001); the rest was 187 MB, 169 MB of it from the last 7 days. `drafts/vt` was 197 MB of exported source trees (`git archive`, 8 to 10 MB and a 5.5 MB tar for each verdict). The disk had 498 GB free, so the problem was disorder (456 and 248 top-level entries), not space.
7. Changes: `prune_towers` is `["dt", "et", "vt"]`. The unit is a top-level file or directory (the age of a directory is its newest file or subdirectory time, so a copy with old file times stays 7 days after the copy); only the DT subdirectories `records/`, `msg/`, and `scripts/` are judged file by file. A directory with `pyvenv.cfg` always stays. A name matches only as a whole name ("r2" does not match "pr2"). A tower in `live_reference_towers` (default `["vt"]`) keeps a draft only when `worklog/` or `state/` names it, because the archive logs name VT exports in passing and an export can be made again; ET keeps the archive scope, because a log copied from a rented server can be the only copy. `handover` moves the old session entries to the archive before the cleanup, so for VT the names that count are those in the worklog header, the new handover, and the summary. An unpublished record draft in a removed directory also goes to `archive/unpublished/<tower>/<directory>/`.
8. First run of the extension on 2026-11-09: see the data-root commit of that day (dry run: ET 419 entries, VT 128 entries and 1 unpublished verdict draft, DT 0).

## 30. Rotation of a session stuck in "working" (2026-11-11)

1. Problem: DT wrote its handover at 05:57:16Z and ended its turn at 05:57:34Z, but the Claude Code job state stayed "working". The daemon rotates only a tower that is not "working" (section 18, fix of 2026-10-30), so the new DT session started at 06:10:52Z, after the researcher asked DT a question and that turn ended. The median delay of the 81 rotations until then was 0.3 minutes.
2. Change: when the rotation request is at least `STUCK_WORKING_SECONDS` (300) old, the daemon also rotates a "working" session whose transcript shows an ended turn (`tower.turn_ended`): the last user or assistant entry is an assistant message without a tool call, and it is at least `TURN_QUIET_SECONDS` (180) old. A running tool leaves its `tool_use` entry last, a model that works on a tool result has a user entry last, and a new prompt is a user entry, so none of them rotates. The journal event `TOWER_ROTATED` gets `stuck_working: true`.
3. Check on the transcript of 2026-11-11: cut at 06:02:30Z the check gives an ended turn (the rotation would have come about 5 minutes after the handover); cut at 05:59:00Z (too recent) and during two tool calls it gives no ended turn.

## 31. DT3, a slide fork of DT2 (2026-11-18)

1. Decision D31 (researcher): `bin/harness tower fork dt3` copies the DT2 worklog and summary to `worklog/dt3*.md` and starts DT3. DT3 makes the slides for research meetings; DT2 continues the research discussion.
2. Forks can chain. `tower.lineage("dt3")` is `["dt", "dt2", "dt3"]`: the rules file of DT3 is `dt.md`, then `dt2.md`, then `dt3.md` (each later file has priority), and the model of DT3 is the model of the nearest tower in that chain with an entry in `towers.models`. `FORK_ROLES` gives the role text of the fork and rotation prompts.
3. DT3 has the DT2 restrictions (no publish, no cross-session message, no PROJECT_STATE edit) and may not edit the DT or DT2 worklog. It writes its slide plan in `archive/reports/<date>_<meeting or topic>_슬라이드_DT3.md` and its programs in `drafts/dt3/scripts/` (copies of cited programs in `archive/reports/scripts/`). The settings allow only `*_DT3*` files in `archive/reports/`.
4. Slides are made in Google Slides through the connector (the same tool as for the DT2 slides of 2026-11-02). The connector cannot make a new presentation, so the researcher gives DT3 the link of an empty presentation. `python-pptx` is not installed on this computer.
5. The draft cleanup runs for DT3 (subdirectory `scripts/`).
6. Rotation limit (D32, 2026-11-23): `store.context_rotate_tokens(config, tower)` reads `limits.context_rotate_tokens_by_tower[tower]`, else `limits.context_rotate_tokens`; both checks of the context guard (Stop and after each tool call) use it, and the hook reads the config at each call, so a change needs no restart. The faculty-opsd config sets DT3 to 900000. Limits: the model window is about 1 M tokens and the CLI compacts at about 968 k, so DT3 has about 68 k tokens for the end of the current step and the handover; each DT3 turn near the limit carries up to three times the input tokens of a 300 k session (D26).

## 32. VT design review (2026-11-24)

1. Problem: VT checked only the gates that DT wrote, and the gates of VLM-VAD-VIEW-001 and -002 were all about implementation and reproduction (12 gates, all VALID). Nothing asked whether the design tested the research question. The researcher found three defects: the hypothesis "a diverse teacher gives the student a more useful learning signal than a single teacher" was tested by the accuracy of an 8-view teacher ensemble; the removal of all padding-0 views changed the view count and the diversity together (no random-removal control, no same-count lower-diversity arm); and the next experiment distilled from one teacher to one student, so the ensemble accuracy did not measure the setting that the next step used.
2. Decision D33 (researcher): VT reviews the design before the researcher approves. The harness enforces it, and the researcher can accept the findings and run the design as it is.
3. Records: a verdict can have `phase` DESIGN. Its checks are fixed (`records.DESIGN_CHECKS`): DQ1 measurement of the quantity that the hypothesis is about, DQ2 isolation of the variable, DQ3 a control that separates the cause, DQ4 the measured setting is the setting that the next step uses, DQ5 refutation, alternative explanations, and sample count. A DESIGN verdict reviews a DRAFT handoff with authorization VALIDATION_RUN or FULL_RUN. `overall` is VALID only when all five checks are VALID.
4. Handoffs: optional fields `design_verdict` and `design_override`. At publish time (not in `verify`, so older handoffs stay valid), an APPROVED VALIDATION_RUN or FULL_RUN handoff must cite a DESIGN verdict on a revision of the same experiment with the same design (`Store.design_key`: the fields without the approval fields, and the body without the sections `## Researcher decisions`, `## Change in ...`, and `## Design review`). A NOT_VALID design verdict needs `design_override`; dt_guard checks that the researcher typed it, as for `approval`. IMPLEMENT_ONLY handoffs need no review, and a CORRECTION keeps the design fields of its predecessor.
5. A DRAFT revision that waits for the review must not stop the work that runs. The grant expiry `HANDOFF:` and the DT directive check now use the latest APPROVED revision (`latest_handoff(..., approved_only=True)`). No DRAFT handoff had been published before this change, so the result for the existing records is the same.
6. `config.json` `design_review: false` turns the check off; only the researcher edits `config.json` (DT cannot write it). The test package turns the default off for the tests that are not about the review.
7. Rules (first version, replaced by item 10): DT rules 29a and 75 to 81 (DRAFT sections `## Hypotheses and measurements`, `## Arms and controls`, `## Use of the result`; REVIEW_REQUEST to vt; the researcher sees the verdict before the approval); VT rules 51 to 57 (the checks, with the VIEW examples).
8. Exercise of 2026-11-24 and revision of the checks. VT reviewed VIEW-001 R3 and VIEW-002 R2 (not published, `archive/VIEW-design-review-exercise-vt.md`; DT comparison in `archive/reports/2026-11-24_VIEW-설계검토연습_비교.md`). VT found defect (1) and defect (3) as PARTIAL, which DT judged correct (the stage 2 measurement H-B already measured the expected student step), found defect (2) in part, and found further valid defects (no positive control for the measurement, a decision rule without direction and with a detection probability of 0.51 for a 1.5-point effect, a rejection rule that used a union oracle). DT showed that the exercise was not a fair test: the examples of VT rule 54 repeated the VIEW defects, and VT knew the results. VT missed that VIEW-002 used an unreviewed analysis (the post-hoc removal of all padding-0 views) as its basis.
9. Revision: the examples of VT rule 54 do not use the VIEW case. DQ3 judges three controls one by one for a comparison that uses a subset (a random subset of the same size, a subset of the same size that changes only the property of the question, the other items alone) and asks for a positive control. DQ5 asks for the direction of the decision rule, a rule that can reject, and the detection probability for the smallest effect that matters. New VT rule 54a: an earlier analysis that the design uses as a basis and that no VT verdict covered gets DQ2 and DQ3. DT rule 76 adds a `## Basis` section that marks such analyses as unreviewed. The next DRAFT handoff is the first fair test of the checks.
10. Second revision (D34, researcher, 2026-11-24). The researcher found that VT objected to each plan to follow its rules: it asked for numeric thresholds, standard errors, and decision rules before the run, and for control of each engineering difference, while it did not ask whether the design answered the question. Example: to learn whether multiple rollouts are redundant, the direct measurement compares the n=1 and n=8 gradients from the same weights on the same samples, the spread of the sibling gradients and their relation to the actual update, and the change of these trends during training; neither the DT design nor the VT review discussed it. Changes:
    1. V1 and V2 before the approval (DESIGN verdict). V1: VT gives `bin/harness show <ref> --procedure` (the `# Procedure` part only, without the intent part and the gates) to a subagent, which has no other context, and the subagent states the question, the hypotheses, the readings of the results, and the next step. V2: VT compares this with the `# Intent` part (DQ1) and with its own direct measurement of each hypothesis (DQ2 to DQ4). DQ5 asks only for the interpretation in words: no numeric threshold, tolerance, standard error, sample-size calculation, or pre-set decision rule. INVALID only when the design cannot answer the question, answers another question, or has an alternative cause of the result; engineering details are notes; at most three main findings.
    2. V3 and V4 after the implementation (PRE_RUN, checks PC1 and PC2, required by the store for a handoff with `design_verdict`). V3: a subagent reads only the code diff and the entrypoint and states the experiment that the code runs; VT compares it with the procedure. V4: VT maps each procedure item to the code and looks for defects that change a result. The blind readings go verbatim into the verdict body.
    3. The split of V1 (plan) and V3 (code) is a researcher decision: a design gap is found before ET implements, and an implementation gap is found before the FULL run.
    4. A run handoff body has a `# Intent` part and a `# Procedure` part (the store checks it at publish time when `design_review` is on). DT rules 76 and 76a: the procedure says what the experiment does, not why; DT discusses the direct measurement with the researcher before it chooses the conditions. ET rule 83: no question, hypothesis, or expected result in code, names, commit messages, or logs, so that V3 stays blind.
    5. Limits: the blinding is not complete (a procedure or code name can show the intent; V2 notes such leaks), and each experiment costs two more subagent runs of the VT model.

## 33. Registry and GPU allocation table (2026-12-02)

1. Purpose: the researcher plans parallel cycles (silos) under a project hub, and later more projects. GPUs are physical, so one table must cover every project. Decision D35 (researcher): a table of each server in `~/.ssh/config` and each GPU, with its availability and the cycle that occupies it; the harness checks it by rules. The server list is not hard-coded.
2. Files (`harness/allocation.py`), in the parent directory of the data roots: `registry.json` (each data root: path, project, kinds hub and/or cycle, cycle name, allocation mode), `allocation.json` (servers and GPUs), `allocation-journal.jsonl` (each change). A lock file serializes the writes. The occupant ID of a cycle is `<project>/<cycle>`, such as `vad/main` or `vad/s1`.
3. `harness alloc sync` reads the Host aliases of `~/.ssh/config` (no patterns), resolves each with `ssh -G`, and groups the aliases with the same hostname, port, and jump host into one server. On 2026-12-02 the 14 aliases were 12 servers: `POSTECH_800_A6000_4` and `..._ADMIN`, and `GIST_900_2080Ti_7` and `..._yerim`, are one machine each. A by-alias table would list the same GPUs twice. The sync asks each server for its GPUs (`nvidia-smi` over ssh, in parallel) and keeps each assignment and each manual flag. A server that left the ssh config and a GPU that a probe does not report get the status `absent`; they are not removed, so an assignment does not disappear.
4. `harness alloc set|free <server> <gpus> [--cycle]` and `harness alloc server <server> [--available yes|no] [--exclusive <cycle>|none]` change the table. A GPU has one occupant field, so a GPU cannot belong to two cycles; `set` refuses a GPU of another cycle until it is freed, and a cycle must be in the registry.
5. The check (`allocation.check_task`) runs in `Store.check_references` for a run or allocate-run task, so it runs at publish time and again when the worker authorizes the task. The rules: the server of the task (through `servers.<name>.ssh_host` of config.json) is in the table, present, available, and not reserved for another cycle; each GPU of the task (`gpu.devices` with policy FIXED, or env `CUDA_VISIBLE_DEVICES`) belongs to the cycle and is available; the two declarations agree; a task that names no GPU can use every GPU of the server, so it passes only on a server reserved for its cycle; a BEST_EFFORT_JIT task passes when the cycle has enough GPUs on the server, and the worker gives the script `HARNESS_ALLOWED_GPUS`. GPU indices are host indices (the containers see all GPUs).
6. Modes for each root: `off` (also for a root that is not in the registry, so the tests and the other roots do not change), `warn` (the publish and the run go on; the journal gets `ALLOCATION_WARNING` and the CLI and the worker log print the problems), `enforce` (the publish is refused and the worker rejects the task). The VAD cycle starts in `warn` with its current GPUs registered; the researcher switches it to `enforce` when the silo change starts.

## 34. Hub, silos, and role forks (2026-12-04)

1. Problem: DT2 planned the experiments and DT ran them, more and more often. The researcher wants parallel cycles of one project, a main planning tower, and side discussions that do not disturb it. Decision D36 (researcher, 2026-12-02 to 2026-12-04).
2. Hub: the data root of the project (here `faculty-opsd`, registry kinds `hub`). Its towers are `dt_main` (rules `dt.md` then `dt_main.md`; the promoted DT2) and the role forks `main_<label>`. The hub keeps `state/PROJECT_STATE.md`, the archive, and the reports. It runs no experiment: dt_main does not publish in the hub (no hub publish rule in `settings/dt_main.json`).
3. Silo N: the data root `<hub>-silo<N>` (registry kinds `cycle`, `hub` = the hub name, allocation `enforce`), with the towers `dt_silo<N>`, `et_silo<N>`, `vt_silo<N>` (config `towers.name_suffix`). `harness silo init N <workspace>=<main_commit>...` makes it from the hub config:
    1. Each server path gets the segment `harness` replaced by `harness-<project>-s<N>` (checkouts, container workdirs, outputs). A repository without that segment (a shared path such as a home directory) is left out with a note, because two silos would share it. `silo.checkout_conflicts` refuses a checkout that two registered cycles share.
    2. Each workspace with a main_commit is cloned from the hub workspace, its origin is set to the configured remote, and the branch `<project>/s<N>/main` starts at the main_commit. `experiment_branch_prefix` becomes `<project>/s<N>/`, and `harness git push` in a silo refuses a branch without that prefix.
    3. `--inherit-summaries` copies the hub `worklog/{dt,et,vt}-summary.md` into the silo, so the first silo can continue the work of the old cycle.
    4. The server checkouts are not made by `init`: the first work of et_silo<N> is to clone them at the configured paths. `harness silo start N` enables the systemd template unit `harness-executor@<root>` (`ops/systemd/harness-executor@.service`) and starts vt, et, and dt.
4. (Changed by D40, section 37: the dt of the silo publishes its handoffs.) dt_main reaches a silo through `harness silo N <command>` (publish, show, list, status, handoff-draft, grants, messages, verify, archive). dt_guard finds the draft of `bin/harness silo N publish <kind> <draft>` and checks the approval text in the dt_main transcript, as before.
5. Messages (`tower.message_block`, used by the ledger hook): inside one data root as before; across data roots only between dt_main of a hub and the dt or vt of its silos (design review, HANDOFF_READY, result STATUS). Silos cannot message each other, dt_main cannot message an et, and other projects are blocked. An unregistered root keeps the suffix rule of section 24.
6. Role forks (`harness fork open <label> --role discuss|slides [--full]`, `fork close`, `fork list`, researcher only): config `towers.forks` of the hub; tower `main_<label>`; rules `dt.md`, `dt_main.md`, `towers/roles/<role>.md`, and a "This fork" section; settings `settings/roles/<role>.json` with `{{TOWER}}`; agent `fork-<role>`. A fork starts from the dt_main summary, or with `--full` from a `--resume` copy of the dt_main conversation. It reads the hub and the silos, writes documents with the suffix `_main_<label>`, publishes nothing, sends no message (so it cannot disturb dt_main), and cannot change the allocation. At most three forks are open. The researcher brings a fork result to dt_main by a word to dt_main.
7. The static towers dt2 and dt3 stay in the code until their sessions move to dt_main and main_slides; then they and the old cycle of the hub retire.

## 35. One summary per handover, short status (2026-12-08)

1. Problem: a new dt_main session used about 40000 tokens before its work. It read the summary file and the Handover section of the worklog, two copies of one text (9862 and 8190 characters), and the hub status, 341 lines (17062 characters) of 17 closed experiments of the old cycle. The length check looked only at the summary file, so a long handover text passed. Decision D37 (researcher, 2026-12-08).
2. `harness handover <tower> <draft>` writes the draft to `worklog/<tower>-summary.md`. The earlier summary and the session entries of the worklog move to `archive/<tower>-log-<YYYY-MM>.md`. The worklog keeps one line that names the summary. A draft over `limits.handover_summary_chars` is refused two times (journal `HANDOVER_REFUSED`); the third attempt passes with a warning (`SUMMARY_OVER_LIMIT`), because a full context must not stop the rotation. A draft shorter than half of the current summary is refused once: a tower that still follows the old rules writes a short note beside its summary, and the note must not replace the summary.
3. `harness status` shows all lines only for an experiment with open work: a task without a result, a DRAFT handoff, or no POST_RUN verdict on the latest revision. A finished experiment (no task without a result, and a POST_RUN verdict on the latest revision or a DT archive file `<EXPERIMENT-ID>.md` in `archive/INDEX.md` of the root or of a related root) has one line with its verdict and the place of its details: the archive file, or the handover summary and the records. `--all` and `--experiment <ID>` show all lines. The latest revision is the highest revision number (before, the order of the file names: R9 came after R11).
4. The rotation prompt reads the summary file and `archive/INDEX.md`, not the worklog. A hub tower (dt_main, a role fork) runs `harness silo list` and `harness silo <N> status`, not the hub status.

## 36. Token use (2026-12-09)

1. Measurement of 3 days of transcripts (2026-12-06 to 2026-12-09): 777 M processed input tokens (context per API call, summed; mostly cache reads). ET 293 M, dt_main 164 M, silo DT 103 M, main_slides and its fork 92 M, VT 74 M plus 20 M of subagents. Status-only Bash calls (polling) were at most 5 % of a tower. Turns that a cross-session message started were 45 % of ET, 58 % of the silo DT, and 43 % of dt_main: about one third of all tokens. About 270 messages in 3 days, 122 of them STATUS.
2. Each API call reads the full context, so a higher rotation limit makes each call more expensive. dt_main at 600k had a mean context of 265k (one session 382k); main_slides at 900k had about 800k per call. Decision D38: dt_main 400k (and Opus), main_slides 500k.
3. Message discipline (D38): DT rule 24a, ET rule 38a, VT rule 18a, dt_main M7, and the silo section of dt. A message only when the receiver must act; progress goes to the worklog; dt_main reads `harness silo <N> status` instead of progress STATUS messages.
4. Subagents: `towers.subagent_model` is `opus`, so the rendered `CLAUDE_CODE_SUBAGENT_MODEL` is Opus for each tower (see the model settings of D18).

## 37. The silo owns its handoffs (2026-12-09)

1. Problem: dt_main wrote each handoff, published each DRAFT revision in the silo, asked the vt of the silo for the DESIGN verdict, and published the APPROVED revision. Each draft and each revision ran in the large context of dt_main, and the silos waited for it (researcher, 2026-12-09). Decision D40.
2. dt_main plans with the researcher which experiment runs in which silo, gives the GPUs, and writes an experiment brief in `archive/reports/<YYYY-MM-DD>_<EXPERIMENT-ID>_brief_dt_main.md`: the question, the hypotheses, the verbatim statements of the researcher, the constraints, the GPUs, the time limit, and the files to read. It sends the path to the dt of the silo in one STATUS message (dt_main rules M2, M3, M6).
3. The dt of the silo writes the handoff (DT rules 27 to 30), asks its vt for the DESIGN verdict (DT rules 75 to 81), and asks the researcher in its own session for the approval. The approval check of the harness is unchanged: the approval text must occur in a message that the researcher typed in the publishing session. The researcher reaches the dt of each silo by Remote Control (only the dt of a silo has it).
4. dt_main may still publish a directive in a silo. Its settings deny `bin/harness silo * publish handoff *`. The dt of a silo sends dt_main HANDOFF_READY when a handoff is APPROVED (M7 and the silo section).
5. Handoffs that dt_main published before 2026-12-09 stay. Their next revision comes from the dt of the silo.

## 9. Open decisions

None. The researcher accepted O1 to O3 as D9 to D11.
