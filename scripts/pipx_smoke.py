#!/usr/bin/env python3
"""Install a wheel with an isolated pipx and exercise atb outside the checkout."""

from pathlib import Path
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

RUN_ID = "kept-run"
UPGRADE_FROM = os.environ.get(
    "ATB_UPGRADE_FROM", "git+https://github.com/cmelgarejo/agent-toolbelt.git"
)


def fail(message):
    raise SystemExit(message)


def clean_env(extra=None):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    if extra:
        env.update(extra)
    return env


def run(command, **kwargs):
    print("+", " ".join(map(str, command)), flush=True)
    kwargs.setdefault("env", clean_env())
    result = subprocess.run(command, text=True, **kwargs)
    if result.returncode != 0:
        fail(f"command failed ({result.returncode}): {' '.join(map(str, command))}\n{result.stdout or ''}{result.stderr or ''}")
    return result


def require_isolated_pipx():
    home = os.environ.get("PIPX_HOME")
    bindir = os.environ.get("PIPX_BIN_DIR")
    if not home or not bindir:
        fail("Set PIPX_HOME and PIPX_BIN_DIR to empty directories outside the checkout")
    default = (Path.home() / ".local" / "pipx").resolve()
    if Path(home).resolve() == default:
        fail("Refusing to use the default PIPX_HOME")
    Path(home).mkdir(parents=True, exist_ok=True)
    Path(bindir).mkdir(parents=True, exist_ok=True)


def outside_checkout(path):
    workspace = os.environ.get("GITHUB_WORKSPACE")
    if not workspace:
        return
    root = Path(workspace).resolve()
    resolved = Path(path).resolve()
    if resolved == root or root in resolved.parents:
        fail(f"{resolved} is inside the Git checkout")


def atb_path():
    bindir = Path(os.environ["PIPX_BIN_DIR"])
    for name in ("atb", "atb.exe"):
        candidate = bindir / name
        if candidate.is_file():
            return candidate
    fail(f"atb was not installed in {bindir}: {sorted(item.name for item in bindir.iterdir())}")


def venv_python():
    root = Path(os.environ["PIPX_HOME"]) / "venvs" / "agent-toolbelt"
    candidate = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not candidate.is_file():
        fail(f"pipx virtualenv is missing {candidate}")
    return candidate


def wheel_version(path):
    from zipfile import ZipFile
    with ZipFile(path) as archive:
        name = next(item for item in archive.namelist() if item.endswith(".dist-info/METADATA"))
        for line in archive.read(name).decode().splitlines():
            if line.startswith("Version: "):
                return line.split(": ", 1)[1]
    fail(f"{path} has no version metadata")


def pipx(*args, check=True):
    command = [sys.executable, "-m", "pipx", *args]
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, text=True, capture_output=True, env=clean_env())
    if check and result.returncode != 0:
        fail(f"pipx failed ({result.returncode}): {' '.join(args)}\n{result.stdout}{result.stderr}")
    return result


