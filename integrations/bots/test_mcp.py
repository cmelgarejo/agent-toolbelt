"""Exercise the MCP bridge against a real Toolbelt run and a fixture harness."""

import asyncio
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


HERE = Path(__file__).resolve().parent
CLI = HERE.parents[1] / "toolbelt.py"


async def check():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        project, state, bin_dir = root / "project", root / "state", root / "bin"
        project.mkdir()
        bin_dir.mkdir()
        (project / "atb.toml").touch()
        fixture = bin_dir / "fixture.py"
        fixture.write_text("""import json
import sys

handoff = json.loads(sys.argv[-1].split("Return a JSON file: ")[-1].splitlines()[0])
handoff.update(summary="Fixture plan", steps=["Write the answer"])
print(json.dumps(handoff))
""")
        launcher = bin_dir / "claude"
        launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
                            f"{shlex.quote(str(fixture))} \"$@\"\n")
        launcher.chmod(0o755)
        env = dict(os.environ, TOOLBELT_HOME=str(state),
                   PATH=str(bin_dir) + os.pathsep + os.environ["PATH"])

        def atb(*args):
            return subprocess.run([sys.executable, "-B", CLI, *args], env=env, cwd=project,
                                  capture_output=True, text=True)

        start = atb("workflow", "plan", "Draft a plan", "--human-review", "--plan", "claude")
        assert start.returncode == 3, start.stderr
        run = start.stderr.splitlines()[0].removeprefix("Run ")
        params = StdioServerParameters(command=sys.executable, args=[
            "-B", str(HERE / "mcp_server.py"), "--home", str(state), "--run", run,
        ])
        database = state / "runs.db"
        before = database.read_bytes()
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                assert {tool.name for tool in tools} == {"get_run_status", "get_pending_review"}
                assert all(tool.annotations.readOnlyHint for tool in tools)
                status = (await session.call_tool("get_run_status", {})).structuredContent
                assert status["run"] == run and status["phase"] == "plan", status
                review = (await session.call_tool("get_pending_review", {})).structuredContent
                assert review["handoff"]["details"]["steps"] == ["Write the answer"], review
                log = str(review["pending_approval"]["log"])
                assert (await session.call_tool("approve", {"log": log})).isError
                assert database.read_bytes() == before

                approval = atb("approve", run, "--log", log)
                assert approval.returncode == 0, approval.stderr
                assert (await session.call_tool("get_run_status", {})).structuredContent["phase"] == "completed"
                assert (await session.call_tool("get_pending_review", {})).structuredContent["pending_approval"] is None
        print("PASS: MCP sees the pending plan and the human approval for a single run")


if __name__ == "__main__":
    asyncio.run(check())
