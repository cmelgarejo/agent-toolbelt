"""Setuptools hooks to bundle the source tree's canonical data files."""

from pathlib import Path
import shutil

from setuptools import setup
from setuptools.command.build_py import build_py


ROOT = Path(__file__).parent
RESOURCE_FILES = [
    Path("atb.toml"),
    Path("prompts/phase.md"),
    *sorted(Path("skills").glob("*/SKILL.md")),
]
WEB_FILES = sorted((ROOT / "agent_toolbelt" / "resources" / "web").glob("*"))


class BuildPy(build_py):
    def run(self):
        super().run()
        destination = Path(self.build_lib) / "agent_toolbelt" / "resources"
        for relative in RESOURCE_FILES:
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, target)
        for path in WEB_FILES:
            if path.is_file():
                target = destination / "web" / path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)

    def get_outputs(self, include_bytecode=1):
        outputs = super().get_outputs(include_bytecode)
        destination = Path(self.build_lib) / "agent_toolbelt" / "resources"
        outputs.extend(str(destination / relative) for relative in RESOURCE_FILES)
        outputs.extend(str(destination / "web" / path.name) for path in WEB_FILES if path.is_file())
        return outputs


setup(
    py_modules=sorted(
        path.stem for path in ROOT.glob("*.py")
        if not path.stem.startswith("test_") and path.name != "setup.py"
    ),
    cmdclass={"build_py": BuildPy},
)
