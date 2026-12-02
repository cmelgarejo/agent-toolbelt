# Agent Toolbelt

Portable software delivery skills for greenfield and existing projects. Run each phase from the target checkout with the harness of your choice. Python 3 renders the prompt. The operator selects the harness and runs the final checks.

    python /path/to/toolbelt.py explore "Fix duplicate calendar events" > /tmp/explore.txt

Give the prompt to your agent. Save its concise result as explore.md. Render the implementation prompt with the same task and --handoff explore.md. Repeat for verify with the implementation handoff. Keep handoffs local to the task and store logs separately.

## Roadmap

Integrate a pinned SSSF workflow, record verification exit codes independently, and exercise a Pi-to-Codex handoff. OpenMausBot can then submit jobs through the same CLI. Use recorded events for the pixel-office replay.
