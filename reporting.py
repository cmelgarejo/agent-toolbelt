"""Render a saved Toolbelt run as a Markdown report."""

import re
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


# The document handoff can provide reviewer-facing Markdown for each section.
PR_FIELDS = {
    "type": ("Feature, bug fix, incident, hotfix, or another suitable type", 100),
    "context": ("Problem or opportunity, affected behavior and impact, and relevant issue links", 4000),
    "root_cause": ("Confirmed cause, supporting evidence and unknowns, or why RCA does not apply", 4000),
    "solution": ("What the solution changes and why it addresses the problem", 4000),
    "changes": ("Concrete behavior, API, data, or configuration changes", 4000),
    "reproduction": ("Preconditions, steps on the base revision, and observed versus expected behavior", 4000),
    "verification": ("Setup, steps on the PR branch, and expected results for a reviewer", 4000),
    "rollout": ("Risks, compatibility, deployment, monitoring and rollback steps where relevant", 4000),
}


def render_pr_body(run, changed_paths):
    """Summarize the current verified change without publishing the run transcript."""
    handoffs = {}
    checks = {}
    for event in run["history"]:
        if event["type"] == "handoff":
            phase = event["phase"]
            if phase == "implement":
                checks.clear()
                handoffs.pop("review", None)
                handoffs.pop("document", None)
            handoffs[phase] = event
        elif event["type"] == "checked":
            checks[event["check"]] = event

    document = handoffs.get("document", {}).get("details", {})
    pr = document.get("pr", {})
    implementation = handoffs.get("implement", {}).get("summary")
    worktree = run.get("worktree") or {}
    paths = {run.get("repo"), worktree.get("path"), worktree.get("source")}
    # Match whole absolute path components in prose and commands only.
    patterns = [re.compile(r"(?<![\w./~-])" + re.escape(path) + r"""(?=$|[/\s"'`<>()[\]{};&|])""")
                for path in sorted((path for path in paths if path and path != "/"), key=len, reverse=True)]

    def public_text(value):
        for pattern in patterns:
            value = pattern.sub("[local checkout path omitted]", value)
        return value

    change_type = " ".join(public_text(pr.get("type", "Unspecified")).split())
    lines = [f"**Change type:** {change_type}"]
    sections = [
        ("Context and impact", pr.get("context") or run["request"]),
        ("Root cause analysis", pr.get("root_cause") or "No root cause analysis was recorded."),
        ("Solution", pr.get("solution") or implementation or "See the changed files."),
        ("Changes", pr.get("changes") or document.get("markdown")),
        ("How to reproduce on the base branch", pr.get("reproduction") or "No reproduction steps were recorded."),
        ("How to test this PR", pr.get("verification") or
         "Check out the PR branch and follow the project's test instructions. "
         "Verification evidence lists the check results from this run."),
        ("Risks, rollout, and rollback", pr.get("rollout") or "No rollout or rollback details were recorded."),
    ]
    for title, text in sections:
        if text or (title == "Changes" and changed_paths):
            lines.extend(("", f"## {title}"))
            if text:
                lines.extend(("", close_markdown_blocks(public_text(text))))
        if title == "Changes" and changed_paths:
            lines.extend(("", "### Changed files", ""))
            for path in changed_paths:
                escaped = path.replace("\\", r"\\").replace("\r", r"\r").replace("\n", r"\n")
                printable = escaped.encode("utf-8", errors="backslashreplace").decode("utf-8")
                lines.append(f"- {code_span(printable)}")

    if run["criteria"]:
        lines.extend(("", "## Acceptance criteria", "", *(public_bullet(public_text(item)) for item in run["criteria"])))
    lines.extend(("", "## Verification evidence", ""))
    for name, check in checks.items():
        outcome = "pass" if check["passed"] else "failed"
        command = check["command"]
        result = f"- **{name}**: {outcome}, exit {check['exit_code']}."
        # Rewriting paths in shell code can change what the command does.
        if any(pattern.search(command) for pattern in patterns):
            lines.append(f"{result} The recorded command uses a local checkout path. "
                         "See the local run report for the original command.")
        elif "\n" in command:
            fence = "`" * max(3, fence_length(command))
            lines.extend((result, "", f"  {fence}sh",
                          *(f"  {line}" for line in command.split("\n")), f"  {fence}", ""))
        else:
            lines.append(f"{result} {code_span(command)}")
    if not checks:
        lines.append("No project check result was recorded.")
    review = handoffs.get("review", {}).get("details", {})
    if review.get("verdict"):
        lines.append(f"- **Review**: {review['verdict']}.")
        lines.extend(public_bullet(public_text(finding), indent="  ") for finding in review.get("findings", []))
    return "\n".join(lines)


# These raw HTML blocks can continue across the blank line between PR sections.
HTML_BLOCK_END = (
    (re.compile(r" {0,3}<!--"), "-->"),
    (re.compile(r" {0,3}<\?"), "?>"),
    (re.compile(r" {0,3}<!\[CDATA\["), "]]>"),
    (re.compile(r" {0,3}<![A-Z]"), ">"),
)
RAW_HTML_TAG = re.compile(r" {0,3}<(script|pre|style|textarea)(?=[ \t>/]|$)", re.IGNORECASE)


def close_markdown_blocks(text):
    """Keep unfinished fenced examples and HTML blocks inside their section."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    fence = ""
    html_end = ""
    for line in text.split("\n"):
        if html_end:
            if html_end in line.lower():
                html_end = ""
            continue
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if match and match[1].startswith(fence) and not match[2].strip(" \t"):
                fence = ""
        elif match and (match[1][0] != "`" or "`" not in match[2]):
            fence = match[1]
        else:
            raw_tag = RAW_HTML_TAG.match(line)
            if raw_tag:
                html_end = f"</{raw_tag[1].lower()}>"
                if html_end in line.lower():
                    html_end = ""
                continue
            for opening, closing in HTML_BLOCK_END:
                opener = opening.match(line)
                if opener:
                    if closing not in line[opener.end():]:
                        html_end = closing
                    break
    ending = fence or html_end
    return f"{text}\n{ending}" if ending else text


def public_bullet(text, indent=""):
    lines = close_markdown_blocks(text).split("\n")
    return "\n".join([f"{indent}- {lines[0]}", *(f"{indent}  {line}" for line in lines[1:])])


def fence_length(value):
    return 1 + max((len(part) for part in re.findall(r"`+", value)), default=0)


def code_span(value):
    fence = "`" * fence_length(value)
    if (value.startswith("`") or value.endswith("`")
            or (value.startswith(" ") and value.endswith(" ") and value.strip(" "))):
        value = f" {value} "
    return f"{fence}{value}{fence}"
