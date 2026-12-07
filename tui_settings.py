"""Validated, comment-preserving settings form for the current checkout."""
import copy
import os
import math
from pathlib import Path
import re
import tomllib

from repo_init import project_root, set_value, _validate_config, toml_equal
from skill_config import DEFAULT_CONFIG, validate_url
from tui_presentation import THEMES
from tui_i18n import resolve_language
from workflow import HANDOFF_FIELDS, HARNESSES


def validate_tui(config):
    options = config.get('tui', {})
    if not isinstance(options, dict):
        raise ValueError('[tui] must be a table')
    if options.get('theme', 'midnight') not in THEMES:
        raise ValueError('Unknown TUI theme')
    resolve_language(options.get('language', 'auto'))
    interval = options.get('refresh_interval', 1)
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or not .25 <= interval <= 60:
        raise ValueError('Refresh interval must be 0.25–60 seconds')


class ConfigForm:
    def __init__(self, repo):
        self.path = project_root(Path(repo)) / 'atb.toml'
        if self.path.is_symlink():
            raise ValueError('Cannot edit a symlink: ' + str(self.path))
        self.original = self.path.read_bytes() if self.path.exists() else None
        self.text = (self.original if self.original is not None else DEFAULT_CONFIG.read_bytes()).decode('utf-8')
        self.config = tomllib.loads(self.text)
        _validate_config(self.config, self.path)
        validate_tui(self.config)
        self.fields = []
        for table, names in [('checks', ('test', 'lint', 'typecheck', 'build')),
                             ('harnesses', HANDOFF_FIELDS), ('skills', self.config.get('skills', {})),
                             ('phase_skills', HANDOFF_FIELDS), ('tui', ('theme', 'language', 'refresh_interval'))]:
            for key in names:
                default = {'theme': 'midnight', 'language': 'auto', 'refresh_interval': 1}.get(key, '')
                value = self.config.get(table, {}).get(key, default)
                display = ','.join(value) if isinstance(value, list) else 'false' if value is False else str(value)
                self.fields.append((table, key, display))
        self.fields.append(('skills', '+', ''))
        self.values = [value for _, _, value in self.fields]

    def save(self):
        updated = self.text
        expected = copy.deepcopy(self.config)
        for (table, key, original), text in zip(self.fields, self.values):
            if text == original:
                continue
            value = text.strip()
            if key == '+':
                if not value:
                    continue
                key, separator, value = value.partition('=')
                key, value = key.strip(), value.strip()
                if not separator or not re.fullmatch(r'[A-Za-z0-9_-]+', key) or not value:
                    raise ValueError('New skill must be NAME=PATH or NAME=HTTPS_URL')
            elif not value and table in ('checks', 'harnesses', 'tui'):
                continue  # Blank retains existing/default values; phase skill blank clears.
            if table == 'phase_skills':
                value = [name.strip() for name in value.split(',') if name.strip()]
            elif table == 'skills':
                if value == 'false':
                    value = False
                elif '://' in value:
                    validate_url(value)
                elif not value.lower().endswith('.md'):
                    raise ValueError('Skill source must be a Markdown path or HTTPS URL')
            elif table == 'tui' and key == 'refresh_interval':
                value = float(value)
                if not .25 <= value <= 60:
                    raise ValueError('Refresh interval must be 0.25–60 seconds')
            elif table == 'tui' and key == 'theme' and value not in THEMES:
                raise ValueError('Unknown theme: ' + value)
            elif table == 'tui' and key == 'language':
                resolve_language(value)
            updated = set_value(updated, table, key, value)
            expected.setdefault(table, {})[key] = value
        parsed = tomllib.loads(updated)
        _validate_config(parsed, self.path)
        validate_tui(parsed)
        if not toml_equal(parsed, expected):
            raise ValueError('Configuration edit would alter unrelated settings')
        # Same exclusive lock/atomic replace protocol used by atb init.
        lock = self.path.with_name(self.path.name + '.lock')
        with lock.open('xb') as output:
            try:
                if self.path.is_symlink() or (self.path.read_bytes() if self.path.exists() else None) != self.original:
                    raise ValueError('atb.toml changed while editing; reopen settings')
                if self.original is not None:
                    os.chmod(lock, self.path.stat().st_mode & 0o777)
                output.write(updated.encode('utf-8'))
                output.flush()
                os.fsync(output.fileno())
                output.close()
                if self.path.is_symlink() or (self.path.read_bytes() if self.path.exists() else None) != self.original:
                    raise ValueError('atb.toml changed while editing; reopen settings')
                os.replace(lock, self.path)
            except BaseException:
                output.close()
                lock.unlink(missing_ok=True)
                raise
        return self.path
