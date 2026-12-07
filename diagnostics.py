"""Check local executables without starting a workflow."""

import shlex
import subprocess
import sys

from external_process import run_external


def compact_diagnostic(output):
    # JavaScript exceptions can include the entire minified source line.
    lines = [line.strip() for line in output.splitlines()]
    details = [line for line in lines if line and len(line) <= 400
               and not line.startswith("at ") and set(line) != {"^"}]
    return " | ".join(details[-3:])


def probe(command, repo):
    try:
        process = run_external(command, cwd=repo, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, errors="replace", timeout=10)
    except FileNotFoundError:
        return False, f"{command[0]} was not found on PATH"
    except subprocess.TimeoutExpired:
        return False, f"{shlex.join(command)} timed out after 10 seconds"
    except OSError as error:
        return False, str(error)
    if process.returncode:
        detail = compact_diagnostic(process.stderr) or compact_diagnostic(process.stdout)
        message = f"{shlex.join(command)} exited with code {process.returncode}"
        return False, f"{message}: {detail}" if detail else message
    return True, compact_diagnostic(process.stdout) or compact_diagnostic(process.stderr) or "available"


def run_doctor(repo, harnesses):
    python_ok = sys.version_info >= (3, 11)
    version = ".".join(str(part) for part in sys.version_info[:3])
    suffix = "" if python_ok else " (Python 3.11+ required)"
    print(f"{'OK' if python_ok else 'FAIL'} Python {version}{suffix}")
    healthy = python_ok
    for name in ("git", *harnesses):
        passed, detail = probe([name, "--version"], repo)
        print(f"{'OK' if passed else 'FAIL'} {name}: {detail}")
        healthy = healthy and passed
    if "pi" in harnesses:
        _, detail = probe(["node", "--version"], repo)
        print(f"INFO Node on PATH: {detail}. Pi may use its own runtime.")
    return int(not healthy)
