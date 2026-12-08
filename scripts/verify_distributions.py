#!/usr/bin/env python3
"""Build the sdist and wheel, then check metadata and payload on both paths."""

from pathlib import Path
from zipfile import ZipFile
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "agent_toolbelt/resources/atb.toml",
    "agent_toolbelt/resources/prompts/phase.md",
    "agent_toolbelt/resources/skills/explore/SKILL.md",
    "agent_toolbelt/resources/skills/implement/SKILL.md",
    "agent_toolbelt/resources/skills/verify/SKILL.md",
    "agent_toolbelt/resources/web/index.html",
    "agent_toolbelt/resources/web/app.css",
    "agent_toolbelt/resources/web/app.js",
    "agent_toolbelt/resources/web/i18n.js",
    "atb_resources.py",
    "toolbelt.py",
    "agent_toolbelt/cli.py",
)
BANNED_PARTS = {
    ".git", "__pycache__", ".ds_store", "worktrees", ".env", "credentials",
    "id_rsa", "secrets",
}
BANNED_SUFFIXES = {".pem", ".key", ".p12", ".pyc"}


def run(command, **kwargs):
    print("+", " ".join(command), flush=True)
    subprocess.run(command, check=True, **kwargs)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail(message):
    raise SystemExit(message)


def wheel_payload(path):
    payload = {}
    with ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename
            if name.endswith(".dist-info/RECORD") or name.endswith(".dist-info/WHEEL"):
                continue
            payload[name] = hashlib.sha256(archive.read(name)).hexdigest()
    return payload


def metadata_text(path):
    with ZipFile(path) as archive:
        name = next(item for item in archive.namelist() if item.endswith(".dist-info/METADATA"))
        return archive.read(name).decode()


def entry_points(path):
    with ZipFile(path) as archive:
        name = next(item for item in archive.namelist() if item.endswith(".dist-info/entry_points.txt"))
        return archive.read(name).decode()


def assert_safe(names):
    for name in names:
        parts = {part.casefold() for part in Path(name).parts}
        if parts & BANNED_PARTS or Path(name).suffix.casefold() in BANNED_SUFFIXES:
            fail(f"distribution contains local or secret-like path: {name}")
        if Path(name).name.startswith("test_"):
            fail(f"distribution contains a test module: {name}")


def assert_wheel(path, version):
    payload = wheel_payload(path)
    assert_safe(payload)
    missing = [item for item in REQUIRED if item not in payload]
    if missing:
        fail("wheel is missing " + ", ".join(missing))
    metadata = metadata_text(path)
    for line in (
        "Name: agent-toolbelt",
        f"Version: {version}",
        "Requires-Python: >=3.11",
    ):
        if line not in metadata:
            fail(f"{path.name} metadata does not contain {line}")
    if "Requires-Dist: rich" not in metadata or "windows-curses" not in metadata:
        fail(f"{path.name} metadata is missing runtime dependencies")
    if "atb = agent_toolbelt.cli:main" not in entry_points(path):
        fail(f"{path.name} is missing the atb entry point")
    if "License-Expression: MIT" not in metadata:
        fail(f"{path.name} metadata is missing the MIT license expression")
    if not any(name == "LICENSE" or name.endswith("/LICENSE") for name in payload):
        fail(f"{path.name} is missing the LICENSE file")
    if not any(name.startswith("agent_toolbelt/resources/web/") for name in payload):
        fail(f"{path.name} is missing the web client")
    return payload


def sdist_names(path):
    with tarfile.open(path) as archive:
        return [member.name.split("/", 1)[1] if "/" in member.name else member.name
                for member in archive.getmembers() if member.isfile()]


def project_version():
    import tomllib
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["project"]["version"]


