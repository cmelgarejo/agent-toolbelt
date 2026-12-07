"""Read-only terminal browser for saved runs and observed executions."""

import sys
import time

from tui_presentation import THEMES, dashboard_panels, markdown_lines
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


def browse(curses, screen, load_runs, load_report, scope, load_events=None, refresh_interval=1.0, theme="midnight"):
    if not .25 <= refresh_interval <= 60:
        raise ValueError("TUI refresh interval must be between 0.25 and 60 seconds")
    screen.keypad(True)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    if hasattr(screen, "timeout"):
        screen.timeout(100)
    last_poll = time.monotonic()
    palette = {}

    def set_theme():
        palette.clear()
        if hasattr(curses, "has_colors") and curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
            except curses.error:
                pass
            background = {"midnight": 234, "ember": 235, "light": 255, "terminal": -1}[theme]
            foreground = 235 if theme == "light" else 252
            if curses.COLORS < 256:
                background, foreground = (-1, 7) if theme != "light" else (7, 0)
            tones = {"": foreground, "accent": 6 if theme != "ember" else 3, "good": 2, "warn": 3, "bad": 1, "muted": foreground}
            for index, (name, color) in enumerate(tones.items(), 1):
                curses.init_pair(index, color, background)
                palette[name] = curses.color_pair(index)
            screen.bkgd(" ", palette[""])

    set_theme()
    rows = load_runs()
    selected, first, scroll = 0, 0, 0
    report = None
    rendered_report = (None, None, [])
    detail = False
    events = []
    event_cache = {}
    event_cursors = {}
    role_filter = None
    selected_run = None
    execution_detail = False
    selected_execution = 0

    def sync(run_id):
        if load_events:
            cursor = event_cursors.get(run_id, 0)
            added = load_events(run_id, cursor)
            cached = event_cache.setdefault(run_id, [])
            cached.extend(added)
            if added:
                event_cursors[run_id] = max(cursor, max(event["id"] for event in added))
            else:
                event_cursors.setdefault(run_id, cursor)
        return event_cache.get(run_id, [])

    def all_events(run_id):
        if run_id not in event_cache:
            return sync(run_id)
        return event_cache[run_id]

    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 5)
        visible = []
        screen.erase()

        def draw(y, content, style=0):
            if 0 <= y < height and width >= 3:
                line = wrap_terminal(terminal_text(content), width - 1)[0]
                try:
                    screen.addstr(y, 0, line, style)
                except curses.error:
                    pass

        def put(y, x, text, style=0, limit=None):
            if 0 <= y < height and 0 <= x < width - 1:
                clipped = wrap_terminal(terminal_text(text), max(2, min(width - x - 1, limit or width)))[0]
                try:
                    screen.addstr(y, x, clipped, style)
                except curses.error:
                    pass

        def panel(y, x, h, w, title, content, tone):
            put(y, x, "┌─ " + title + " " + "─" * w, palette.get(tone, 0), w)
            for offset in range(1, h - 1):
                put(y + offset, x, "│", palette.get(tone, 0))
                put(y + offset, x + w - 1, "│", palette.get(tone, 0))
                if offset - 1 < len(content):
                    text, color = content[offset - 1]
                    put(y + offset, x + 2, text, palette.get(color, 0), w - 4)
            put(y + h - 1, x, "└" + "─" * (w - 2) + "┘", palette.get(tone, 0), w)

        if height < 5 or width < 24:
            draw(0, "Resize terminal  ·  q Quit")
        elif report is not None:
            draw(0, "Toolbelt / Report", curses.A_BOLD)
            draw(1, selected_run or "", curses.A_DIM)
            if rendered_report[:2] != (report, width):
                rendered_report = (report, width, markdown_lines(report, width - 2))
            lines = rendered_report[2]
            scroll = min(scroll, max(0, len(lines) - page))
            for index, line in enumerate(lines[scroll:scroll + page], 2):
                x = 0
                for text, style in line:
                    attribute = palette.get("", 0)
                    if style and style.bold:
                        attribute |= curses.A_BOLD
                    if style and style.italic:
                        attribute |= curses.A_DIM
                    if style and style.color:
                        attribute = palette.get("accent", 0) | (attribute & curses.A_BOLD)
                    put(index, x, text, attribute)
                    x += sum(cell_width(char) for char in text)
            draw(height - 2, f"Lines {scroll + 1}–{min(scroll + page, len(lines))} of {len(lines)}", curses.A_DIM)
            draw(height - 1, "↑/↓ Scroll  ·  Esc Back  ·  t Theme  ·  r Refresh  ·  q Quit")
        elif detail and execution_detail and rows:
            run_id = selected_run
            executions = [item for item in project_agents(events, run_id)["executions"]
                          if not role_filter or item["role"] == role_filter]
            if executions:
                selected_execution = min(selected_execution, len(executions) - 1)
                item = executions[selected_execution]
                draw(0, "Toolbelt / Execution", curses.A_BOLD)
                draw(1, f"{run_id} · {item['role'] or 'Unknown role'} / {item['harness'] or 'unknown harness'}",
                     curses.A_DIM)
                fields = [f"execution_id: {item['execution_id']}", f"attempt_id: {item['attempt_id']}",
                          f"work_id: {item['work_id']}", f"parent_id: {item['parent_id'] or 'unknown'}",
                          f"status: {item['status']} · liveness: {item['liveness']}",
                          f"started event: {item['started_event_id']} · {item['started_at']}",
                          f"finished event: {item['finished_event_id']} · {item['finished_at']}",
                          f"reported metrics: {item['metrics']}"]
                lines = [part for field in fields for part in wrap_terminal(terminal_text(field), width - 1)]
                scroll = min(scroll, max(0, len(lines) - page))
                for index, line in enumerate(lines[scroll:scroll + page], 2):
                    draw(index, line)
                draw(height - 1, "↑/↓ Scroll  ·  ←/→ Execution  ·  Esc Activity  ·  q Quit")
            else:
                draw(0, "No execution metadata available · Esc Activity")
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
            draw(height - 1, "↑/↓ Scroll  ·  Enter Execution  ·  p Report  ·  f Role filter  ·  r Refresh  ·  Esc Back  ·  q Quit")
        else:
            draw(0, "Toolbelt / Runs", curses.A_BOLD)
            draw(1, f"{refresh_interval:g}s auto · {theme} · " + scope + (f"  ·  role: {role_filter}" if role_filter else ""), curses.A_DIM)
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
            else:
                selected_run = None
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
            draw(height - 1, "↑/↓ Move  ·  Enter Report/Details  ·  p Report  ·  f Role filter  ·  t Theme  ·  r Refresh  ·  q Quit")

        if width >= 110 and height >= 26 and report is None and not execution_detail:
            screen.erase()
            current = next((row for row in rows if row["id"] == selected_run), None)
            if current:
                observed_events = all_events(current["id"])
                observed = project_agents(observed_events, current["id"])["executions"]
            else:
                observed_events, observed = [], []
            panels = dashboard_panels(visible if not detail else rows, current, observed, observed_events, role_filter)
            draw(0, " ATB / SOFTWARE FACTORY    Dashboard  ·  " + (current['id'][:12] if current else 'No run selected'), palette.get("accent", 0) | curses.A_BOLD)
            draw(1, scope, palette.get("muted", 0))
            half = (width - 3) // 2
            top_height = (height - 6) // 2
            bottom_height = height - top_height - 6
            for index, (title, content) in enumerate(panels):
                y = 3 if index < 2 else 3 + top_height
                x = 0 if index % 2 == 0 else half + 1
                h = top_height if index < 2 else bottom_height
                if index == 0 and len(content) > h - 2:
                    start = max(0, selected - h + 5)
                    content = content[:2] + content[2 + start:]
                panel(y, x, h, half, title, content, ("accent", "good", "warn", "accent")[index])
            draw(height - 2, f" Auto {refresh_interval:g}s  ·  theme {theme}  ·  role {role_filter or 'all'}", palette.get("muted", 0))
            draw(height - 1, " ↑/↓ Work  ·  Enter Details  ·  p Report  ·  f Role  ·  t Theme  ·  t Theme  ·  r Refresh  ·  q Quit")

        screen.refresh()
        key = screen.getch()
        if key == ord("t"):
            names = list(THEMES)
            theme = names[(names.index(theme) + 1) % len(names)]
            set_theme()
            continue
        if key == ord("r") or time.monotonic() - last_poll >= refresh_interval:
            last_poll = time.monotonic()
            key = ord("r") if key == -1 else key
            if key != ord("r"):
                rows = load_runs()
                if selected_run:
                    sync(selected_run)
                    events = event_cache.get(selected_run, [])
                if selected_run and not any(row["id"] == selected_run for row in rows):
                    selected_run = None
                    report, detail, execution_detail = None, False, False
                elif report is not None and selected_run:
                    report = load_report(selected_run)
        if key == -1:
            continue
        if key in (ord("q"), ord("Q")):
            return 0
        if key == 27:
            if report is not None:
                report = None
            elif execution_detail:
                execution_detail = False
                scroll = 0
            elif detail:
                detail = False
        elif key == ord("r"):
            previous = selected_run
            rows = load_runs()
            run_ids = {row["id"] for row in rows}
            for run_id in set(event_cache) - run_ids:
                event_cache.pop(run_id, None)
                event_cursors.pop(run_id, None)
            if role_filter and not detail:
                for row in rows:
                    sync(row["id"])
            elif previous in run_ids:
                sync(previous)
            match = next((i for i, row in enumerate(rows) if row["id"] == previous), None)
            selected = match if match is not None else min(selected, max(0, len(rows) - 1))
            selected_run = rows[selected]["id"] if rows else None
            if detail and rows and selected_run == previous:
                events = event_cache.get(previous, [])
            elif detail:
                detail = False
                execution_detail = False
                events = []
            if report is not None:
                report = load_report(previous) if match is not None else None
        elif key == ord("f") and report is None:
            if detail and rows:
                roles = sorted({item["role"] for item in project_agents(events, selected_run)["executions"]
                                if item["role"]})
            else:
                roles = sorted({item["role"] for row in rows if load_events
                                for item in project_agents(all_events(row["id"]), row["id"])["executions"]
                                if item["role"]})
            options = [None, *roles]
            role_filter = options[(options.index(role_filter) + 1) % len(options)] if role_filter in options else None
        elif key == ord("p") and rows and selected_run and report is None:
            report = load_report(selected_run)
            scroll = 0
        elif key in (10, 13, curses.KEY_ENTER) and visible and selected_run and not detail and report is None:
            selected_run = visible[selected]["id"]
            detail, scroll = True, 0
            events = sync(selected_run)
        elif key in (10, 13, curses.KEY_ENTER) and detail and not execution_detail and report is None:
            executions = [item for item in project_agents(events, selected_run)["executions"]
                          if not role_filter or item["role"] == role_filter]
            if executions and scroll < len(executions):
                selected_execution = scroll
                execution_detail, scroll = True, 0
        elif execution_detail and key in (curses.KEY_LEFT, curses.KEY_RIGHT) and report is None:
            executions = [item for item in project_agents(events, selected_run)["executions"]
                          if not role_filter or item["role"] == role_filter]
            selected_execution = max(0, min(selected_execution + (1 if key == curses.KEY_RIGHT else -1),
                                            len(executions) - 1))
            scroll = 0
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


def run_tui(load_runs, load_report, scope, load_events=None, refresh_interval=1.0, theme="midnight"):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("atb tui requires an interactive terminal. Use atb runs or atb report for text output.")
    try:
        import curses
    except ImportError as error:
        raise ValueError("Python curses support is required for atb tui") from error
    try:
        return curses.wrapper(lambda screen: browse(curses, screen, load_runs, load_report, scope, load_events, refresh_interval, theme))
    except curses.error as error:
        raise ValueError(f"Cannot use this terminal: {error}") from error
