"""Decode token counts from the machine-readable harness output."""

import json


def json_objects(stdout):
    for line in stdout.split("\n"):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            yield item


def add_counts(totals, fields, usage):
    if isinstance(usage, dict):
        for key, label in fields.items():
            count = usage.get(key)
            if type(count) is int and count >= 0:
                totals[label] = totals.get(label, 0) + count


def pi_messages(events):
    for event in events:
        message = event.get("message")
        if (event.get("type") == "message_end" and isinstance(message, dict)
                and message.get("role") == "assistant"):
            yield message


def token_counts(harness, stdout):
    counts = {}
    events = json_objects(stdout)
    if harness == "codex":
        for event in events:
            if event.get("type") == "turn.completed":
                add_counts(counts, {
                    "input_tokens": "input", "output_tokens": "output",
                    "cached_input_tokens": "cache_read",
                }, event.get("usage"))
    elif harness == "opencode":
        for event in events:
            part = event.get("part")
            if event.get("type") == "step_finish" and isinstance(part, dict):
                usage = part.get("tokens")
                add_counts(counts, {key: key for key in ("input", "output", "reasoning", "total")}, usage)
                if isinstance(usage, dict):
                    add_counts(counts, {"read": "cache_read", "write": "cache_write"},
                               usage.get("cache"))
    elif harness == "agy":
        try:
            result = json.loads(stdout)
        except json.JSONDecodeError:
            return None
        if isinstance(result, dict):
            add_counts(counts, {"input_tokens": "input", "output_tokens": "output",
                                "total_tokens": "total"}, result.get("usage"))
    elif harness == "pi":
        for message in pi_messages(events):
            add_counts(counts, {
                "input": "input", "output": "output", "cacheRead": "cache_read",
                "cacheWrite": "cache_write", "totalTokens": "total",
            }, message.get("usage"))
    return counts or None


def reported_turns(harness, stdout):
    """Count observable units only. Provider event boundaries differ."""
    events = json_objects(stdout)
    if harness == "codex":
        count = sum(event.get("type") == "turn.completed" for event in events)
        unit = "codex_completed_turns"
    elif harness == "pi":
        count = sum(1 for _ in pi_messages(events))
        unit = "pi_assistant_messages"
    else:
        return None
    return {unit: count} if count else None


def pi_answer(stdout):
    final = None
    for final in pi_messages(json_objects(stdout)):
        pass
    if final is None:
        raise ValueError("Pi returned no final assistant message")
    if final.get("stopReason") in ("error", "aborted"):
        raise ValueError(f"Pi did not complete its final response ({final['stopReason']})")
    content = final.get("content")
    answer = "".join(block["text"] for block in content if isinstance(block, dict)
                     and block.get("type") == "text" and isinstance(block.get("text"), str)
                     ) if isinstance(content, list) else ""
    if not answer.strip():
        raise ValueError("Pi returned no final assistant text")
    return answer