def build_pair():
    for path in (ROOT / "dist", ROOT / "build", ROOT / "packaging-evidence"):
        if path.exists():
            shutil.rmtree(path)
    for path in ROOT.glob("*.egg-info"):
        shutil.rmtree(path)
    evidence = ROOT / "packaging-evidence"
    evidence.mkdir()
    run([sys.executable, "-m", "build", "--sdist", "--outdir", "dist"], cwd=ROOT)
    sdists = list((ROOT / "dist").glob("*.tar.gz"))
    if len(sdists) != 1:
        fail(f"expected one sdist, found {sdists}")
    sdist = sdists[0]
    with tempfile.TemporaryDirectory(prefix="atb-sdist-") as directory:
        with tarfile.open(sdist) as archive:
            extract_kwargs = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
            archive.extractall(directory, **extract_kwargs)
        unpacked = next(Path(directory).iterdir())
        run([sys.executable, "-m", "build", "--wheel", "--outdir", str(ROOT / "dist")], cwd=unpacked)
    wheels = list((ROOT / "dist").glob("*.whl"))
    if len(wheels) != 1:
        fail(f"expected one wheel built from the sdist, found {wheels}")
    published = wheels[0]
    with tempfile.TemporaryDirectory(prefix="atb-direct-wheel-") as directory:
        run([sys.executable, "-m", "build", "--wheel", "--outdir", directory], cwd=ROOT)
        direct = next(Path(directory).glob("*.whl"))
        direct_payload = assert_wheel(direct, project_version())
    published_payload = assert_wheel(published, project_version())
    if direct_payload != published_payload:
        only_direct = sorted(set(direct_payload) - set(published_payload))
        only_published = sorted(set(published_payload) - set(direct_payload))
        changed = sorted(name for name in set(direct_payload) & set(published_payload)
                         if direct_payload[name] != published_payload[name])
        fail("wheel built from the tree does not match the wheel built from the sdist: "
             f"only in tree={only_direct}, only in sdist={only_published}, changed={changed}")
    names = sdist_names(sdist)
    assert_safe(names)
    for relative in ("LICENSE", "atb.toml", "prompts/phase.md", "skills/explore/SKILL.md",
                     "agent_toolbelt/resources/web/index.html", "agent_toolbelt/resources/web/app.js",
                     "README.md", "pyproject.toml", "setup.py"):
        if relative not in names:
            fail(f"sdist is missing {relative}")
    for marker in (".github/", "integrations/", "scripts/", "test_workflow.py", "DESIGN.md"):
        if any(name.startswith(marker) or name == marker for name in names):
            fail(f"sdist contains {marker}")
    run([sys.executable, "-m", "twine", "check", "--strict", str(sdist), str(published)], cwd=ROOT)
    listing = evidence / "contents.txt"
    listing.write_text(
        "sdist\n" + "\n".join(sorted(names)) + "\n\nwheel\n" + "\n".join(sorted(published_payload)) + "\n"
    )
    sums = evidence / "SHA256SUMS"
    lines = [f"{sha256(path)}  {path.name}" for path in (published, sdist)]
    sums.write_text("\n".join(lines) + "\n")
    license_status = evidence / "license-status.txt"
    present = [name for name in ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING")
               if (ROOT / name).is_file()]
    if present:
        license_status.write_text("present: " + ", ".join(present) + "\n")
    else:
        license_status.write_text(
            "missing: public PyPI and TestPyPI uploads are blocked until the owner adds a license file\n"
        )
    print(sums.read_text(), end="")
    return published


def check_only(dist, sums_path, version):
    sums = {}
    for line in Path(sums_path).read_text().splitlines():
        digest, name = line.split(None, 1)
        sums[name.strip()] = digest
    artifacts = [path for path in Path(dist).iterdir() if path.suffix in {".gz", ".whl"} or path.name.endswith(".tar.gz")]
    if not artifacts:
        fail(f"no distributions in {dist}")
    for path in artifacts:
        recorded = sums.get(path.name)
        if recorded != sha256(path):
            fail(f"checksum mismatch for {path.name}")
        print(f"checksum ok {path.name}")
    wheels = [path for path in artifacts if path.suffix == ".whl"]
    if len(wheels) != 1:
        fail("expected exactly one wheel")
    assert_wheel(wheels[0], version)
    print(f"metadata ok {wheels[0].name} {version}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true",
                        help="Verify downloaded dist files against SHA256SUMS and the expected version")
    parser.add_argument("--dist", type=Path, default=Path("dist"))
    parser.add_argument("--sums", type=Path, default=Path("packaging-evidence/SHA256SUMS"))
    parser.add_argument("--version")
    args = parser.parse_args()
    if args.check_only:
        version = args.version or os.environ.get("ATB_EXPECT_VERSION")
        if not version:
            fail("pass --version or ATB_EXPECT_VERSION")
        check_only(args.dist, args.sums, version)
        return
    os.chdir(ROOT)
    build_pair()


if __name__ == "__main__":
    main()
