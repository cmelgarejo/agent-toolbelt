"""Project Toolbelt execution events into stable work and actor records."""


ROLE_BY_PHASE = {
    "prompt": "Assistant",
    "explore": "Researcher",
    "plan": "Planner",
    "design": "Designer",
    "implement": "Developer",
    "review": "Reviewer",
    "verify": "QA",
    "document": "Technical writer",
}


def project_agents(history, run_id=None):
    """Return executions observed in the event journal, including legacy attempts.

    The current runtime observes one harness invocation at a time. It does not
    claim visibility into agents spawned internally by that harness.
    """
    executions = {}
    for event in history:
        kind = event.get("type")
        if kind not in ("attempt_started", "attempt_finished"):
            continue
        invocation = event.get("invocation")
        if not invocation:
            # Legacy attempts without invocation IDs cannot be joined safely.
            invocation = f"legacy:{event.get('id', len(executions))}"
        item = executions.setdefault(invocation, {
            "execution_id": invocation,
            "subject_id": event.get("subject_id"),
            "attempt_id": event.get("attempt_id", event.get("attempt")),
            "work_id": event.get("work_id") or (f"{run_id}/{event.get('phase')}"
                                                    if run_id and event.get("phase") else None),
            "parent_id": event.get("parent_id"),
            "run_id": event.get("run_id", run_id),
            "phase": event.get("phase"),
            "role": event.get("role") or ROLE_BY_PHASE.get(event.get("phase")),
            "harness": event.get("harness"),
            "status": "unknown",
            "liveness": "unknown",
            "metrics": {},
            "started_event_id": None,
            "started_at": None,
            "finished_event_id": None,
            "finished_at": None,
        })
        if event.get("subject_id") is not None:
            item["subject_id"] = event["subject_id"]
        if event.get("parent_id") is not None:
            item["parent_id"] = event["parent_id"]
        if event.get("role"):
            item["role"] = event["role"]
        if event.get("harness"):
            item["harness"] = event["harness"]
        if kind == "attempt_started":
            item["status"] = "running"
            item["liveness"] = "unknown"
            item["started_event_id"] = event.get("id")
            item["started_at"] = event.get("timestamp")
        else:
            item["status"] = event.get("outcome", "unknown")
            item["liveness"] = "finished"
            item["finished_event_id"] = event.get("id")
            item["finished_at"] = event.get("timestamp")
            item["metrics"] = {key: event[key] for key in
                                ("duration_ms", "tokens", "turns") if key in event}
    return {"schema_version": 1, "executions": list(executions.values())}
