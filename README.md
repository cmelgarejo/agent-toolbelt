# Agent Toolbelt

Portable skills and phase prompts for software development. Run each phase from the target checkout using any harness. Requires Python 3.8+ and Git.

## Render a standalone prompt

```sh
atb() { python3 /path/to/agent-toolbelt/toolbelt.py "$@"; }
atb explore "Fix duplicate calendar events" > /tmp/explore.txt
atb implement "Fix duplicate calendar events" --handoff /tmp/explore.md
atb verify "Fix duplicate calendar events" --handoff /tmp/implement.md
```

## Run a resumable task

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

## Add skills to workflow phases

With Python 3.11 or later, create an empty `atb.toml` at the root of the target checkout to opt into the built-in skills. The defaults use Pstack's Poteto Mode in `explore` and `verify`, and Impeccable and Caveman in `implement`. Toolbelt downloads their Markdown from pinned upstream Git revisions when it prepares a phase prompt.

Override a built-in source, add an HTTPS URL to raw Markdown, or reference a local file:

```toml
[skills]
impeccable = false
caveman = "https://example.org/skills/caveman/SKILL.md"
team-review = "skills/team-review/SKILL.md"

[phase_skills]
verify = ["pstack", "team-review"]
```

Each `[phase_skills]` list replaces that phase's defaults. Use an empty list to clear a phase or `false` under `[skills]` to disable one skill everywhere. Set `default_skills = false` at the top of the file for a custom-only configuration, then declare your sources and phase lists. Local paths can be relative to the checkout, absolute, or start with `~/`.

Toolbelt includes selected Markdown in prompts from `atb resume`, `atb resume --harness`, and `atb run`. It reads only the selected Markdown file. Skills that depend on scripts or sibling files need those installed separately. A download or file error stops prompt preparation and leaves the phase pending. Automated attempts record the selected names, paths or URLs, and SHA-256 fingerprints in `atb status <run-id> --events`. Retries read the current configuration and skill content. Harness defaults continue to use `.toolbelt-harnesses.json`.
