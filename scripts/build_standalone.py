"""Build and smoke-test a one-file standalone Agent Toolbelt archive."""

import argparse
import hashlib
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def machine_name():
    value = platform.machine().lower()
    return {"amd64": "x86_64", "aarch64": "arm64"}.get(value, value)


def actual_target():
    system = platform.system().lower()
    names = {"darwin": "macos", "windows": "windows", "linux": "linux"}
    try:
        os_name = names[system]
    except KeyError as error:
        raise SystemExit(f"Unsupported operating system: {system}") from error
    return f"{os_name}-{machine_name()}"


def smoke(binary):
    subprocess.run([str(binary), "--help"], check=True, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix="atb-smoke-") as directory:
        result = subprocess.run(
            [str(binary), "explore", "standalone smoke"],
            cwd=directory,
            check=True,
            capture_output=True,
            text=True,
        )
        if "name: explore" not in result.stdout or "Task: standalone smoke" not in result.stdout:
            raise SystemExit("Standalone binary did not render its bundled phase resources")


def archive(binary, target, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    extension = ".zip" if target.startswith("windows-") else ".tar.gz"
    name = f"agent-toolbelt-{target}{extension}"
    destination = output_dir / name
    if extension == ".zip":
        with ZipFile(destination, "w", ZIP_DEFLATED) as package:
            package.write(binary, "atb.exe")
    else:
        with tarfile.open(destination, "w:gz") as package:
            package.add(binary, "atb")
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    (output_dir / f"{name}.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, help="Expected OS and architecture, e.g. macos-arm64")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    observed = actual_target()
    if observed != args.target:
        raise SystemExit(f"Expected {args.target}, runner reports {observed}")

    with tempfile.TemporaryDirectory(prefix="atb-pyinstaller-") as workspace:
        work = Path(workspace)
        launcher = work / "atb_launcher.py"
        launcher.write_text(
            "from agent_toolbelt.cli import main\n"
            "if __name__ == '__main__':\n"
            "    raise SystemExit(main())\n",
            encoding="utf-8",
        )
        hooks = work / "hooks"
        hooks.mkdir()
        # The app's workflow.py collides with an unrelated contrib hook for
        # the third-party package named "workflow". This module needs no hook.
        (hooks / "hook-workflow.py").write_text("datas = []\n", encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "PyInstaller",
                "--clean",
                "--noconfirm",
                "--onefile",
                "--name",
                "atb",
                "--collect-all",
                "agent_toolbelt",
                "--additional-hooks-dir",
                str(hooks),
                "--distpath",
                str(work / "dist"),
                "--workpath",
                str(work / "build"),
                "--specpath",
                str(work),
                str(launcher),
            ],
            cwd=work,
            check=True,
        )
        binary = work / "dist" / ("atb.exe" if target_is_windows(args.target) else "atb")
        smoke(binary)
        result = archive(binary, args.target, args.output_dir.resolve())
    print(result)


def target_is_windows(target):
    return target.startswith("windows-")


if __name__ == "__main__":
    main()
