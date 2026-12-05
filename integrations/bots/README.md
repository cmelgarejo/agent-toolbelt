# Read a Toolbelt run from a bot

The local MCP bridge lets a bot check the current phase and read the plan or design awaiting human review. Each server instance is scoped to one run. It opens Toolbelt's SQLite database read-only and exposes two tools:

- `get_run_status` gives the phase and any pending approval.
- `get_pending_review` gives the saved proposal and its exact handoff log ID.

Use `atb status RUN --log LOG` to inspect the handoff before running `atb approve RUN --log LOG` in your terminal. The MCP configuration grants the bot access to the selected proposal text. Use a run you intend to share with that bot and its model provider.

## Test locally on macOS

With Python 3.11 or later, run these commands from the Toolbelt checkout:

```sh
ATB_REPO=$(pwd)
MCP_VENV=$(mktemp -d "${TMPDIR:-/tmp}/atb-mcp.XXXXXXXX")
python3 -m venv "$MCP_VENV"
"$MCP_VENV/bin/python" -m pip install -r integrations/bots/requirements.txt
"$MCP_VENV/bin/python" -B integrations/bots/test_mcp.py
```

The test creates a temporary run, connects through MCP stdio, reads its pending plan, confirms an approval tool is unavailable, then observes a CLI approval. It uses a fixture harness and needs no bot, provider account, or API key.

## Connect to an existing run

Start a real test run with `./scripts/test-atb-hil-mac.sh` or use an existing run. Use its original state directory and run ID as the last arguments:

```text
Command: /absolute/path/to/venv/bin/python
Arguments: -B /absolute/path/to/agent-toolbelt/integrations/bots/mcp_server.py --home /absolute/path/to/state --run RUN_ID
```

| Host | Setup |
| --- | --- |
| [OpenMausBot](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md) | In **Plugins → MCP servers → Add server**, choose **Run a command**. Enter the executable and each argument separately. Enable it for the bot you want to use. |
| [OpenBot](https://github.com/nightly-labs/openbot/blob/main/docs/architecture/skills-and-plugins.md) | Add the local command as a stdio MCP server in OpenBot's MCP configuration. OpenBot passes the enabled tools to compatible provider sessions. |
| [Rakazo](https://github.com/elie222/rakazo/blob/main/docs/self-host-integrations.md) | Use a self-hosted installation that enables stdio MCP. An admin adds an allowlisted launcher, and the API and worker must have access to the launcher and the run's state. A hosted bot cannot read paths on your Mac through this local configuration. |

OpenMausBot is the shortest Mac setup for trying a real bot against the bridge. Setup on these apps is based on their documented MCP support. The automated test exercises the protocol with the official MCP client.
