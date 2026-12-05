"""Render a saved Toolbelt run as a Markdown report."""

import shlex


def render_report(run, public=False):
    run_id = run["id"]
    recipe = run["recipe"]
    lines = [f"# Toolbelt run {run_id}", "", f"- Phase: **{run['phase']}**"]
    if not public:
        lines.append(f"- Checkout: `{run['repo']}`")
    if recipe:
        lines.append(f"- Workflow: `{recipe['name']}`")
    if run["worktree"]:
        worktree = run["worktree"]
        lines.append(f"- Branch: `{worktree['branch']}`")
        if not public:
            lines.append(f"- Worktree: `{worktree['path']}`")
    if run["stop_reason"]:
        lines.append(f"- Diagnostic: {run['stop_reason']}")
    elif run["phase"] == "completed":
        last_failure = next((event for event in reversed(run["history"]) if event.get("diagnostic")), None)
        if last_failure:
            lines.append(f"- Last recorded issue ({last_failure['phase']}): {last_failure['diagnostic']}")
    approval = run.get("pending_approval")
    if approval and not public:
        log = approval["log"]
        lines += [f"- Review handoff: `atb status {shlex.quote(run_id)} --log {log}`",
                  f"- Approve: `atb approve {shlex.quote(run_id)} --log {log}`"]
    elif run["phase"] != "completed":
        lines.append(f"- Resume: `atb resume {shlex.quote(run_id)}`")
    lines += ["", "## Request", "", run["request"]]
    if run["criteria"]:
        lines += ["", "## Acceptance criteria", "", *(f"- {item}" for item in run["criteria"])]

    if run["phase_metrics"]:
        lines += ["", "## Phase metrics", "",
                  "| Phase | Duration (ms) | Executions | Token reports | Reported tokens |",
                  "|---|---:|---:|---:|---|"]
        for phase, metrics in run["phase_metrics"].items():
            tokens = ", ".join(f"{key}: {count}" for key, count in (metrics["tokens"] or {}).items())
            lines.append(
                f"| `{phase}` | {metrics['duration_ms']} | {metrics['executions']} "
                f"| {metrics['token_reports']} | {tokens or 'Unavailable'} |"
            )

    events = run["history"]
    finished = {event["invocation"] for event in events if event["type"] == "attempt_finished"}
    lines += ["", "## Phase evidence", ""]
    evidence = []
    document = None
    design = None
    for event in events:
        kind = event["type"]
        if kind == "handoff":
            phase = event["phase"]
            details = event.get("details", {})
            evidence.append(f"- **{phase} handoff** (log {event['log']}): {event['summary']}")
            if details.get("changed_paths"):
                evidence.append("  - Changed: " + ", ".join(details["changed_paths"]))
            if details.get("verdict"):
                evidence.append(f"  - Verdict: `{details['verdict']}`")
            if phase == "design":
                design = details.get("markdown")
            if phase == "document" and details.get("markdown"):
                document = details["markdown"]
        elif kind == "approval_granted":
            evidence.append(f"- **{event['phase']}**: human approval recorded (log {event['log']}).")
        elif kind in ("checked", "verified"):
            name = event.get("check", "verification")
            if kind == "checked":
                passed = event["passed"]
            else:
                passed = (event["exit_code"] == 0 and event["verdict"] == "pass"
                          and event["before"] == event["after"])
            evidence.append(f"- **{name}**: {'pass' if passed else 'failed'}, "
                            f"exit {event['exit_code']} (log {event['log']}). `{event['command']}`")
        elif kind == "attempt_finished":
            evidence.append(f"- **{event['phase']} attempt** ({event['harness']}): `{event['outcome']}`")
            if event.get("diagnostic"):
                evidence.append(f"  - {event['diagnostic']}")
        elif kind == "attempt_started" and event["invocation"] not in finished:
            evidence.append(f"- **{event['phase']} attempt** ({event['harness']}): "
                            "no outcome recorded.")
    lines.extend(evidence or ["No phase evidence recorded yet."])
    if design and not public:
        lines += ["", "## Design", "", design]
    if document:
        lines += ["", "## Documentation", "", document]
    return "\n".join(lines)
