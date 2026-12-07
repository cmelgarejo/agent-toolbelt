"""Background ATB task launcher used by the terminal form."""
from pathlib import Path
import os
import subprocess
import sys
import uuid

from recipes import resolve_recipe, AGENT_PHASES
from external_process import run_external


def launch_task(home, repository, request, workflow='sdlc', check='', harness=''):
    repo = Path(repository).expanduser().resolve()
    if not request.strip():
        raise ValueError('Repository and request are required.')
    result = run_external(['git', '-C', str(repo), 'rev-parse', '--show-toplevel'],
                          capture_output=True, text=True)
    if result.returncode:
        raise ValueError('Repository must be an initialized Git checkout with a committed HEAD.')
    repo = Path(result.stdout.strip()).resolve()
    resolve_recipe(repo, workflow, check.strip() or None, {*AGENT_PHASES, 'explore', 'implement', 'verify'})
    from workflow import HARNESSES, HANDOFF_FIELDS
    if harness and harness not in HARNESSES:
        raise ValueError('Unknown harness: ' + harness)
    # Use our own entry point, including pipx and frozen one-file distributions.
    command = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, '-B', str(Path(__file__).with_name('toolbelt.py'))]
    command += ['workflow', '--repo', str(repo), '--worktree', '--worktree-config']
    if check.strip():
        command += ['--check', check.strip()]
    if harness:
        for phase in HANDOFF_FIELDS:
            command += ['--' + phase, harness]
    command += ['--', workflow, request.strip()]
    home = Path(home).resolve()
    logs = home / 'tui-launches'
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / (uuid.uuid4().hex + '.log')
    environment = dict(os.environ, TOOLBELT_HOME=str(home))
    if getattr(sys, 'frozen', False):
        environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    options = {'start_new_session': True} if os.name == 'posix' else {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    with path.open('wb') as output:
        process = subprocess.Popen(command, cwd=repo, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, **options)
    return process, path
