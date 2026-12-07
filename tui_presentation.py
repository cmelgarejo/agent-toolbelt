"""Terminal presentation and preferences, independent of the event store."""
from pathlib import Path
import io
import math
import tomllib
import time
from datetime import datetime, timezone
from tui_i18n import tr, resolve_language, local_number
from recipes import RECIPES

from rich.console import Console
from rich.markdown import Markdown

THEME_COLORS = {
    'midnight': (17, 252, (6, 2, 3, 1)),
    'ember': (52, 252, (3, 2, 5, 1)),
    'light': (255, 235, (4, 2, 5, 1)),
    'terminal': (-1, 252, (6, 2, 3, 1)),
    'aurora': (234, 255, (117, 120, 222, 204)),
    'ocean': (233, 253, (81, 121, 215, 203)),
    'neon': (232, 255, (213, 118, 227, 197)),
}
THEMES = tuple(THEME_COLORS)
PHASE_COLORS = {
    'aurora': (117, 183, 120, 222, 210, 159),
    'ocean': (81, 111, 121, 215, 183, 159),
    'neon': (213, 81, 118, 227, 203, 147),
}
PHASES = ('plan', 'design', 'implement', 'test', 'review', 'document')


def spinner(tick=None):
    frames = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
    return frames[int((time.monotonic() if tick is None else tick) * 8) % len(frames)]


def activity_focus(selected, executions, language='en', tick=None):
    if not selected or selected.get('phase') in ('completed', 'done', 'abandoned'):
        return None
    active = next((e for e in reversed(executions) if e['phase'] == selected.get('phase') and e['status'] == 'running'), None)
    if active is None:
        return None
    elapsed = ''
    try:
        start = datetime.fromisoformat(active['started_at']).replace(tzinfo=timezone.utc)
        seconds = max(0, int((datetime.now(timezone.utc) - start).total_seconds()))
        elapsed = f' {seconds // 60:02}:{seconds % 60:02}'
    except (ValueError, TypeError, KeyError):
        pass
    frame = spinner(tick)
    return f"{frame} {tr('Observed start', language)}: {tr(active['phase'], language)} · {active.get('harness') or '?'}{elapsed}"



def task_status(selected, executions, events, language, tick):
    if not selected:
        return None
    phase = selected['phase']
    if phase not in ('completed', 'done'):
        focus = activity_focus(selected, executions, language, tick)
        if focus:
            return focus
        latest = next((event for event in reversed(events)
                       if event.get('phase') == phase and event['type'] in
                       ('attempt_started', 'attempt_finished')), {})
        if latest.get('outcome') == 'failed':
            diagnostic = latest.get('diagnostic')
            label = f"{tr('failed', language)} · {tr(phase, language)}"
            return f"{label} · {diagnostic}" if diagnostic else label
        return tr(phase, language)
    started = next((event for event in events if event['type'] == 'started'), {})
    finished = next((event for event in reversed(events)
                     if event['type'] in ('handoff', 'phase_finished', 'attempt_finished')
                     and event.get('phase')), {})
    label = tr('completed', language)
    if finished:
        label += ' · ' + tr(finished['phase'], language)
    try:
        seconds = max(0, int((datetime.fromisoformat(finished['timestamp']) -
                              datetime.fromisoformat(started['timestamp'])).total_seconds()))
    except (KeyError, TypeError, ValueError):
        return label
    return f"{label} · {tr('Total time', language)} {seconds // 60:02}:{seconds % 60:02}"


def preferences(repo, refresh=None, theme=None, language=None):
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
    return {'refresh_interval': float(interval), 'theme': chosen,
            'language': resolve_language(language if language is not None else config.get('language'))}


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


