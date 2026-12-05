"""Read-only terminal browser for saved runs."""

import sys
import unicodedata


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


def browse(curses, screen, load_runs, load_report, scope):
    screen.keypad(True)
    try:
        curses.curs_set(0)
    except curses.error:
        pass

    rows = load_runs()
    selected, first, scroll = 0, 0, 0
    report = None
    while True:
        height, width = screen.getmaxyx()
        page = max(1, height - 4)
        screen.erase()

        def draw(y, content, style=0):
            if 0 <= y < height and width >= 3:
                line = wrap_terminal(terminal_text(content), width - 1)[0]
                try:
                    screen.addstr(y, 0, line, style)
                except curses.error:
                    # A resize may invalidate the coordinates between measuring and drawing.
                    pass

        if height < 5 or width < 24:
            draw(0, "Resize terminal  ·  q Quit")
        elif report is None:
            draw(0, "Toolbelt / Runs", curses.A_BOLD)
            draw(1, scope, curses.A_DIM)
            if rows:
                first = min(first, selected)
                first = max(first, selected - page + 1)
                for index in range(first, min(first + page, len(rows))):
                    row = rows[index]
                    marker = ">" if index == selected else " "
                    label = f"{marker} {row['phase']:<10} {row['workflow']}  {row['request']}"
                    draw(index - first + 2, label, curses.A_REVERSE if index == selected else 0)
                draw(height - 2, f"Run {selected + 1} of {len(rows)}  ·  {rows[selected]['id']}", curses.A_DIM)
            else:
                draw(2, "No runs found. Start a run or use --all.")
            draw(height - 1, "↑/↓ Move  ·  Enter Report  ·  r Refresh  ·  q Quit")
        else:
            draw(0, "Toolbelt / Report", curses.A_BOLD)
            draw(1, rows[selected]["id"], curses.A_DIM)
            lines = [part for line in report.splitlines()
                     for part in wrap_terminal(terminal_text(line), width - 1)]
            scroll = min(scroll, max(0, len(lines) - page))
            for index, line in enumerate(lines[scroll:scroll + page], 2):
                draw(index, line, curses.A_BOLD if line.startswith("#") else 0)
            draw(height - 2, f"Lines {scroll + 1}–{min(scroll + page, len(lines))} of {len(lines)}",
                 curses.A_DIM)
            draw(height - 1, "↑/↓ Scroll  ·  PgUp/PgDn  ·  Esc Back  ·  r Refresh  ·  q Quit")

        screen.refresh()
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return 0
        if key == 27 and report is not None:
            report = None
        elif key == ord("r"):
            previous = rows[selected]["id"] if rows else None
            rows = load_runs()
            match = next((index for index, row in enumerate(rows) if row["id"] == previous), None)
            selected = match if match is not None else min(selected, max(0, len(rows) - 1))
            if report is not None:
                report = load_report(previous) if match is not None else None
        elif key in (10, 13, curses.KEY_ENTER) and rows and report is None:
            report = load_report(rows[selected]["id"])
            scroll = 0
        else:
            steps = {curses.KEY_UP: -1, ord("k"): -1, curses.KEY_DOWN: 1, ord("j"): 1,
                     curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page}
            step = steps.get(key, 0)
            if report is None:
                selected = max(0, min(selected + step, len(rows) - 1))
            else:
                scroll = max(0, scroll + step)


def run_tui(load_runs, load_report, scope):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("atb tui requires an interactive terminal. Use atb runs or atb report for text output.")
    try:
        import curses
    except ImportError as error:
        raise ValueError("Python curses support is required for atb tui") from error
    try:
        return curses.wrapper(lambda screen: browse(curses, screen, load_runs, load_report, scope))
    except curses.error as error:
        raise ValueError(f"Cannot use this terminal: {error}") from error
