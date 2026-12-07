"""Background ATB task launcher used by the terminal form."""
from pathlib import Path
import os
import subprocess
import signal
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
    command = ['workflow', '--repo', str(repo), '--worktree', '--worktree-config']
    if check.strip():
        command += ['--check', check.strip()]
    if harness:
        for phase in HANDOFF_FIELDS:
            command += ['--' + phase, harness]
    command += ['--', workflow, request.strip()]
    return launch_worker(home, command, repo)


def launch_worker(home, arguments, repo):
    # Reuse this installation, including frozen one-file distributions.
    entry = [sys.executable] if getattr(sys, 'frozen', False) else [
        sys.executable, '-B', str(Path(__file__).with_name('toolbelt.py').resolve())]
    home = Path(home).resolve()
    logs = home / 'tui-launches'
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / (uuid.uuid4().hex + '.log')
    environment = dict(os.environ, TOOLBELT_HOME=str(home))
    if getattr(sys, 'frozen', False):
        environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    options = {'start_new_session': True} if os.name == 'posix' else {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    with path.open('wb') as output:
        process = subprocess.Popen([*entry, *arguments], cwd=repo, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, **options)
    return process, path

def signal_worker(process, action):
    if process.poll() is not None:
        raise ValueError("Worker has already exited")
    if os.name != 'posix':
        raise ValueError("Process controls require macOS or Linux")
    signals = {'pause': signal.SIGSTOP, 'continue': signal.SIGCONT, 'stop': signal.SIGINT}
    os.killpg(process.pid, signals[action])