def seed(home, repo):
    home.mkdir(parents=True, exist_ok=True)
    (home / "operator-note.txt").write_text("keep this state\n")
    config = repo / "atb.toml"
    config.write_text('[checks]\ntest = "python -m unittest"\n')
    with sqlite3.connect(home / "runs.db") as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, request TEXT, criteria TEXT,
                repo TEXT, baseline TEXT, command TEXT, new_project INTEGER, phase TEXT, turn INTEGER);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task TEXT, kind TEXT,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP, data TEXT);
            CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, task TEXT, body TEXT);
        """)
        db.execute("""INSERT INTO runs(id, request, criteria, repo, baseline, command,
                                       new_project, phase, turn)
                      VALUES(?,?,?,?,?,?,?,?,1)""",
                   (RUN_ID, "Keep this run", '["ok"]', str(repo.resolve()), "{}", "true", 0, "completed"))
        db.execute("INSERT INTO events(task,kind,data) VALUES(?,?,?)",
                   (RUN_ID, "started", json.dumps({"baseline": {}, "recipe": {"name": "sdlc"}})))
    return hashlib.sha256(config.read_bytes()).hexdigest()


def git_repo(path):
    path.mkdir(parents=True)
    run(["git", "init", "-q"], cwd=path, capture_output=True)


def assert_state(atb, repo, home, config_hash):
    env = clean_env({"TOOLBELT_HOME": str(home)})
    result = run([atb, "runs", "--repo", str(repo)], cwd=repo, env=env, capture_output=True)
    if RUN_ID not in result.stdout:
        fail(f"saved run was not readable:\n{result.stdout}{result.stderr}")
    if hashlib.sha256((repo / "atb.toml").read_bytes()).hexdigest() != config_hash:
        fail("project atb.toml changed across reinstall")
    if (home / "operator-note.txt").read_text() != "keep this state\n":
        fail("TOOLBELT_HOME state was not preserved")
    if not (home / "runs.db").is_file():
        fail("runs.db disappeared")


def free_port():
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def serve_smoke(atb, repo, home):
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    env = clean_env({"TOOLBELT_HOME": str(home), "PYTHONUNBUFFERED": "1"})
    process = subprocess.Popen(
        [str(atb), "serve", "--repo", str(repo), "--port", str(port)],
        cwd=repo, env=env, stderr=subprocess.PIPE, text=True,
    )
    started = False
    try:
        deadline = time.time() + 45
        while time.time() < deadline:
            if process.poll() is not None:
                detail = process.stderr.read() if process.stderr else ""
                fail(f"atb serve exited early ({process.returncode}):\n{detail}")
            try:
                with urllib.request.urlopen(origin + "/", timeout=2) as response:
                    if response.status == 200:
                        started = True
                        break
            except urllib.error.URLError:
                time.sleep(0.25)
        if not started:
            detail = process.stderr.read() if process.stderr else ""
            fail(f"atb serve did not start:\n{detail}")
        with urllib.request.urlopen(origin + "/", timeout=5) as response:
            page = response.read().decode()
            if response.status != 200 or "app.js" not in page:
                fail("bundled web page was not served")
        for asset in ("/app.js", "/app.css", "/i18n.js"):
            with urllib.request.urlopen(origin + asset, timeout=5) as response:
                if response.status != 200 or not response.read():
                    fail(f"bundled asset missing: {asset}")
        try:
            urllib.request.urlopen(origin + "/api/v1/snapshot", timeout=5)
        except urllib.error.HTTPError as error:
            if error.code != 401:
                fail(f"unauthenticated API returned {error.code}")
        else:
            fail("unauthenticated API snapshot was accepted")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def tui_smoke(atb, repo, home):
    if os.name != "posix":
        print("tui pty skipped on this platform; curses is imported from the virtualenv")
        return
    import pty
    import select
    env = clean_env({"TOOLBELT_HOME": str(home), "TERM": "xterm-256color",
                     "COLUMNS": "100", "LINES": "30"})
    pid, fd = pty.fork()
    if pid == 0:
        import fcntl
        import struct
        import termios
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        os.chdir(repo)
        os.environ.clear()
        os.environ.update(env)
        os.execv(str(atb), [str(atb), "tui", "--repo", str(repo)])
    buffer = b""
    sent = False
    deadline = time.time() + 20
    try:
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.5)
            if not ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buffer += chunk
            if not sent and (b"Toolbelt" in buffer or b"Runs" in buffer or RUN_ID.encode() in buffer):
                time.sleep(0.2)
                os.write(fd, b"jq")
                sent = True
        if not sent:
            try:
                os.write(fd, b"q")
            except OSError:
                pass
        _, status = os.waitpid(pid, 0)
    finally:
        os.close(fd)
    text = buffer.decode("utf-8", "replace")
    if os.waitstatus_to_exitcode(status) != 0 or not any(token in text for token in ("Toolbelt", "Runs", RUN_ID)):
        fail(f"TUI navigation failed:\n{text}")
    print("tui pty navigation ok")


def functional_smoke(atb, work, python_bin):
    home = work / "state"
    fixture = work / "fixture"
    fresh = work / "init-repo"
    empty = work / "empty"
    git_repo(fresh)
    empty.mkdir()
    outside_checkout(empty)
    env = clean_env({"TOOLBELT_HOME": str(home)})
    help_text = run([atb, "--help"], cwd=empty, env=env, capture_output=True).stdout
    if "atb" not in help_text:
        fail("atb --help did not identify the command")
    rendered = run([atb, "explore", "packaging smoke"], cwd=empty, env=env, capture_output=True).stdout
    if "name: explore" not in rendered or "Task: packaging smoke" not in rendered:
        fail("installed prompt resources did not render")
    version = run([atb, "--version"], cwd=empty, env=env, capture_output=True).stdout.strip()
    expected = os.environ["ATB_EXPECT_VERSION"]
    if version != expected:
        fail(f"atb --version printed {version!r}, metadata says {expected!r}")
    meta = run([str(python_bin), "-c", "import importlib.metadata; print(importlib.metadata.version('agent-toolbelt'))"],
               cwd=empty, capture_output=True).stdout.strip()
    if meta != expected:
        fail(f"installed metadata is {meta!r}, wheel says {expected!r}")
    run([str(python_bin), "-c",
         "from atb_resources import resource_root\n"
         "root = resource_root()\n"
         "need = ['atb.toml','prompts/phase.md','skills/explore/SKILL.md',"
         "'web/index.html','web/app.js','web/app.css','web/i18n.js']\n"
         "missing = [item for item in need if not (root / item).is_file()]\n"
         "print(root)\n"
         "raise SystemExit('missing ' + ','.join(missing) if missing else 0)\n"],
        cwd=empty, capture_output=True)
    run([str(python_bin), "-c", "import curses; print('curses', curses.__name__)"],
        cwd=empty, capture_output=True)
    run([atb, "init", "--yes", "--repo", str(fresh), "--check", "test=python -m unittest"],
        cwd=empty, env=env, capture_output=True)
    if 'test = "python -m unittest"' not in (fresh / "atb.toml").read_text():
        fail("atb init did not write project configuration")
    doctor = subprocess.run([str(atb), "doctor", "--repo", str(fixture)], cwd=empty,
                            env=env, text=True, capture_output=True)
    if doctor.returncode not in (0, 1) or "OK Python" not in doctor.stdout or "OK git:" not in doctor.stdout:
        fail(f"atb doctor failed unexpectedly:\n{doctor.stdout}{doctor.stderr}")
    serve_smoke(atb, fixture, home)
    tui_smoke(atb, fixture, home)


def main():
    if len(sys.argv) != 2:
        fail("usage: pipx_smoke.py WHEEL")
    wheel = Path(sys.argv[1]).resolve()
    if not wheel.is_file():
        fail(f"wheel not found: {wheel}")
    require_isolated_pipx()
    work = Path(os.environ.get("ATB_SMOKE_WORKDIR") or Path(os.environ["PIPX_HOME"]).parent / "atb-smoke")
    if work.exists():
        import shutil
        shutil.rmtree(work)
    work.mkdir(parents=True)
    outside_checkout(work)
    os.environ["ATB_EXPECT_VERSION"] = wheel_version(wheel)
    fixture = work / "fixture"
    git_repo(fixture)
    home = work / "state"
    config_hash = seed(home, fixture)
    pipx("install", "--python", sys.executable, UPGRADE_FROM)
    previous = atb_path()
    outside_checkout(previous)
    assert_state(previous, fixture, home, config_hash)
    upgraded = pipx("upgrade", "agent-toolbelt", "--python", sys.executable, check=False)
    print(upgraded.stdout)
    print(upgraded.stderr)
    upgrade_text = upgraded.stdout + upgraded.stderr
    if upgraded.returncode != 0:
        if "cannot trust the Python interpreter" in upgrade_text:
            print("pipx upgrade requires a trusted interpreter; using reinstall from the same Git spec")
            upgraded = pipx("reinstall", "agent-toolbelt", "--python", sys.executable, check=False)
            print(upgraded.stdout)
            print(upgraded.stderr)
            upgrade_text = upgraded.stdout + upgraded.stderr
        if upgraded.returncode != 0 and "unchanged" not in upgrade_text:
            fail("pipx upgrade/reinstall failed")
    assert_state(atb_path(), fixture, home, config_hash)
    pipx("uninstall", "agent-toolbelt")
    pipx("install", "--python", sys.executable, str(wheel))
    installed = atb_path()
    outside_checkout(installed)
    assert_state(installed, fixture, home, config_hash)
    functional_smoke(installed, work, venv_python())
    evidence = Path(os.environ.get("ATB_SMOKE_EVIDENCE", "packaging-evidence"))
    evidence.mkdir(parents=True, exist_ok=True)
    report = evidence / f"smoke-{os.name}-py{sys.version_info.major}.{sys.version_info.minor}.txt"
    report.write_text(
        f"wheel {wheel.name}\nversion {os.environ['ATB_EXPECT_VERSION']}\n"
        f"python {sys.version.split()[0]}\nplatform {sys.platform}\n"
        "help render init doctor serve tui runs upgrade\n"
    )
    print(f"smoke passed; wrote {report}")


if __name__ == "__main__":
    main()
