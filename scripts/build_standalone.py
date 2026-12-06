"""Build and smoke-test a one-file standalone Agent Toolbelt archive."""

import argparse
import hashlib
import os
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


def smoke(binary, target, build_python):
    subprocess.run([str(binary), "--help"], check=True, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix="atb-smoke-") as directory:
        work = Path(directory)
        result = subprocess.run([str(binary), "explore", "standalone smoke"], cwd=work,
                                check=True, capture_output=True, text=True)
        if "name: explore" not in result.stdout or "Task: standalone smoke" not in result.stdout:
            raise SystemExit("Standalone binary did not render its bundled phase resources")

        probe_dir = work / "external"
        probe_dir.mkdir()
        if target.startswith("windows-"):
            command_dir = _write_windows_process_probe(probe_dir)
        else:
            command_dir = probe_dir
            probe = probe_dir / "codex"
            probe.write_text(
                "#!/bin/sh\n"
                "exec \"$ATB_SMOKE_EXTERNAL_PYTHON\" -c '\n"
                "import os\n"
                "names = (\"LD_LIBRARY_PATH\", \"LD_LIBRARY_PATH_ORIG\", \"DYLD_LIBRARY_PATH\", \"DYLD_LIBRARY_PATH_ORIG\", \"DYLD_FRAMEWORK_PATH\", \"DYLD_FRAMEWORK_PATH_ORIG\")\n"
                "values = [os.environ.get(name, \"\") for name in names]\n"
                "if os.environ.get(\"ATB_SMOKE_EXTERNAL_SENTINEL\") != \"preserved\" or any(\"_MEI\" in value for value in values):\n"
                "    raise SystemExit(\"external process inherited frozen library paths or lost its environment\")\n"
                "print(\"SENTINEL=preserved; loader paths clean\")\n"
                "'\n",
                encoding="utf-8",
            )
            probe.chmod(0o755)

        environment = os.environ.copy()
        environment["PATH"] = str(command_dir) + os.pathsep + environment.get("PATH", "")
        environment["ATB_SMOKE_EXTERNAL_PYTHON"] = build_python
        environment["ATB_SMOKE_EXTERNAL_SENTINEL"] = "preserved"
        result = subprocess.run(
            [str(binary), "doctor", "--repo", str(work), "--harness", "codex"],
            cwd=work,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        if "OK codex:" not in result.stdout or "SENTINEL=preserved" not in result.stdout:
            raise SystemExit(f"Standalone external process probe failed: {result.stdout} {result.stderr}")


def _write_windows_process_probe(probe_dir):
    project_dir = probe_dir / "source"
    project_dir.mkdir()
    project = project_dir / "Probe.csproj"
    project.write_text(
        "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup>"
        "<OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>"
        "<AssemblyName>codex</AssemblyName></PropertyGroup></Project>",
        encoding="utf-8",
    )
    (project_dir / "Program.cs").write_text(
        "using System; using System.Runtime.InteropServices; using System.Text; "
        "class Probe { [DllImport(\"kernel32.dll\", CharSet=CharSet.Unicode)] "
        "static extern uint GetDllDirectoryW(uint n, StringBuilder p); "
        "static void Main() { var b = new StringBuilder(4096); GetDllDirectoryW((uint)b.Capacity, b); "
        "var path = b.ToString(); var sentinel = Environment.GetEnvironmentVariable(\"ATB_SMOKE_EXTERNAL_SENTINEL\"); "
        "if (path.IndexOf(\"_MEI\", StringComparison.OrdinalIgnoreCase) >= 0 || sentinel != \"preserved\") Environment.Exit(1); "
        "Console.WriteLine(\"SENTINEL=preserved; DLL search path clean\"); } }",
        encoding="utf-8",
    )
    output_dir = probe_dir / "bin"
    subprocess.run(
        ["dotnet", "publish", str(project), "--configuration", "Release", "--output", str(output_dir)],
        cwd=project_dir,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return output_dir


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
        pyinstaller_environment = os.environ.copy()
        pyinstaller_environment["PYINSTALLER_CONFIG_DIR"] = str(work / "pyinstaller-config")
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
            env=pyinstaller_environment,
            check=True,
        )
        binary = work / "dist" / ("atb.exe" if target_is_windows(args.target) else "atb")
        smoke(binary, args.target, sys.executable)
        result = archive(binary, args.target, args.output_dir.resolve())
    print(result)


def target_is_windows(target):
    return target.startswith("windows-")


if __name__ == "__main__":
    main()
