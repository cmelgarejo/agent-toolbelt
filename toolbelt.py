"""Render one portable phase prompt for any coding harness."""
import argparse
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("phase", choices=["explore", "implement", "verify"])
parser.add_argument("task")
parser.add_argument("--handoff", type=Path)
args = parser.parse_args()
if args.phase != "explore" and not args.handoff:
    parser.error("This phase requires --handoff from the preceding phase")
print((root / "prompts/phase.md").read_text())
print((root / "skills" / args.phase / "SKILL.md").read_text())
print("Task:", args.task)
if args.handoff:
    print("Previous handoff:", args.handoff.read_text())
