# Agent Toolbelt

Agent Toolbelt (`atb`) is licensed under the MIT License. It runs the software development lifecycle (SDLC) from your checkout. It takes a change from plan through implementation, testing, review, and documentation. You can choose a coding agent for each phase, and Toolbelt saves the handoffs and check results so you can resume an interrupted run.

## Get started

**Prerequisites:** Python 3.11+, [Git](https://git-scm.com/), and [pipx](https://pipx.pypa.io/). Install the coding-agent CLIs you plan to use; agent phases default to Codex. After installation, run `atb` from the checkout you want to change.

### Install with pipx

```sh
pipx install agent-toolbelt
atb --help
atb doctor
```

That command works once a release is on PyPI. Until then, install the current source from GitHub:

```sh
pipx install git+https://github.com/cmelgarejo/agent-toolbelt.git
atb doctor
```

On Windows, run `pipx ensurepath` if `atb` is not found after installation, then open a new terminal. The Windows install includes the curses compatibility package used by `atb tui`. Git and the coding-agent CLIs remain separate system tools; install the harnesses you plan to use and confirm them with `atb doctor`. macOS and Linux use Python's built-in curses support in an interactive terminal.

`pipx upgrade agent-toolbelt` updates an install that still tracks PyPI or the original Git URL. To move a Git install onto PyPI without dropping saved runs:

```sh
pipx install --force --index-url https://pypi.org/simple/ agent-toolbelt
```

Run state stays in `TOOLBELT_HOME` (the default is `~/.local/state/agent-toolbelt`), outside the pipx environment. Each checkout keeps its own `atb.toml`. After a known-good release, pin it with `pipx install 'agent-toolbelt==X.Y.Z'`. `atb --version` prints the version from the installed package metadata.

To install from a local checkout while developing, run `pipx install --force .` from its root. Publishing and recovery steps are in the [release runbook](https://github.com/cmelgarejo/agent-toolbelt/blob/main/docs/release.md).

### Download a standalone build

Tagged builds of the single-file `atb` command are built for Linux x86_64, macOS arm64 and x86_64, and Windows x86_64. The build includes Python and Toolbelt's bundled prompt, skill, and default configuration files. It does not install Git or coding-agent CLIs; install those separately for the features you use.

Git, coding-agent CLIs, and configured checks are found through the host's `PATH` and use its credentials and environment settings. The standalone command restores the host library lookup settings when it starts those external programs.

Open the tagged run in [Standalone binaries workflow](https://github.com/cmelgarejo/agent-toolbelt/actions/workflows/standalone.yml), then download the artifact for your operating system and architecture. Each artifact contains an archive and a `.sha256` checksum file. These are workflow artifacts, not GitHub Release assets; no release is published automatically.

On Linux and macOS, extract the `.tar.gz` archive and run `./atb`. On Windows, extract the `.zip` archive and run `.\\atb.exe`. The CLI supports the same commands as the Python install. A project-local `atb.toml` still overrides the bundled default.

Verify the archive checksum before extracting. For the Linux archive, run `sha256sum -c agent-toolbelt-linux-x86_64.tar.gz.sha256`; on macOS, run `shasum -a 256 -c agent-toolbelt-macos-arm64.tar.gz.sha256` (or use the x86_64 filename). On Windows, compare the digest in `agent-toolbelt-windows-x86_64.zip.sha256` with `(Get-FileHash agent-toolbelt-windows-x86_64.zip -Algorithm SHA256).Hash` in PowerShell (case-insensitive). macOS builds are unsigned and not notarized, so Gatekeeper may warn when they are first opened. Linux builds target x86_64 systems with glibc 2.35 or newer.

You can also use the existing source launcher by defining `atb() { python3 -B /path/to/agent-toolbelt/toolbelt.py "$@"; }` in a POSIX shell.

```sh
atb sdlc "Add a health endpoint for the worker" --check 'python3 -m unittest'
```

Use your project's test command in `--check`. Toolbelt prints a run ID when it starts. Use `atb status <run-id>` to check progress and `atb resume <run-id>` to continue from the pending phase. Use `atb resume <run-id> --prompt` to print a pending agent prompt for manual execution.

### Check your local setup

```sh
atb doctor --harness agy --harness opencode --harness pi --harness codex
```

`atb doctor` checks Python and runs Git and each selected harness with `--version`. Omit the harness flags to check the project's configured harnesses and the Codex default for unconfigured phases. Use `--repo` to check another checkout. If you check Pi, the command also shows the Node version on your PATH for troubleshooting. The probes test startup. Provider authentication is checked when an agent runs.

### Run in an isolated Git worktree

```sh
atb sdlc "Add a health endpoint for the worker" --worktree --check 'python3 -B -m unittest'
```

`atb sdlc` and `atb workflow` accept `--worktree`. Toolbelt creates branch `atb/<run-id>` at the source checkout's committed HEAD and places the new checkout under `TOOLBELT_HOME/worktrees`. Commit any configuration the run needs before starting. Local edits and untracked files stay in the original checkout.

Use `atb status <run-id>` to find the branch and path. Resume with the same `TOOLBELT_HOME` to reuse that worktree and its partial changes. Toolbelt keeps the branch and checkout after completion for inspection and publication.

## What happens in an SDLC run

| Phase | What happens | What Toolbelt records |
|---|---|---|
| `plan` | An agent inspects the checkout and proposes how to meet the request. | Implementation steps, affected paths, and checks to run. |
| `implement` | An agent applies the plan in the checkout. | Changed paths, checks the agent ran, and open issues. |
| `test` | Toolbelt runs the configured test command independently. | Exit code, command output, and checkout fingerprints before and after the command. |
| `review` | An agent reviews the diff against the request and acceptance criteria. | Findings and a `pass` or `repair` verdict. |
| `document` | An agent uses the diff and phase evidence to write up the change. | Markdown in the final handoff. |

Find the documentation handoff's log ID in `atb status <run-id> --events` and read it with `atb status <run-id> --log <log-id>`. Commit and publish the changes when you're ready.

### Approve a plan or design before implementation

Use `--human-review` to pause an SDLC run after saving its plan. The `sdlc-design` workflow adds a design phase and, with the same flag, pauses again after saving the proposed design.

```sh
atb workflow sdlc-design "Add a health endpoint" --human-review --worktree --check 'python3 -m unittest'
atb report "$RUN"
atb status "$RUN" --log "$LOG"
atb approve "$RUN" --log "$LOG"
atb resume "$RUN"
```

Copy the run ID and pending handoff log ID from ATB. An approval applies to that exact handoff. `atb approve` records the decision and advances the saved phase. `atb resume` runs the next phase. While ATB waits, automatic execution exits with code 3. Repeat the review and approval commands for the design if the workflow includes one. Omitting the flag runs the usual automatic workflow.

Run the approval tests locally with `python3 -B -m unittest test_workflow.WorkflowTest.test_human_review_waits_for_exact_plan_and_design test_workflow.WorkflowTest.test_optional_human_review_on_standard_sdlc`.

### Read a run from OpenMausBot, OpenBot, or Rakazo

The [local MCP bridge](integrations/bots/README.md) lets a bot read one run's status and the plan or design awaiting approval. Record approvals in the Toolbelt CLI.

### Read or export a run report

```sh
atb report "$RUN"
atb report "$RUN" > run-report.md
```

Use the same `TOOLBELT_HOME` as the original run. The Markdown report shows the current phase, how to resume, the branch and worktree, handoffs, check results, time and token usage, and any documentation the run produced. It also works with runs created before the report command was added.

### Browse runs in the terminal

```sh
atb tui --theme midnight --language en
atb tui --all
```

Run `atb tui` in an interactive terminal with Python curses support (110 columns × 26 rows or wider for the dashboard layout). It opens the current project's runs. Use `--repo` for another checkout or `--all` for every project in the same state directory.

In the wide dashboard you see the **work queue**, the selected run's SDLC **phase**, **observed roles**, compact **phase metrics**, and **recent activity**. Use **↑/↓** or `j`/`k` to change the selection; **Enter** opens run activity; **`p`** opens the rendered Markdown report; **`v`** cycles views; **`/`** searches by request or run ID; **`q`** quits. In activity, scroll to an execution row and press Enter to inspect execution, attempt, work, parent, event references, and reported metrics; use left/right to switch executions. Use `m` for archive, restore, or move-to-trash (trash asks for confirmation), `f` to cycle the role filter, `r` to refresh and fetch new events incrementally, **`w`** to start or stop the local web serve for the current checkout, and Esc to go back or cancel a menu. An execution with a start event but no finish shows liveness as unknown.

The TUI and web client screenshots use the same sample notes project.

![TUI dashboard: work queue, phase, roles, metrics, and activity](docs/images/tui-dashboard.png)

![TUI run activity: roles and recent journal events](docs/images/tui-activity.png)

![TUI Markdown report for the selected run](docs/images/tui-report.png)

The TUI can launch new tasks, edit `atb.toml`, and pause, stop, or resume workers it started. Use `atb resume` to continue a run from the CLI or `atb pr` to prepare its changes for publication.

### Serve a local web API

```sh
atb serve --repo . --port 8765
```

`atb serve` binds only to `127.0.0.1` and scopes every query to the chosen checkout plus its registered worktrees. On startup it prints the origin, the **one-time bootstrap code on its own line**, and a ready-to-copy SSH tunnel command that prefers a Tailscale IPv4 and falls back to the LAN address. Open `http://127.0.0.1:8765/` and paste the code, or use a URL with the fragment. Do not put the code in a query string or share it. From another machine, use the printed tunnel; the server still enforces loopback Host/Origin checks. You can also start and stop the same loopback server from `atb tui` with **`w`**.

The same origin serves the bundled web client (`agent_toolbelt/resources/web`) and JSON/SSE under `/api/v1`. Use the UI to switch **views** and **search** runs, open **run detail** (roles, attempts, metrics), load the **Markdown report** in a modal, start a **new task**, edit **project configuration**, and **pause**, **stop**, or **resume** workers launched by this process, plus **archive**, **restore**, or **move-to-trash** (409 responses refresh when another client changes visibility). Connection state stays visible while SSE reconnects. The UI ships English, Spanish, and Brazilian Portuguese labels; requests and reports keep their original language. Authenticated clients can call the API directly. The server never accepts free-form disk paths or shell commands, and it does not approve handoffs. Stop with **Ctrl-C** or **`w`** in the TUI; SQLite data keep working offline. Assets ship in the wheel and standalone binary with no CDN or Node runtime.

![Web client: run list and live connection state](docs/images/web-runs.png)

![Web client: run detail with roles, attempts, and phase metrics](docs/images/web-detail.png)

![Web client: loaded Markdown report](docs/images/web-report.png)

### Watch a run in Agent Virtual Office

Start [Agent Virtual Office](https://github.com/KbWen/agent-virtual-office#quick-start) locally. In a second terminal, use the run's `TOOLBELT_HOME` and ID:

```sh
atb watch "$RUN" --office http://localhost:5174
```

The office shows the current phase and recorded agent states. An interrupted attempt appears blocked until you resume the run. QA shows the independent test result, and a successful `atb pr --publish` adds a draft PR marker. The watcher sends the full saved status so previous phases remain visible after a milestone.

Use `--once` to send the saved status of an existing run and exit. Use one watcher per office instance. If the office requires a write token, set `OFFICE_API_TOKEN` in the watcher's environment. The bridge sends run IDs, phase names, statuses, and fixed milestone labels. Prompts, diffs, and logs stay in Toolbelt.

Run `watch` alongside `sdlc` or `resume` in a separate terminal. The watcher continues after the SDLC completes so it can see later PR publication. Stop it with Ctrl-C. If the office goes offline, the watcher retries while the SDLC continues separately.

### Watch a run in Pixtuoid

Use the [Pixtuoid adapter](integrations/pixtuoid/README.md) to give each Toolbelt run its own sprite alongside native coding-agent sessions. After building and starting the adapter, point a watcher at the same local directory:

```sh
atb watch "$RUN" --pixtuoid "$PIXTUOID_TEST/runs"
```

Use `--once` to display a saved run. The sprite shows the current phase, blockage and recovery, and the recorded independent test result.

### Watch a run in Pixel Agents

The [Pixel Agents adapter](integrations/pixel-agents/README.md) displays each Toolbelt run as a character in the standalone office. After starting the patched server, point the watcher at its snapshot directory:

```sh
atb watch "$RUN" --pixel-agents "$PIXEL_ROOT/runs"
```

### Find runs and publish a draft PR

```sh
atb runs
atb runs --repo /path/to/another/checkout
atb runs --view archived
atb runs --view trashed --query health
atb archive "$RUN"
atb restore "$RUN"
atb trash "$RUN" --yes
atb pr "$RUN"
atb pr "$RUN" --publish
```

`atb runs` lists visible runs for the current checkout, including its isolated worktrees. Use `--view visible|active|finished|archived|trashed` (default `visible`) and `--query TEXT` to filter by run ID or request. Use `--all` to list every project in the same state directory.

`atb archive` moves a completed or abandoned run out of the usual list. `atb restore` returns an archived run to visible, or a trashed run to archived. `atb trash` requires `--yes` and only accepts archived runs. Physical purge is out of scope so factory links, `--from` plans, publications, logs, and worktrees keep their references. Visibility uses an additive SQLite migration; older Toolbelt builds still read the original run columns.

`atb pr` previews the proposed GitHub draft and working diff without committing or contacting GitHub. Use it with a completed `atb sdlc --worktree` run started at the repository root. Publication requires a passing independent test followed by a passing review, and the checkout must match the verified tree. If you edited the result, restore the verified tree or run the SDLC again before publishing.

The preview shows the same reviewer-facing description used for a new
draft. It computes the proposed changes in a temporary index, preserving
the run checkout's staging state. Git runs configured clean filters during
this staging step, as it does during publication. The description includes
the change type, context and impact, root cause when applicable, the
solution and affected files, reproduction and test steps,
and rollout or rollback details. Toolbelt adds the recorded project check
results and review evidence separately. The PR body gives recorded
outcomes and exit codes. The local run report retains the exact commands.
The test steps in the PR description are for reviewers to run on their
own checkout. The changed-file list describes
the verified run relative to its saved base. GitHub computes the PR diff
from the selected target branch. Older runs can still publish using their
saved handoffs, with missing details identified in the description.

Review the preview before adding `--publish`. Publication requires Git push access to the GitHub `origin` and an authenticated `gh` CLI. It creates one commit on the isolated branch, pushes that branch, and opens a draft PR. The default target is `main`. Use `--base` to choose another branch. Repeating the same publication returns the existing PR URL.

### Coordinate multiple PRs for a feature

Use one saved SDLC run and worktree per subtask. Start independent subtasks
concurrently from the target branch. Start dependent work from a revision
that includes the prerequisite merges. Each run can publish its own draft
with `atb pr RUN --base main --publish` after testing and review. For example,
from the committed target revision, run these in separate terminals:

```sh
atb sdlc "Implement the feature API" --worktree --check 'python3 -B -m unittest'
atb sdlc "Document the feature configuration" --worktree --check 'python3 -B -m unittest'
```

Keep the feature plan in a JSON manifest. A task can start with no PR
registered. After review, record its PR number and full reviewed head SHA
(`gh pr view NUMBER --json headRefOid --jq .headRefOid`). For example:

```json
{
  "base": "main",
  "check": "python3 -B -m unittest",
  "tasks": {
    "api": {"pr": 42, "head": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    "docs": {},
    "ui": {"depends_on": ["api"]}
  }
}
```

```sh
atb feature status feature.json
atb feature integrate feature.json
```

The manifest records the dependency plan. GitHub supplies current PR state,
so the same command can resume after a partial integration. `status` reports
which tasks can start, which are blocked, and which registered PRs are ready.
Operate from a checkout with a GitHub `origin` and an authenticated `gh`.
Register PRs from the same repository and target branch. Mark ATB drafts ready
for review in GitHub and satisfy repository review and branch rules.

Use the PR page to confirm the reviewed head and target branch before
merging. ATB coordinates the merge order and observes completed merges.
GitHub's merge API can pin the PR head, while the base branch can still
change between an eligibility check and the merge request. The feature
commands leave the merge action to the operator in GitHub.

An eligible PR must be open and clean in GitHub, and its reviewed head
must include its prerequisite merge commits. ATB also checks that those
merges still belong to the current target history before unblocking any
dependents. If a head changes, that task and its dependents stay blocked
while independent tasks can still be evaluated. Review the new head
before updating the manifest. An out-of-order merge blocks the affected
task and its dependents. Rerun after resolving conflicts or when a
pending merge is confirmed. Status identifies the target SHA it evaluated.
If the branch moves while ATB gathers status, rerun to get a new report.

After every planned PR is merged, ATB uses GitHub ancestry to verify that
the target revision contains all merge commits. It runs the manifest's
check in a temporary detached worktree at that same SHA, including from a
shallow clone. A failed check or an incomplete feature
returns exit code 1. If the target changes during the check, rerun on the
new tip. Keep the manifest and command output with the feature handoff.

### Review an open pull request

```sh
atb pr-review 42 --harness pi > pr-42-review.md
```

Use an authenticated `gh` CLI and run the command from a clone whose `origin` points to the PR's GitHub repository. Toolbelt pins the base and head commits, ignores local replacement history, and prepares the diff in a temporary bare repository. Local Git attributes and diff settings cannot hide text changes or submodule pointers. A shallow or partial clone may fetch missing history or file objects. When the patch contains carriage returns or non-UTF-8 bytes, Toolbelt uses a JSON string to preserve the distinction. The target checkout stays on its current branch.

The command writes Markdown locally. You decide whether to post any findings to GitHub. For this command, Toolbelt disables Pi's tools and extension loading. It gives Codex a read-only sandbox, disables shell and web search, and skips the user configuration. If you explicitly choose another harness, its own configuration controls its tools. Toolbelt still asks it to review only the supplied diff.

The reviewer tries to disprove that the change meets the request. Each confirmed defect needs a severity, file and line, failing scenario, and evidence. Unconfirmed concerns go in a separate questions section. An approval must explain what the reviewer verified from the diff. Use repeatable `--criterion` flags to supply the acceptance criteria. When the PR head matches the commit recorded by `atb pr --publish`, the reviewer can reuse the saved criteria and select an available harness different from the recorded implementer.

The command exits 0 for approval, 1 for requested changes, and 2 if it can't complete a review. It requires an open PR and rejects oversized diffs instead of reviewing a partial patch.

### Inspect duration and token usage

`atb status <run-id>` summarizes elapsed milliseconds, execution count, and reported token counts under `phase_metrics`. The summary includes repeated attempts. For individual measurements, read the `attempt_finished` and check events using `--events`.

Toolbelt measures time spent running each harness or check. Codex, OpenCode, and Pi supply token counts through their structured output. `tokens: null` means that execution supplied no counts. `token_reports` tells you how many executions contributed to the phase totals. Providers account for cached and reasoning tokens differently, so compare like-for-like runs when measuring a skill's effect.

Use `atb status <run-id> --handoff` for a compact JSON snapshot with the current task, phase, attempt, configured human gates, current approval references and check evidence. Resolve a log with `atb status <run-id> --log <id>`, using the source run for an inherited plan. The normal phase prompt includes the current handoff details and failed check diagnostics. Accepting a new implementation retires the previous verification evidence from the snapshot. Use `--events` for the complete ordered JSONL journal.

`turns` counts completed Codex turns and Pi assistant messages under separate keys. `turn_reports` counts contributing executions. Partial provider streams can supply partial counts. Unsupported or unavailable counts are null. The report lists skills included in the phase prompt and the skills the agent said it applied. The optional version 1 field `"applied_skills":{"caveman":"Condensed the repair handoff"}` records that contribution; an empty object records an explicit report of none. See `attempt_started` for exact skill fingerprints. Compare like-for-like verified outcomes before attributing any savings.

## Run a first software factory sprint

`atb factory` records a durable product brief, roadmap, sprint, story IDs, and
acceptance criterion IDs in the shared `TOOLBELT_HOME` database. Brief,
roadmap, and sprint proposals are append-only versions. A changed brief makes
the prior roadmap and sprint stale. Roadmap approval is optional and off by
default; request the gate when recording a roadmap, then approve that exact
version before planning a sprint:

```sh
atb factory create brief.json --repo .
atb factory roadmap PROJECT_ID roadmap.json --require-approval
atb factory approve PROJECT_ID --version 1
atb factory sprint PROJECT_ID sprint.json
atb factory start-sprint PROJECT_ID --worktree --human-review
atb factory status PROJECT_ID
```

The brief JSON requires `title`, `problem`, and `users`; `constraints` and
`acceptance` are optional string lists. A roadmap requires `goal` and a
nonempty `milestones` list. Each sprint story requires a stable `id`, `title`,
and one or more criteria with globally unique `id`, `given`, `when`, `then`,
and a trusted shell `check` command. `atb factory revise-brief PROJECT_ID
FILE.json` records a new brief version.

`start-sprint` links the proposal to ATB's regular `sdlc-design` run. Use its
run ID with `atb status`, `atb resume`, and `atb report` as usual. `--human-review`
opts into ATB's existing plan and design approval pauses; it is off by
default. ATB rejects a second run for the same sprint version and blocks brief,
roadmap, or sprint edits while a linked run is active; resume that run before
changing the project. To retire a paused run whose criteria need correction,
use `atb factory abandon-run PROJECT_ID RUN_ID --note "why"`; active harness
invocations cannot be abandoned, and abandoned runs cannot be resumed. Record a
new sprint version to replace one. A project `sdlc-design` override must use
exactly plan, design, implement, test, review, and document in that order. The test
phase runs one command for each criterion. A criterion only
passes when its command exits zero, leaves the checkout unchanged, and the
current checkout still matches the recorded verification snapshot. Failures
return to implementation. Missing or stale evidence stays pending/stale in
`atb factory status`.

This first slice does not provide an independent specification reviewer,
delegate identity/roles, or a permission boundary that protects specifications
and QA artifacts from the implementer. It records those gates as unavailable
and keeps the overall sprint result incomplete even after criterion checks
pass. The next increments need to add specification review before design,
separate QA suite ownership and protected writes, and release approval/evidence.

`atb status <run-id> --agents` projects the event journal into observed executions. Each execution exposes a stable `work_id` (`run-id/phase`), `attempt_id` (the phase attempt slot/turn), and `execution_id` (one harness launch), along with run, phase, functional role, selected harness, optional parent ID, state, reported duration/token/turn metrics, and start/finish event IDs and timestamps. The observed subject for a Toolbelt launch is its invocation. Legacy records without a reported subject ID expose null.

Roles are derived from workflow phases (for example, `implement` is Developer, `review` is Reviewer, and `verify` is QA) and are independent of harness. Deterministic `test` and `quality` checks are not harness agents. A retry gets a new execution ID under the same work ID. Parent IDs remain null when no parent was reported. `running` means a start event has no matching finish event; liveness is unknown after interruption or process loss. These records describe Toolbelt-launched harness invocations; Harness-internal subagent telemetry requires provider support and a corresponding adapter. Older event journals are projected from their available attempt fields; missing metadata remains unknown.

## Choose or compose a workflow

The full SDLC is the starting point. If you only need a plan, quality checks, or a write-up for an existing change, choose a smaller recipe. You can also compose the available phases for workflows beyond feature development, such as investigating a migration or documenting an operational change. Recipes use the same handoffs, checks, and resume behavior.

Run `atb workflow --list` to see the built-in and project-defined names. The starter set is inspired by [Super Simple Software Factory](https://github.com/disler/super-simple-software-factory#the-twelve-starter-workflows).

| Workflow | Phases |
|---|---|
| `prompt` | One agent answers a request |
| `scout` | Explore the checkout |
| `plan` | Produce a plan |
| `build` | Implement |
| `quality` | Run configured lint, typecheck, and build commands |
| `plan-build` | Plan, implement |
| `build-test` | Implement, test |
| `build-review` | Implement, review |
| `plan-build-test` | Plan, implement, test |
| `plan-build-test-quality` | Plan, implement, test, quality |
| `document` | Document the change |
| `sdlc` | Plan, implement, test, review, document |

To reuse a plan from the same checkout, pass the first run's ID to the next recipe.

```sh
atb workflow plan "Add a health endpoint for the worker"
# Set PLAN_RUN to the run ID printed by the command above.
atb workflow build-test --from "$PLAN_RUN" --check 'python3 -m unittest'
```

### Configure project phases and checks

Add these tables to the target project's `atb.toml`. If you want to keep the bundled skills, copy the bundled file before adding the tables.

```toml
[harnesses]
plan = "agy"
implement = "opencode"
review = "pi"
document = "pi"

[checks]
test = "python3 -m unittest"
lint = "ruff check ."

[workflows]
backend = ["explore", "plan", "implement", "test", "quality", "review"]
```

Use `atb workflow backend "Describe the change"` to run the custom recipe. Agent phases default to Codex. CLI phase flags such as `--implement codex` take precedence over `[harnesses]` and `.toolbelt-harnesses.json`. `atb run <run-id> --implement codex` can override the implementation harness on a resumed run.

The recipe and command choices are saved with the run. Test commands come from `--check`, `[checks].test`, or `.toolbelt-check`, in that order. A quality phase runs the configured `lint`, `typecheck`, and `build` checks and requires at least one of them. Each command gets its own exit code, log, and before-and-after fingerprints. Use commands you trust. Direct generated artifacts outside the checkout or ignore them in Git so the checks preserve the working tree fingerprint.

When a check fails or a reviewer requests repairs, a recipe with an earlier implementation phase returns there with the recorded evidence. The default is one automatic repair per invocation. Use `--repairs 0` when starting the recipe to stop at the first rejection. A failure to launch an agent or validate its handoff leaves the phase pending.

## Render a standalone prompt

```sh
atb explore "Fix duplicate calendar events" > /tmp/explore.txt
atb implement "Fix duplicate calendar events" --handoff /tmp/explore.md
atb verify "Fix duplicate calendar events" --handoff /tmp/implement.md
```

## Use the explore, implement, and verify workflow

### Start a run

From the target project root, configure its trusted verification command in a text file named `.toolbelt-check`. Alternatively, supply `--check 'command'` to start. The engine saves the selected command at start and runs it in the original project directory.

```sh
echo 'python3 -B -m unittest discover' > .toolbelt-check
run=$(atb start 'Fix duplicate calendar events' --criterion 'Replaying an event creates one record')
```

### Run the pending phases with harnesses

```sh
atb run "$run" --explore agy --implement opencode --verify pi
atb status "$run" --events
```

Install and authenticate each selected harness before running it. A harness failure or invalid handoff exits 2 and leaves that phase pending. If the verification gate fails, the command exits 1 and sends the run back to implementation. Invoke `atb run` again with the same ID to continue. You can change the harness for the pending phase. Completed runs exit successfully without launching a harness.

Save the default harnesses in `.toolbelt-harnesses.json` at the root of the target checkout.

```json
{"explore": "agy", "implement": "opencode", "verify": "pi"}
```

Run `atb run "$run"` to use the profile. Explicit flags override the profile for that invocation, so `atb run "$run" --implement codex` uses Codex for implementation. Each phase needs a harness when the run reaches it.

Check `atb status "$run"` for the current phase, the latest automated attempt and any recorded reason the run stopped. The event stream includes `attempt_started` and `attempt_finished` records linked by `invocation`. The `attempt` field identifies the handoff slot, which stays the same across retries of a pending phase.

Press Ctrl-C to interrupt a foreground run. Toolbelt records the interruption and preserves partial checkout changes for the next attempt. An abrupt termination can leave a start event without an outcome. Confirm that the previous harness has stopped before retrying.

### Run one phase at a time

Use `atb resume "$run" --harness agy` to run the pending phase with a single harness, or render the prompt for a manual handoff.

```sh
atb resume "$run" > /tmp/phase.txt
```

Give the prompt to your chosen harness. Ask it to return the JSON object shown at the end, preserving the attempt identifier and replacing the summary with its findings. For an existing project, include the affected entry point, observed baseline and tests. Use `start --new` for a new project and describe the smallest runnable slice and how to check it. Repeat `--criterion` for additional criteria.

```sh
atb resume "$run" --result /tmp/explore.json
atb resume "$run" > /tmp/implement.txt
# Give implement.txt to the next harness and save its result.
atb resume "$run" --result /tmp/implement.json
atb resume "$run" > /tmp/verify.txt
# The reviewer sets verdict to pass or repair and explains why.
atb resume "$run" --result /tmp/verify.json
```

Submitting the verification handoff executes the command. Completion requires exit zero, a passing review and the same revision and working tree fingerprint before and after the check. A failed gate exits 1 and returns the task to implementation. In a fresh shell, redefine the atb function, use the saved run ID and run:

```sh
atb status "$run"
atb resume "$run" > /tmp/repair.txt
atb status "$run" --events           # one JSON event per line, ordered by id
atb status "$run" --log 3            # use the log id from an event
```

Submit the repair result, then a fresh verification result. A stale result is rejected. Each prompt includes only its phase skill and the previous summary. A repair also gets the check's output tail and a reference to the full output. Each handoff file is archived verbatim and may include an optional transcript field.

State lives in SQLite under `~/.local/state/agent-toolbelt`. Set `TOOLBELT_HOME` outside the target project to override. Sessions share the same state directory and checkout. The fingerprint covers tracked and nonignored untracked working files, modes and symlink targets. In a directory without Git it covers regular files and symlinks. Keep generated test artifacts ignored or outside the project. The command should be safe to rerun after interruption.

Run the example recovery and compatibility tests with `python3 -m unittest test_workflow`.

### Test the full harness workflow on macOS

Install and authenticate Antigravity (`agy`), OpenCode, Pi, and Codex. From the repository root, run `./scripts/test-atb-mac.sh`. Set `ATB_REPO` to the clone path when invoking the script from another directory.

The script tests the latest `main` from `origin` in a detached worktree. It runs Antigravity, OpenCode, and Pi in sequence, then forces an OpenCode failure and resumes the same run with Codex and Pi. It prints the path to the worktree and event logs.

Run `./scripts/test-atb-sdlc-mac.sh` to test the full SDLC in its own worktree. The test interrupts a controlled implementation after it writes a partial edit. It resumes with the real OpenCode, verifies that the original checkout is intact, and prints duration and token usage by phase. Set `PYTHON` if your Python 3.11+ executable is outside your usual `PATH`.

Run `./scripts/test-atb-pr-mac.sh` to test run lookup, preview, and rejection of a change made after verification. Set `ATB_TEST_GITHUB_REPO=owner/empty-test-repo` to also push the fixture and test the real draft PR. That optional mode requires an empty GitHub repository, authenticated `gh`, and working GitHub SSH access.

## Add skills to workflow phases

Initialize project configuration from the repository root or any subdirectory with `atb init`. The interactive setup proposes checks, harnesses, and skill assignments by phase, then shows a diff and asks before writing. `atb init --repo PATH` targets another checkout. In scripts, use `--yes` with repeatable options, for example:

```sh
atb init --yes \
  --check 'test=python3 -m unittest' \
  --harness 'implement=codex' \
  --skill 'team-review=skills/team-review/SKILL.md' \
  --phase-skill 'review=team-review'
```

Checks accept `test`, `lint`, `typecheck`, and `build`. Harnesses and skills can be repeated; skills accept local Markdown paths or HTTPS URLs. Use `--phase-skill PHASE=` to select an empty list, or `--disable-skill PHASE=NAME` to remove one assignment. To disable a skill source, use `--skill NAME=false`. Init discovers the Git root, preserves unrelated TOML settings and comments, validates the proposed file before writing, and refuses invalid TOML. If an edited value spans multiple lines, init declines the edit rather than reformatting it; untouched multiline values remain intact. When a value spans multiple lines, edit that value directly in the TOML file. Human approval remains a per-run choice.

Toolbelt ships with an `atb.toml` catalog. A new project config starts from that catalog: Pstack's Poteto Mode in `explore`, `plan`, `review`, and `verify`, and Caveman in `implement`. For frontend work, select `--phase-skill implement=caveman,impeccable`. Toolbelt downloads their Markdown from pinned upstream Git revisions when it prepares a phase prompt.

This example mixes an HTTPS URL and a local Markdown file.

```toml
[skills]
impeccable = false
caveman = "https://example.org/skills/caveman/SKILL.md"
team-review = "skills/team-review/SKILL.md"

[phase_skills]
implement = ["impeccable", "caveman"]
verify = ["team-review"]
```

Set a skill to `false` to disable it. To remove a skill, delete its entry and its references in `[phase_skills]`. An empty project `atb.toml` disables all skills. Local paths can be relative to the config file, absolute, or start with `~/`.

Toolbelt includes selected Markdown in prompts from `atb resume`, `atb resume --harness`, and `atb run`. It reads only the selected Markdown file. Skills that depend on scripts or sibling files need those installed separately. A download or file error stops prompt preparation and leaves the phase pending. Automated attempts record the selected names, paths or URLs, and SHA-256 fingerprints in `atb status <run-id> --events`. Retries read the current configuration and skill content. Harness defaults continue to use `.toolbelt-harnesses.json`.

### Live TUI dashboard

`atb tui` polls saved state every second without pressing `r`. See [Browse runs in the terminal](#browse-runs-in-the-terminal) for dashboard screenshots and the core shortcuts (↑/↓, Enter, `p`, `v`, `/`, `q`). Smaller terminals use a compact list. Reports render headings, tables, emphasis, and code with Rich; scroll with arrows or Page Up/Down. `f` cycles observed role filters, `t` cycles themes for the current session, and `q` exits. Manual refresh with `r` remains available.

Configure persistent defaults in the target project's `atb.toml`:

```toml
[tui]
refresh_interval = 1.0 # seconds; 0.25 to 60
theme = "midnight" # midnight, ember, light, terminal
```

CLI options override project defaults:

```sh
atb tui --refresh 0.25 --theme ember
atb tui --repo /path/to/project --theme light
```

The `terminal` theme uses the terminal's default background. Terminals without
color support retain a monochrome view. Polling and browsing only read ATB state;
they do not resume agents or write to the project. Events are fetched incrementally
for the selected run (or every run while a role filter requires discovery).
Running means a recorded launch without a finish; it does not prove liveness.
Duration and tokens are reported measurements; absent counts stay unavailable,
and partial provider counts are not estimates of total cost.

### Themes, languages, and new tasks

Three additional dark palettes (`aurora`, `ocean`, `neon`) use distinct colors
for planning, design, implementation, testing, review, and documentation. Phase
names remain visible for terminals without color. Press `t` to cycle themes.

```sh
atb tui --theme aurora --language es
atb tui --theme ocean --language pt-BR
atb tui --theme neon --language en
```

Set `language = "es"` (or `"en"`, `"pt-BR"`, `"auto"`) in `[tui]` for a
persistent choice. CLI overrides TOML; `auto` uses `LC_ALL`, `LC_MESSAGES`, then
`LANG`, falling back to English. `l` changes the language for the current
session. Controls, phases, roles, states, and number separators are localized;
requests, agent-authored reports and raw log contents retain their original text.
An animated indicator and elapsed time since an observed launch highlight the
selected run's current harness phase before the result is available. This is
not a process heartbeat: an interrupted external process can leave a recorded
start without a finish. Tokens still appear only when the provider reports them.

Press `n` to create a task without another terminal. The form shows the current
repository and lets you enter the request, workflow name, and test command
(blank inherits project configuration). Use Tab or arrows between fields,
Enter to advance, then Enter on **Start task** to launch; Esc cancels. The repo
field is fixed to the current TUI scope. With `--all`, the launch target remains
the checkout where you opened the TUI (or use `--repo` explicitly).

The worker runs the installed ATB entry point in a new isolated Git worktree,
using committed HEAD plus a copy of the current `atb.toml`. Config changes saved
from the TUI apply to the next task without a configuration commit. Commit source
files and relative skill files that the worktree needs before launching.
Harnesses/skills come from project settings; a per-task harness selection
overrides all agent phases for that task. HIL remains off. Logs live under
`TOOLBELT_HOME/tui-launches`, outside the checkout. `e` opens the latest launch
log, including startup errors. The new run becomes selected once it is saved;
launching clears the role filter so it cannot hide the new Planner execution.
Closing the TUI leaves launched workers running. The form requires at least
50 columns and 20 rows. The same keyboard controls work in all languages.


### Configure and run concurrent work from the TUI

Press `c` to edit `atb.toml` in a scrollable form: test/lint/typecheck/build
commands, harness assignments per phase, skill sources and phase selections,
theme, language and refresh interval. Tab/arrows move fields; Ctrl+U clears
text. Space cycles harness/theme/language options. F2 or the Save button saves;
Esc cancels. Saving preserves comments and unrelated settings, validates values,
and refuses to overwrite concurrent edits. Blank check/harness fields keep the
existing value; blank phase-skill selections clear that phase's skill list.
Use the last `New skill` field as `NAME=PATH` or `NAME=HTTPS_URL`; `false` disables
an existing skill source. Saved TUI appearance/language applies immediately.

In `n`, select an optional harness by typing its name or pressing Space in the
harness field. Blank uses project assignments (Codex for unspecified phases).
A selected harness overrides every agent phase in this run; it does not change
project defaults. Open `n` again to launch another independent task, optionally
with a different harness. Each process has its own run ID, event journal, log and
isolated worktree. Select runs with arrows to inspect their roles and evidence.
Harness CLIs must be installed and authenticated on the host. This tracks
independent jobs; dependent changes still need the feature dependency/merge flow.

Metrics show a single time/token line per phase. Pending measurements display a
Braille spinner while a harness has an observed start without a finish. Once
finished, absent provider counts remain unavailable instead of being estimated.

CLI runs can opt into the same configuration snapshot behavior:

```sh
atb sdlc "Describe the task" --worktree --worktree-config
```

`--worktree-config` requires `--worktree` and copies only `atb.toml` before
resolving the workflow and its baseline. Other uncommitted files stay in the
source checkout. Relative skill files need to exist in committed HEAD (or use
an absolute path/HTTPS source). Config changes do not update existing TUI
worktrees.

On macOS and Linux, open a task's Details with Enter to control workers
launched by the current TUI session. Press `s` to suspend the local worker
group, `x` to interrupt it, and `u` to continue. After an interrupted
worker exits, `u` resumes the saved run in its existing worktree. The
pending phase may start again. Suspension does not suspend an API request
already sent to a provider. Resume or stop paused workers before quitting.
