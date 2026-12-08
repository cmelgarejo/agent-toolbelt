"""Read-only terminal browser for saved runs and observed executions."""

import sys
import os
import time
import re

from tui_presentation import THEMES, THEME_COLORS, PHASE_COLORS, PHASES, activity_focus, task_status, dashboard_panels, markdown_lines
from tui_i18n import LANGUAGES, tr, resolve_language
import unicodedata

from agent_events import project_agents
from run_admin import VIEWS, valid_actions


VIEW_LABELS = {
    "visible": "Visible",
    "active": "In progress",
    "finished": "Finished",
    "archived": "Archived",
    "trashed": "Trash",
}
ACTION_LABELS = {
    "archive": "Archive",
    "restore": "Restore",
    "trash": "Move to trash",
}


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


def browse(curses, screen, load_runs, load_report, scope, load_events=None, refresh_interval=1.0, theme="midnight", language="en", launch_task=None, launch_repo="", resume_task=None, mutate_run=None, toolbelt_home=None, serve_port=8765):
    if not .25 <= refresh_interval <= 60:
        raise ValueError("TUI refresh interval must be between 0.25 and 60 seconds")
    language = resolve_language(language)
    t = lambda message, **values: tr(message, language, **values)
    if hasattr(curses, "set_escdelay"):
        curses.set_escdelay(35)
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
            background, foreground, colors = THEME_COLORS[theme]
            if curses.COLORS < 256:
                background, foreground = (-1, 7) if theme != "light" else (7, 0)
            if curses.COLORS < 256:
                colors = (6, 2, 3, 1) if theme != 'light' else (4, 2, 5, 1)
            tones = dict(zip(('accent', 'good', 'warn', 'bad'), colors))
            tones.update({'': foreground, 'muted': foreground})
            phase_colors = PHASE_COLORS.get(theme, (colors[0], 5, colors[1], colors[2], 4, 6))
            if curses.COLORS < 256:
                phase_colors = (6, 5, 2, 3, 4, 6)
            tones.update({'phase:' + phase: color for phase, color in zip(PHASES, phase_colors)})
            tones.update({'phase:explore': phase_colors[0], 'phase:verify': phase_colors[3],
                          'phase:quality': phase_colors[3], 'phase:prompt': phase_colors[0]})
            for index, (name, color) in enumerate(tones.items(), 1):
                curses.init_pair(index, color, background)
                palette[name] = curses.color_pair(index)
            screen.bkgd(" ", palette[""])

    set_theme()
    list_view = "visible"
    search_query = ""
    search_draft = None
    action_menu = None
    trash_confirm = False
    rows = load_runs(list_view, search_query)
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
    settings = None
    settings_field = 0
    modal = None
    modal_field = 0
    notice = ""
    launches = []
    managed = {}
    paused = set()
    stopping = set()
    last_launch_log = None
    pending_launch = None
    log_report = False
    web_server = None
    web_state = None
    web_thread = None
    web_panel = False
    web_banner = []
    web_stop_confirm = False

    def stop_web_server():
        nonlocal web_server, web_state, web_thread, web_panel, web_banner, web_stop_confirm
        if web_state is not None:
            web_state.stopping.set()
        if web_server is not None:
            web_server.shutdown()
            web_server.server_close()
        if web_thread is not None:
            web_thread.join(timeout=3)
        web_server = web_state = web_thread = None
        web_panel = False
        web_banner = []
        web_stop_confirm = False

    def start_web_server():
        nonlocal web_server, web_state, web_thread, web_panel, web_banner, notice, web_stop_confirm
        if web_server is not None:
            web_panel = True
            web_stop_confirm = False
            return
        if not toolbelt_home or not launch_repo:
            notice = t('Web serve unavailable in this view.')
            return
        from run_server import access_banner_lines, create_server
        import threading
        try:
            web_server, web_state = create_server(toolbelt_home, launch_repo, serve_port)
        except OSError as error:
            notice = t('Cannot start web serve: {error}', error=error)
            web_server = web_state = None
            return
        web_banner = access_banner_lines(
            launch_repo, web_state.origin, web_state.bootstrap_code, serve_port)
        web_thread = threading.Thread(
            target=web_server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        web_thread.start()
        web_panel = True
        web_stop_confirm = False
        notice = t('Web serve started on port {port}.', port=serve_port)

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

    def refresh():
        nonlocal rows, selected, selected_run, detail, execution_detail, events, report, last_poll, pending_launch
        last_poll = time.monotonic()
        previous = selected_run
        previous_index = selected
        rows = load_runs(list_view, search_query)
        run_ids = {row["id"] for row in rows}
        if pending_launch:
            try:
                with pending_launch.open(encoding='utf-8', errors='replace') as log:
                    match = re.search(r'^Run ([a-f0-9]+)$', log.read(4096), re.MULTILINE)
                if match and match[1] in run_ids:
                    previous = match[1]
                    pending_launch = None
            except OSError:
                pass
        for run_id in set(event_cache) - run_ids:
            event_cache.pop(run_id, None)
            event_cursors.pop(run_id, None)
        if role_filter and not detail:
            for row in rows:
                sync(row["id"])
        elif previous in run_ids:
            sync(previous)
        match = next((i for i, row in enumerate(rows) if row["id"] == previous), None)
        if match is not None:
            selected = match
        else:
            selected = min(previous_index, max(0, len(rows) - 1))
        selected_run = rows[selected]["id"] if rows else None
        if detail and rows and selected_run == previous:
            events = event_cache.get(previous, [])
        elif detail:
            detail = False
            execution_detail = False
            events = []
        if log_report and last_launch_log:
            with last_launch_log.open(encoding='utf-8', errors='replace') as log:
                report = '```text\n' + log.read(65536) + '\n```'
        elif report is not None:
            report = load_report(previous) if match is not None else None

    def menu_actions_for(run_id):
        row = next((item for item in rows if item["id"] == run_id), None)
        if row is None:
            return []
        history = all_events(run_id) if load_events else []
        visibility = row.get("visibility", "visible")
        return valid_actions(visibility, row["phase"], history)

    while True:
        now = time.monotonic()
        for process, path in launches:
            if process in managed.values():
                continue
            try:
                with path.open(encoding='utf-8', errors='replace') as log:
                    match = re.search(r'^Run ([a-f0-9]+)$', log.read(4096), re.MULTILINE)
            except OSError:
                continue
            if match:
                managed[match[1]] = process
        for process, path in list(launches):
            code = process.poll()
            if code is not None:
                notice = t("Task exited ({code}). Log: {path}", code=code, path=path)
                launches.remove((process, path))
        if now - last_poll >= refresh_interval:
            refresh()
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

        def panel(y, x, h, w, title, content, tone, footer=None):
            if footer:
                content = content[:h - 3]
            put(y, x, "┌─ " + title + " " + "─" * max(0, w - len(title) - 5) + "┐", palette.get(tone, 0), w)
            for offset in range(1, h - 1):
                put(y + offset, x, "│", palette.get(tone, 0))
                put(y + offset, x + w - 1, "│", palette.get(tone, 0))
                if offset - 1 < len(content):
                    text, color = content[offset - 1]
                    put(y + offset, x + 2, text, palette.get(color, 0), w - 4)
            if footer:
                style = palette.get(tone, 0) | curses.A_REVERSE | curses.A_BOLD
                put(y + h - 2, x + 1, (' ' + footer).ljust(w - 2), style, w - 2)
            put(y + h - 1, x, "└" + "─" * (w - 2) + "┘", palette.get(tone, 0), w)

        if height < 5 or width < 24:
            draw(0, t('Resize terminal  ·  q Quit'))
        elif report is not None:
            draw(0, t("Launch log") if log_report else t("Toolbelt / Report"), curses.A_BOLD)
            draw(1, str(last_launch_log) if log_report else selected_run or "", curses.A_DIM)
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
            draw(height - 2, t("Lines {start}–{end} of {total}", start=scroll + 1, end=min(scroll + page, len(lines)), total=len(lines)), curses.A_DIM)
            draw(height - 1, t('↑/↓ Scroll  ·  Esc Back  ·  t Theme  ·  r Refresh  ·  q Quit'))
        elif detail and execution_detail and rows:
            run_id = selected_run
            executions = [item for item in project_agents(events, run_id)["executions"]
                          if not role_filter or item["role"] == role_filter]
            if executions:
                selected_execution = min(selected_execution, len(executions) - 1)
                item = executions[selected_execution]
                draw(0, t('Toolbelt / Execution'), curses.A_BOLD)
                draw(1, f"{run_id} · {t(item['role'] or 'Unknown role')} / {t(item['harness'] or 'unknown harness')}",
                     curses.A_DIM)
                fields = [f"execution_id: {item['execution_id']}", f"attempt_id: {item['attempt_id']}",
                          f"work_id: {item['work_id']}", f"parent_id: {item['parent_id'] or 'unknown'}",
                          f"{t('status')}: {t(item['status'])} · {t('liveness')}: {t(item['liveness'])}",
                          f"{t('started event')}: {item['started_event_id']} · {item['started_at']}",
                          f"{t('finished event')}: {item['finished_event_id']} · {item['finished_at']}",
                          f"{t('reported metrics')}: {item['metrics']}"]
                lines = [part for field in fields for part in wrap_terminal(terminal_text(field), width - 1)]
                scroll = min(scroll, max(0, len(lines) - page))
                for index, line in enumerate(lines[scroll:scroll + page], 2):
                    draw(index, line)
                draw(height - 1, t('↑/↓ Scroll  ·  ←/→ Execution  ·  Esc Activity  ·  q Quit'))
            else:
                draw(0, t('No execution metadata available · Esc Activity'))
        elif detail and rows:
            run_id = selected_run
            projection = project_agents(events, run_id)
            draw(0, t('Toolbelt / Run activity'), curses.A_BOLD)
            draw(1, run_id + (f"  ·  {t('role')}: {t(role_filter)}" if role_filter else ""), curses.A_DIM)
            executions = [item for item in projection["executions"]
                          if not role_filter or item["role"] == role_filter]
            detail_rows = [f"EXEC · {t(item['role'] or 'Unknown role')} · {t(item['harness'] or 'unknown harness')} · "
                           f"{t(item['status'])} ({t('liveness')} {t(item['liveness'])}) · {item['work_id']} · "
                           f"{t('parent')} {item['parent_id'] or t('unknown')} · {t('metrics')} {item['metrics']}" for item in executions]
            detail_rows.append(t("Recent activity"))
            detail_rows.extend(f"#{event['id']} {event['timestamp']} {t(event['type'])} {t(event.get('phase', ''))}"
                               for event in events)
            scroll = min(scroll, max(0, len(detail_rows) - page))
            for index, line in enumerate(detail_rows[scroll:scroll + page], 2):
                draw(index, line, curses.A_BOLD if line == t("Recent activity") else 0)
            draw(height - 1, t('↑/↓ Scroll  ·  Enter Execution  ·  p Report  ·  f Role filter  ·  r Refresh  ·  Esc Back  ·  q Quit'))
        else:
            view_title = t(VIEW_LABELS[list_view])
            draw(0, t('Toolbelt / Runs') + f" · {view_title}", curses.A_BOLD)
            query_hint = f"  ·  /{search_query}" if search_query else ""
            draw(1, f"{refresh_interval:g}s auto · {theme} · " + scope + query_hint + (f"  ·  {t('role')}: {t(role_filter)}" if role_filter else ""), curses.A_DIM)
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
                    label = f"{'>' if index == selected else ' '} {t(row['phase']):<14} {row['workflow']}  {row['request']}"
                    draw(index - first + 2, label, curses.A_REVERSE if index == selected else 0)
                draw(height - 2, t("Run {index} of {total}  ·  {id}", index=selected + 1, total=len(visible), id=visible[selected]["id"]), curses.A_DIM)
            else:
                draw(2, t('No runs match. Press f to clear the role filter.'))
            if selected_run:
                compact_executions = project_agents(all_events(selected_run), selected_run)['executions']
                focus = activity_focus(next((r for r in rows if r['id'] == selected_run), None), compact_executions, language, now)
                if focus:
                    draw(1, focus, palette.get('accent', 0) | curses.A_BOLD)
            draw(height - 1, t('↑/↓ Work · Enter Details · p Report · v View · / Search · m Menu · f Role · n New · q Quit'))

        if width >= 110 and height >= 26 and report is None and not detail and not execution_detail:
            screen.erase()
            current = next((row for row in rows if row["id"] == selected_run), None)
            if current:
                observed_events = all_events(current["id"])
                observed = project_agents(observed_events, current["id"])["executions"]
            else:
                observed_events, observed = [], []
            panels = dashboard_panels(visible if not detail else rows, current, observed, observed_events, role_filter, language, now)
            draw(0, " ATB / " + t("SOFTWARE FACTORY") + "    " + t("Dashboard") + " · " + (current['id'][:12] if current else t("No run selected")), palette.get("accent", 0) | curses.A_BOLD)
            status = task_status(current, observed, observed_events, language, now)
            draw(1, t(scope), palette.get("muted", 0))
            half = (width - 3) // 2
            top_height = (height - 6) // 2
            bottom_height = height - top_height - 6
            for index, (title, content) in enumerate(panels):
                y = 3 if index < 2 else 3 + top_height
                x = 0 if index % 2 == 0 else half + 1
                h = top_height if index < 2 else bottom_height
                if index == 0 and len(content) > h - 2 - bool(status):
                    header_count = 2
                    start = max(0, selected - (h - 2 - bool(status) - header_count) + 1)
                    content = content[:header_count] + content[header_count + start:]
                panel(y, x, h, half, title, content, ("accent", "good", "warn", "accent")[index], status if index == 0 else None)
            draw(height - 2, t("Auto {seconds}s · theme {theme} · view {view} · role {role} · {language}", seconds=f"{refresh_interval:g}", theme=theme, view=t(VIEW_LABELS[list_view]), role=t(role_filter or "all"), language=language), palette.get("muted", 0))
            draw(height - 1, t('↑/↓ Work · Enter Details · p Report · v View · / Search · m Menu · f Role · n New · w Web · q Quit'))

        worker = managed.get(selected_run) if detail and report is None else None
        lifecycle = None
        if worker is not None and os.name == 'posix':
            if worker.poll() is None:
                lifecycle = ('Stopping…' if worker in stopping else
                             'u Resume · x Stop' if worker in paused else 's Pause · x Stop')
            elif resume_task and any(row['id'] == selected_run and row['phase'] not in
                                     ('completed', 'done', 'abandoned') for row in rows):
                lifecycle = 'u Resume saved run'
        if lifecycle:
            draw(height - 2, t(lifecycle), palette.get('accent', 0) | curses.A_BOLD)
        if notice and modal is None:
            draw(height - (3 if lifecycle else 2), notice, palette.get('warn', 0))
        if modal is not None:
            labels = ['Repository (current TUI scope)', 'Request', 'Workflow', 'Test command (blank: project default)', 'Harness (blank: project configuration)']
            content = []
            for index, (label, value) in enumerate(zip(labels, modal)):
                content.extend([(t(label), 'muted'), (('> ' if modal_field == index else '  ') + value[-max(1, min(width - 10, 90)):], 'accent' if modal_field == index else '')])
            content.extend([(t('Isolated HEAD + current atb.toml; HIL off.'), 'muted'),
                            (('> ' if modal_field == 5 else '  ') + t('Start task'), 'good'),
                            (notice, 'warn'), (t('Space: harness · Ctrl+U: clear field'), 'muted'), (t('Tab/↑/↓ Field · Enter Next/Start · Esc Cancel'), 'muted')])
            if width >= 50 and height >= 20:
                w = min(width - 4, 98)
                for y in range((height - 18) // 2, (height - 18) // 2 + 18):
                    put(y, (width - w) // 2, ' ' * w, palette.get('', 0), w)
                panel((height - 18) // 2, (width - w) // 2, 18, w, t('New task'), content, 'accent')
            else:
                screen.erase()
                draw(0, t('Resize terminal · Esc Cancel'))

        if settings is not None:
            if width >= 50 and height >= 18:
                h, w = min(height - 2, 26), min(width - 4, 110)
                capacity = h - 7
                first_field = max(0, min(settings_field - capacity + 1, len(settings.fields) - capacity))
                content = [(str(settings.path), 'muted')]
                for index in range(first_field, min(first_field + capacity, len(settings.fields))):
                    table, key_name, _ = settings.fields[index]
                    label = table + '.' + key_name
                    if key_name == '+':
                        label = t('New skill: NAME=SOURCE')
                    prefix = ('> ' if settings_field == index else '  ') + label + ': '
                    available = max(1, w - 5 - len(prefix))
                    content.append((prefix + settings.values[index][-available:], 'accent' if settings_field == index else ''))
                content.extend([(t('Blank keeps checks/harnesses; blank phase skills clears.'), 'muted'),
                                (('> ' if settings_field == len(settings.fields) else '  ') + t('Save configuration'), 'good'),
                                (notice, 'warn'), (t('Tab Field · Ctrl+U Clear · Space Options · F2 Save · Esc Cancel'), 'muted')])
                for y in range((height - h) // 2, (height - h) // 2 + h):
                    put(y, (width - w) // 2, ' ' * w, palette.get('', 0), w)
                panel((height - h) // 2, (width - w) // 2, h, w, t('ATB configuration'), content, 'accent')
            else:
                screen.erase()
                draw(0, t('Resize terminal · Esc Cancel'))

        if search_draft is not None and settings is None and modal is None:
            content = [('> ' + search_draft[-max(1, min(width - 12, 80)):], 'accent'),
                       (t('Enter Apply · Esc Cancel'), 'muted')]
            w = min(width - 4, 72)
            h = 6
            for y in range((height - h) // 2, (height - h) // 2 + h):
                put(y, (width - w) // 2, ' ' * w, palette.get('', 0), w)
            panel((height - h) // 2, (width - w) // 2, h, w, t('Search'), content, 'accent')

        if action_menu is not None and settings is None and modal is None and search_draft is None:
            labels = action_menu["actions"]
            content = []
            for index, name in enumerate(labels):
                mark = '> ' if index == action_menu["selected"] else '  '
                content.append((mark + t(ACTION_LABELS[name]), 'accent' if index == action_menu["selected"] else ''))
            if trash_confirm:
                content.append((t('Move to trash? y confirm · Esc cancel'), 'warn'))
            else:
                content.append((t('Enter Run · Esc Cancel'), 'muted'))
            w = min(width - 4, 48)
            h = min(height - 2, max(6, len(content) + 3))
            for y in range((height - h) // 2, (height - h) // 2 + h):
                put(y, (width - w) // 2, ' ' * w, palette.get('', 0), w)
            panel((height - h) // 2, (width - w) // 2, h, w, t('Actions'), content, 'accent')

        if web_panel and settings is None and modal is None and search_draft is None and action_menu is None:
            content = [(line, 'accent' if index in (1, 3) else 'muted')
                       for index, line in enumerate(web_banner)]
            if web_stop_confirm:
                content.append((t('Stop web serve? y confirm · Esc cancel'), 'warn'))
            else:
                content.append((t('w Stop · Esc Close panel · select lines to copy'), 'muted'))
            w = min(width - 4, max(48, min(110, max((len(line) for line in web_banner), default=40) + 6)))
            h = min(height - 2, max(8, len(content) + 3))
            for y in range((height - h) // 2, (height - h) // 2 + h):
                put(y, (width - w) // 2, ' ' * w, palette.get('', 0), w)
            panel((height - h) // 2, (width - w) // 2, h, w, t('Web serve'), content, 'accent')

        screen.refresh()
        try:
            value = screen.get_wch() if hasattr(screen, 'get_wch') else screen.getch()
            key = ord(value) if isinstance(value, str) else value
        except curses.error:
            key = -1
        if web_panel and settings is None and modal is None and search_draft is None and action_menu is None:
            if web_stop_confirm:
                if key in (ord('y'), ord('Y')):
                    stop_web_server()
                    notice = t('Web serve stopped.')
                elif key == 27:
                    web_stop_confirm = False
                continue
            if key == ord('w'):
                web_stop_confirm = True
                continue
            if key == 27:
                web_panel = False
                continue
            if key in (ord('q'), ord('Q')):
                pass
            else:
                continue
        if search_draft is not None:
            if key == 27:
                search_draft = None
            elif key in (10, 13, curses.KEY_ENTER):
                search_query = search_draft
                search_draft = None
                refresh()
            elif key in (127, 8, getattr(curses, 'KEY_BACKSPACE', 263)):
                search_draft = search_draft[:-1]
            elif (isinstance(value, str) if hasattr(screen, 'get_wch') else key < 256) and 0 <= key <= 0x10ffff and chr(key).isprintable() and len(search_draft) < 200:
                search_draft += chr(key)
            continue
        if action_menu is not None:
            actions = action_menu["actions"]
            if key == 27:
                action_menu, trash_confirm, notice = None, False, ''
            elif trash_confirm:
                if key in (ord('y'), ord('Y')):
                    try:
                        mutate_run(action_menu["run_id"], "trash")
                        notice = t('Moved to trash')
                        action_menu, trash_confirm = None, False
                        refresh()
                    except (OSError, ValueError) as error:
                        notice = str(error)
                        trash_confirm = False
                else:
                    trash_confirm = False
            elif key in (curses.KEY_UP, ord('k')):
                action_menu["selected"] = (action_menu["selected"] - 1) % len(actions)
            elif key in (curses.KEY_DOWN, ord('j')):
                action_menu["selected"] = (action_menu["selected"] + 1) % len(actions)
            elif key in (10, 13, curses.KEY_ENTER):
                chosen = actions[action_menu["selected"]]
                if chosen == "trash":
                    trash_confirm = True
                else:
                    try:
                        mutate_run(action_menu["run_id"], chosen)
                        notice = t(ACTION_LABELS[chosen])
                        action_menu = None
                        refresh()
                    except (OSError, ValueError) as error:
                        notice = str(error)
            continue
        if settings is not None:
            if key == 27:
                settings, notice = None, ''
            elif key in (9, curses.KEY_DOWN):
                settings_field = (settings_field + 1) % (len(settings.fields) + 1)
            elif key in (curses.KEY_UP, getattr(curses, 'KEY_BTAB', 353)):
                settings_field = (settings_field - 1) % (len(settings.fields) + 1)
            elif key == getattr(curses, 'KEY_F2', 266) or (key in (10, 13, curses.KEY_ENTER) and settings_field == len(settings.fields)):
                try:
                    path = settings.save()
                    from tui_presentation import preferences
                    options = preferences(path.parent)
                    theme, language, refresh_interval = options['theme'], options['language'], options['refresh_interval']
                    set_theme()
                    notice = t('Configuration saved: {path}', path=path)
                    settings = None
                except (OSError, ValueError) as error:
                    notice = str(error)
            elif settings_field < len(settings.fields):
                table, name, _ = settings.fields[settings_field]
                if key == 21:
                    settings.values[settings_field] = ''
                elif key in (10, 13, curses.KEY_ENTER):
                    settings_field += 1
                elif key == 32 and (table == 'harnesses' or table == 'tui' and name in ('theme', 'language')):
                    from workflow import HARNESSES
                    choices = ('', *HARNESSES) if table == 'harnesses' else THEMES if name == 'theme' else ('auto', *LANGUAGES)
                    current = settings.values[settings_field]
                    settings.values[settings_field] = choices[(choices.index(current) + 1) % len(choices)] if current in choices else choices[0]
                elif key in (127, 8, getattr(curses, 'KEY_BACKSPACE', 263)):
                    settings.values[settings_field] = settings.values[settings_field][:-1]
                elif (isinstance(value, str) if hasattr(screen, 'get_wch') else key < 256) and 0 <= key <= 0x10ffff and chr(key).isprintable() and len(settings.values[settings_field]) < 10000:
                    settings.values[settings_field] += chr(key)
            continue
        if modal is not None:
            if key == 27:
                modal, notice = None, ''
            elif key in (9, curses.KEY_DOWN):
                modal_field = (modal_field + 1) % 6
            elif key in (curses.KEY_UP, getattr(curses, 'KEY_BTAB', 353)):
                modal_field = (modal_field - 1) % 6
            elif key == 32 and modal_field == 4:
                from workflow import HARNESSES
                options = ('', *HARNESSES)
                modal[4] = options[(options.index(modal[4]) + 1) % len(options)] if modal[4] in options else ''
            elif key in (10, 13, curses.KEY_ENTER):
                if modal_field < 5:
                    modal_field += 1
                else:
                    try:
                        if not modal[0].strip() or not modal[1].strip():
                            raise ValueError(t('Repository and request are required.'))
                        process, path = launch_task(*modal)
                        launches.append((process, path))
                        pending_launch = last_launch_log = path
                        notice = t('Task launched. Log: {path}', path=path)
                        modal, report, detail, execution_detail = None, None, False, False
                        log_report = False
                        role_filter = None
                        refresh()
                    except (OSError, ValueError) as error:
                        notice = t('Cannot launch: {error}', error=error)
            elif key == 21 and 0 < modal_field < 5:
                modal[modal_field] = ''
            elif key in (127, 8, getattr(curses, 'KEY_BACKSPACE', 263)) and 0 < modal_field < 5:
                modal[modal_field] = modal[modal_field][:-1]
            elif 0 < modal_field < 5 and (isinstance(value, str) if hasattr(screen, 'get_wch') else key < 256) and 0 <= key <= 0x10ffff and chr(key).isprintable() and len(modal[modal_field]) < 10000:
                modal[modal_field] += chr(key)
            continue
        if key == ord('c'):
            try:
                from tui_settings import ConfigForm
                settings = ConfigForm(launch_repo or scope)
                settings_field, notice = 0, ''
            except (OSError, ValueError) as error:
                notice = str(error)
            continue
        if key == ord('e') and last_launch_log:
            try:
                with last_launch_log.open(encoding='utf-8', errors='replace') as log:
                    report = '```text\n' + log.read(65536) + '\n```'
                log_report = True
                scroll = 0
            except OSError as error:
                notice = str(error)
            continue
        if key == ord('n'):
            if launch_task:
                modal, modal_field, notice = [launch_repo, '', 'sdlc', '', ''], 1, ''
            else:
                notice = t('New task unavailable in this view.')
            continue
        if key == ord('w'):
            if web_server is None:
                start_web_server()
            else:
                web_panel = True
                web_stop_confirm = False
            continue
        if key == ord('v') and report is None and not detail:
            list_view = VIEWS[(VIEWS.index(list_view) + 1) % len(VIEWS)]
            refresh()
            continue
        if key == ord('/') and report is None and not detail:
            search_draft = search_query
            notice = ''
            continue
        if key == ord('m') and report is None and not detail and selected_run and mutate_run:
            actions = menu_actions_for(selected_run)
            if actions:
                action_menu = {"run_id": selected_run, "actions": actions, "selected": 0}
                trash_confirm = False
                notice = ''
            else:
                notice = t('No actions available for this run.')
            continue
        if key == ord('l'):
            language = LANGUAGES[(LANGUAGES.index(language) + 1) % len(LANGUAGES)]
            continue
        if key == ord("t"):
            names = list(THEMES)
            theme = names[(names.index(theme) + 1) % len(names)]
            set_theme()
            continue
        if key == -1:
            continue
        if lifecycle and key in (ord('s'), ord('x'), ord('u')):
            from tui_tasks import signal_worker
            try:
                if key == ord('s') and lifecycle == 's Pause · x Stop':
                    signal_worker(worker, 'pause')
                    paused.add(worker)
                elif key == ord('x') and worker.poll() is None and worker not in stopping:
                    if worker in paused:
                        signal_worker(worker, 'continue')
                        paused.discard(worker)
                    signal_worker(worker, 'stop')
                    stopping.add(worker)
                elif key == ord('u') and worker in paused:
                    signal_worker(worker, 'continue')
                    paused.discard(worker)
                elif key == ord('u') and lifecycle == 'u Resume saved run':
                    process, path = resume_task(selected_run)
                    managed[selected_run] = process
                    launches.append((process, path))
                    last_launch_log = path
                notice = ''
            except (OSError, ValueError) as error:
                notice = str(error)
            continue
        if key in (ord("q"), ord("Q")):
            if any(process.poll() is None for process in paused):
                notice = t('Resume or stop paused workers before quitting.')
                continue
            if web_server is not None:
                stop_web_server()
            return 0
        if key == 27:
            if report is not None:
                report = None
                log_report = False
            elif execution_detail:
                execution_detail = False
                scroll = 0
            elif detail:
                detail = False
        elif key == ord("r"):
            refresh()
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
            log_report = False
            scroll = 0
        elif key in (10, 13, curses.KEY_ENTER) and visible and selected_run and not detail and report is None:
            selected_run = visible[selected]["id"]
            detail, scroll = True, 0
            events = all_events(selected_run)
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


def run_tui(load_runs, load_report, scope, load_events=None, refresh_interval=1.0, theme="midnight", language="en", launch_task=None, launch_repo="", resume_task=None, mutate_run=None, toolbelt_home=None, serve_port=8765):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("atb tui requires an interactive terminal. Use atb runs or atb report for text output.")
    try:
        import curses
    except ImportError as error:
        raise ValueError("Python curses support is required for atb tui") from error
    try:
        return curses.wrapper(lambda screen: browse(
            curses, screen, load_runs, load_report, scope, load_events, refresh_interval, theme, language,
            launch_task, launch_repo, resume_task, mutate_run, toolbelt_home, serve_port))
    except curses.error as error:
        raise ValueError(f"Cannot use this terminal: {error}") from error
