# Agent Toolbelt

Portable skills and phase prompts for software development. Run each phase from the target checkout using any harness. Requires Python 3.8+ and Git.

## Render a standalone prompt

```sh
tb() { python3 /path/to/agent-toolbelt/toolbelt.py "$@"; }
tb explore "Fix duplicate calendar events" > /tmp/explore.txt
tb implement "Fix duplicate calendar events" --handoff /tmp/explore.md
tb verify "Fix duplicate calendar events" --handoff /tmp/implement.md
```

## Run a resumable task

From the target project root, configure its trusted verification command in a text file named `.toolbelt-check`. Alternatively, supply `--check 'command'` to start. The engine saves the selected command at start and runs it in the original project directory.

```sh
echo 'python3 -B -m unittest discover' > .toolbelt-check
run=$(tb start 'Fix duplicate calendar events' --criterion 'Replaying an event creates one record')
tb resume "$run" > /tmp/phase.txt
```

Give the prompt to your chosen harness. Ask it to return the JSON object shown at the end, preserving the attempt identifier and replacing the summary with its findings. For an existing project, include the affected entry point, observed baseline and tests. Use `start --new` for a new project and describe the smallest runnable slice and how to check it. Repeat `--criterion` for additional criteria.

```sh
tb resume "$run" --result /tmp/explore.json
tb resume "$run" > /tmp/implement.txt
# Give implement.txt to the next harness and save its result.
tb resume "$run" --result /tmp/implement.json
tb resume "$run" > /tmp/verify.txt
# The reviewer sets verdict to pass or repair and explains why.
tb resume "$run" --result /tmp/verify.json
```

Submitting the verification handoff executes the command. Completion requires exit zero, a passing review and the same revision and working tree fingerprint before and after the check. A failed gate exits 1 and returns the task to implementation. In a fresh shell, redefine the tb function, use the saved run ID and run:

```sh
tb status "$run"
tb resume "$run" > /tmp/repair.txt
tb status "$run" --events           # one JSON event per line, ordered by id
tb status "$run" --log 3            # use the log id from an event
```

Submit the repair result, then a fresh verification result. A stale result is rejected. Each prompt includes only its phase skill and the previous summary. A repair also gets the check's output tail and a reference to the full output. Each handoff file is archived verbatim and may include an optional transcript field.

State lives in SQLite under `~/.local/state/agent-toolbelt`. Set `TOOLBELT_HOME` outside the target project to override. Sessions share the same state directory and checkout. The fingerprint covers tracked and nonignored untracked working files, modes and symlink targets. In a directory without Git it covers regular files and symlinks. Keep generated test artifacts ignored or outside the project. The command should be safe to rerun after interruption.

Run the example recovery and compatibility tests with `python3 -m unittest test_workflow`.
