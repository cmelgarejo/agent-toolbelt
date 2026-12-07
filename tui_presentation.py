"""Terminal presentation and preferences, independent of the event store."""
from pathlib import Path
import io
import math
import tomllib

from rich.console import Console
from rich.markdown import Markdown

THEMES = {
    'midnight': {'accent': 'cyan', 'good': 'green', 'warn': 'yellow', 'bad': 'red', 'muted': 'bright_black', 'background': '#1c2133', 'foreground': '#dce4f4'},
    'ember': {'accent': 'yellow', 'good': 'green', 'warn': 'magenta', 'bad': 'red', 'muted': 'bright_black', 'background': '#241e1b', 'foreground': '#f5e6d3'},
    'light': {'accent': 'blue', 'good': 'green', 'warn': 'magenta', 'bad': 'red', 'muted': 'bright_black', 'background': '#fafafa', 'foreground': '#202330'},
    'terminal': {'accent': 'cyan', 'good': 'green', 'warn': 'yellow', 'bad': 'red', 'muted': 'bright_black', 'background': 'default', 'foreground': 'default'},
}


def preferences(repo, refresh=None, theme=None):
    config = {}
    for parent in (Path(repo), *Path(repo).parents):
        path = parent / 'atb.toml'
        if path.is_file():
            with path.open('rb') as stream:
                config = tomllib.load(stream).get('tui', {})
            break
    if not isinstance(config, dict):
        raise ValueError('[tui] must be a table')
    interval = refresh if refresh is not None else config.get('refresh_interval', 1.0)
    chosen = theme if theme is not None else config.get('theme', 'midnight')
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or not .25 <= interval <= 60:
        raise ValueError('TUI refresh_interval must be between 0.25 and 60 seconds')
    if not isinstance(chosen, str) or chosen not in THEMES:
        raise ValueError('TUI theme must be one of: ' + ', '.join(THEMES))
    return {'refresh_interval': float(interval), 'theme': chosen}


def markdown_lines(text, width):
    """Rich handles headings, lists, tables and code; return styled cell runs."""
    console = Console(file=io.StringIO(), width=max(4, width), force_terminal=True,
                      color_system='standard', legacy_windows=False)
    from terminal_ui import terminal_text
    safe = '\n'.join(terminal_text(line) for line in text.splitlines())
    return [[(segment.text, segment.style) for segment in line]
            for line in console.render_lines(Markdown(safe), options=console.options, pad=False)]


def number(value):
    if value is None:
        return 'unavailable'
    return f'{value:,.0f}'


def token_total(value):
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        # Providers may include cached/reasoning counts within input/output.
        if isinstance(value.get('total'), (int, float)):
            return value['total']
        counts = [value[k] for k in ('input', 'output') if isinstance(value.get(k), (int, float))]
        return sum(counts) if counts else None
    return None


def meter(value, maximum, width=16):
    if value is None:
        return ' ' * width
    filled = round(width * value / maximum) if maximum else 0
    return '█' * min(width, filled) + '░' * max(0, width - filled)


def dashboard_panels(rows, selected, executions, events, role_filter=None):
    """Content for a selected run, with measured evidence only."""
    visible = [e for e in executions if not role_filter or e['role'] == role_filter]
    phases = ['plan', 'design', 'implement', 'test', 'review', 'document']
    current = selected.get('phase', '') if selected else ''
    flow = ' > '.join(('[' + p + ']' if p == current else p) for p in phases)
    work = [('SDLC  ' + flow, 'accent'), ('', '')]
    for row in rows:
        work.append((f"{'>' if selected and row['id'] == selected['id'] else ' '} {row['phase']:<10} {row['request']}", 'accent' if selected and row['id'] == selected['id'] else ''))
    actors = [('ROLE / HARNESS         STATE          TIME       TOKENS', 'muted')]
    for e in visible:
        m = e['metrics']
        duration = f"{m['duration_ms'] / 1000:.1f}s" if m.get('duration_ms') is not None else '—'
        state = e['status']
        tone = 'good' if state == 'accepted' else 'warn' if state == 'running' else 'bad'
        actors.append((f"{e['role'] or 'Unknown':<16} {e['harness'] or '?':<9} {state}", tone))
        actors.append((f"  {duration} · tokens {number(token_total(m.get('tokens')))}", 'muted'))
    if not visible:
        actors.append(('No observed executions yet.', 'muted'))
    actors.append(('Running = recorded start; liveness unknown.', 'muted'))
    totals = []
    for phase in dict.fromkeys(e['phase'] for e in visible):
        group = [e for e in visible if e['phase'] == phase]
        durations = [e['metrics']['duration_ms'] for e in group if e['metrics'].get('duration_ms') is not None]
        tokens = [token_total(e['metrics'].get('tokens')) for e in group]
        tokens = [n for n in tokens if n is not None]
        totals.append((phase, sum(durations) if durations else None, sum(tokens) if tokens else None))
    metrics = [('PHASE          DURATION / REPORTED TOKENS', 'muted')]
    max_time = max([t or 0 for _, t, _ in totals] or [0])
    max_tokens = max([n or 0 for _, _, n in totals] or [0])
    for phase, duration, tokens in totals:
        metrics.extend([(f"{phase or '?':<12} {meter(duration, max_time)} {number(duration / 1000 if duration is not None else None)}s", 'accent'),
                        (f"{'tokens':<12} {meter(tokens, max_tokens)} {number(tokens)}", 'good')])
    if not totals:
        metrics.append(('Metrics appear after a harness reports them.', 'muted'))
    activity = [(f"#{e['id']} {e.get('timestamp', '')} {e['type']} {e.get('phase', '')}", '') for e in reversed(events[-12:])]
    if not activity:
        activity = [('No activity recorded. Start a workflow in another terminal.', 'muted')]
    return [('Work queue', work), ('Observed roles', actors), ('Phase metrics', metrics), ('Recent activity', activity)]
