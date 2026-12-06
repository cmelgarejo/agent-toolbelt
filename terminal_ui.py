"""Read-only terminal browser for saved runs and observed executions."""

import sys
import unicodedata

from agent_events import project_agents


def terminal_text(text):
    return "".join(char if char.isprintable() else " " for char in text.expandtabs(4))


def cell_width(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def wrap_terminal(line, width):
    if width < 2:
        return [""]
    result, start, used = [], 0, 0
    for index, char in enumerate(line):
        size = cell_width(char)
        if used + size > width:
            result.append(line[start:index])
            start, used = index, 0
        used += size
    result.append(line[start:])
    return result


def browse(curses, screen, load_runs, load_report, scope, load_events=None):
    screen.keypad(True)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    rows = load_runs()
    selected, first, scroll = 0, 0, 0
    report = None
    detail = False
    events, cursor = [], 0
    event_cache = {}
    role_filter = None
    selected_run = None

    def sync(run_id):
        nonlocal cursor
        if load_events:
            added = load_events(run_id, cursor)
            events.extend(added)
            event_cache[run_id] = list(events)
            if added:
                cursor = max(cursor, max(event["id"] for event in added))

    def all_events(run_id):
        if run_id not in event_cache and load_events:
            event_cache[run_id] = load_events(run_id, 0)
        return event_cache.get(run_id, [])

    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 5)
        screen.erase()

        def draw(y, content, style=0):
            if 0 <= y < height and width >= 3:
                line = wrap_terminal(terminal_text(content), width - 1)[0]
                try:
                    screen.addstr(y, 0, line, style)
                except curses.error:
                    pass

        if height < 5 or width < 24:
            draw(0, "Resize terminal  ·  q Quit")
        elif report is not None:
            draw(0, "Toolbelt / Report", curses.A_BOLD)
            draw(1, selected_run or "", curses.A_DIM)
            lines = [part for line in report.splitlines()
                     for part in wrap_terminal(terminal_text(line), width - 1)]
            scroll = min(scroll, max(0, len(lines) - page))
            for index, line in enumerate(lines[scroll:scroll + page], 2):
                draw(index, line, curses.A_BOLD if line.startswith("#") else 0)
            draw(height - 2, f"Lines {scroll + 1}–{min(scroll + page, len(lines))} of {len(lines)}", curses.A_DIM)
            draw(height - 1, "↑/↓ Scroll  ·  Esc Back  ·  r Refresh  ·  q Quit")
        elif detail and rows:
            run_id = selected_run
            projection = project_agents(events, run_id)
            draw(0, "Toolbelt / Run activity", curses.A_BOLD)
            draw(1, run_id + (f"  ·  role: {role_filter}" if role_filter else ""), curses.A_DIM)
            executions = [item for item in projection["executions"]
                          if not role_filter or item["role"] == role_filter]
            detail_rows = [f"EXEC · {item['role'] or 'Unknown role'} · {item['harness'] or 'unknown harness'} · "
                           f"{item['status']} (liveness {item['liveness']}) · {item['work_id']} · "
                           f"parent {item['parent_id'] or 'unknown'} · metrics {item['metrics']}" for item in executions]
            detail_rows.append("Recent activity")
            detail_rows.extend(f"#{event['id']} {event['timestamp']} {event['type']} {event.get('phase', '')}"
                               for event in events)
            scroll = min(scroll, max(0, len(detail_rows) - page))
            for index, line in enumerate(detail_rows[scroll:scroll + page], 2):
                draw(index, line, curses.A_BOLD if line == "Recent activity" else 0)
            draw(height - 1, "↑/↓ Scroll  ·  p Report  ·  f Role filter  ·  r Refresh  ·  Esc Back  ·  q Quit")
        else:
            draw(0, "Toolbelt / Runs", curses.A_BOLD)
            draw(1, scope + (f"  ·  role: {role_filter}" if role_filter else ""), curses.A_DIM)
            visible = []
            for row in rows:
                if not role_filter or not load_events:
                    visible.append(row)
                else:
                    observed = project_agents(all_events(row["id"]), row["id"])["executions"]
                    if any(item["role"] == role_filter for item in observed):
                        visible.append(row)
            current_id = selected_run or (rows[selected]["id"] if rows else None)
            selected = next((i for i, row in enumerate(visible) if row["id"] == current_id),
                            min(selected, max(0, len(visible) - 1)))
            if visible:
                selected_run = visible[selected]["id"]
            if visible:
                first = min(first, selected)
                first = max(first, selected - page + 1)
                for index in range(first, min(first + page, len(visible))):
                    row = visible[index]
                    label = f"{'>' if index == selected else ' '} {row['phase']:<10} {row['workflow']}  {row['request']}"
                    draw(index - first + 2, label, curses.A_REVERSE if index == selected else 0)
                draw(height - 2, f"Run {selected + 1} of {len(visible)}  ·  {visible[selected]['id']}", curses.A_DIM)
            else:
                draw(2, "No runs match. Press f to clear the role filter.")
            draw(height - 1, "↑/↓ Move  ·  Enter Report/Details  ·  p Report  ·  f Role filter  ·  r Refresh  ·  q Quit")

        screen.refresh()
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return 0
        if key == 27:
            if report is not None:
                report = None
            elif detail:
                detail = False
        elif key == ord("r"):
            previous = selected_run
            event_cache.clear()
            rows = load_runs()
            match = next((i for i, row in enumerate(rows) if row["id"] == previous), None)
            selected = match if match is not None else min(selected, max(0, len(rows) - 1))
            selected_run = rows[selected]["id"] if rows else None
            if detail and rows and selected_run == previous:
                sync(previous)
            elif detail:
                detail = False
                events, cursor = [], 0
            if report is not None:
                report = load_report(previous) if match is not None else None
        elif key == ord("f"):
            if detail and rows:
                roles = sorted({item["role"] for item in project_agents(events, selected_run)["executions"]
                                if item["role"]})
            else:
                roles = sorted({item["role"] for row in rows if load_events
                                for item in project_agents(all_events(row["id"]), row["id"])["executions"]
                                if item["role"]})
            options = [None, *roles]
            role_filter = options[(options.index(role_filter) + 1) % len(options)] if role_filter in options else None
        elif key == ord("p") and rows and report is None:
            report = load_report(selected_run)
            scroll = 0
        elif key in (10, 13, curses.KEY_ENTER) and rows and not detail and report is None:
            selected_run = visible[selected]["id"]
            detail, events, cursor, scroll = True, [], 0, 0
            sync(selected_run)
        else:
            step = {curses.KEY_UP: -1, ord("k"): -1, curses.KEY_DOWN: 1, ord("j"): 1,
                    curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page}.get(key, 0)
            if report is not None:
                scroll = max(0, scroll + step)
            elif not detail:
                selected = max(0, min(selected + step, max(0, len(visible) - 1)))
                if visible:
                    selected_run = visible[selected]["id"]
            elif detail and step:
                scroll = max(0, scroll + step)


def run_tui(load_runs, load_report, scope, load_events=None):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("atb tui requires an interactive terminal. Use atb runs or atb report for text output.")
    try:
        import curses
    except ImportError as error:
        raise ValueError("Python curses support is required for atb tui") from error
    try:
        return curses.wrapper(lambda screen: browse(curses, screen, load_runs, load_report, scope, load_events))
    except curses.error as error:
        raise ValueError(f"Cannot use this terminal: {error}") from error