def dashboard_panels(rows, selected, executions, events, role_filter=None, language="en", tick=None):
    """Content for a selected run, with measured evidence only."""
    t = lambda message: tr(message, language)
    n = lambda value: local_number(value, language)
    if selected and selected['phase'] in ('completed', 'done', 'abandoned'):
        executions = [dict(e, status='unknown') if e['status'] == 'running' else e
                      for e in executions]
    visible = [e for e in executions if not role_filter or e['role'] == role_filter]
    workflow = selected.get('workflow', '') if selected else ''
    phases = list(RECIPES.get(workflow, dict.fromkeys(e['phase'] for e in executions if e.get('phase'))))
    if selected and selected.get('phase') not in phases and selected.get('phase') not in ('completed', 'done', 'abandoned'):
        phases.append(selected['phase'])
    saved_recipe = next((e.get('recipe', {}) for e in events if e['type'] == 'started'), {})
    if saved_recipe.get('phases'):
        phases = list(saved_recipe['phases'])
    current = selected.get('phase', '') if selected else ''
    flow = [('[' + t(p) + ']' if p == current else t(p)) for p in phases]
    work = [('SDLC  ' + ' > '.join(flow[:3]), 'accent'),
            ('      ' + ' > '.join(flow[3:]), 'accent')]
    for row in rows:
        work.append((f"{'>' if selected and row['id'] == selected['id'] else ' '} {t(row['phase']):<14} {row['request']}", 'phase:' + row['phase'] if selected and row['id'] == selected['id'] else ''))
    actors = [(t('ROLE / HARNESS              STATE'), 'muted')]
    for e in reversed(visible):
        m = e['metrics']
        duration = f"{m['duration_ms'] / 1000:.1f}s" if m.get('duration_ms') is not None else spinner(tick) if e['status'] == 'running' else '—'
        if language != 'en':
            duration = duration.replace('.', ',')
        state = e['status']
        tone = 'good' if state == 'accepted' else 'warn' if state == 'running' else 'bad'
        actors.append((f"{t(e['role'] or 'Unknown'):<16} {e['harness'] or '?':<9} {t(state)}", 'phase:' + (e.get('phase') or '')))
        actors.append((f"  {duration} · tokens {spinner(tick) if e['status'] == 'running' and token_total(m.get('tokens')) is None else n(token_total(m.get('tokens')))}", 'muted'))
    if not visible:
        actors.append((t('No observed executions yet.'), 'muted'))
    if any(e['status'] == 'running' for e in visible):
        actors.append((t('Waiting for an execution result.'), 'muted'))
    totals = []
    for phase in dict.fromkeys(e['phase'] for e in visible):
        group = [e for e in visible if e['phase'] == phase]
        durations = [e['metrics']['duration_ms'] for e in group if e['metrics'].get('duration_ms') is not None]
        tokens = [token_total(e['metrics'].get('tokens')) for e in group]
        tokens = [n for n in tokens if n is not None]
        active = any(e['status'] == 'running' for e in group)
        totals.append((phase, sum(durations) if durations else None, sum(tokens) if tokens else None, active))
    metrics = [(t('PHASE          TIME / TOKENS'), 'muted')]

    for phase, duration, tokens, active in totals:
        progress = spinner(tick) if active else ''
        elapsed = n(duration / 1000) + 's' if duration is not None else progress or t('unavailable')
        count = n(tokens) if tokens is not None else progress or t('unavailable')
        metrics.append((f"{t(phase or '?'):<14} {elapsed} · {count} tokens {progress if duration is not None or tokens is not None else ''}", 'phase:' + (phase or '')))
    if not totals:
        metrics.append((t('Metrics appear after a harness reports them.'), 'muted'))
    activity = [(f"#{e['id']} {e.get('timestamp', '')} {t(e['type'])} {t(e.get('phase', ''))}", '') for e in reversed(events[-12:])]
    if not activity:
        activity = [(t('No activity recorded. Start a workflow in another terminal.'), 'muted')]
    return [(t('Work queue'), work), (t('Observed roles'), actors), (t('Phase metrics'), metrics), (t('Recent activity'), activity)]
