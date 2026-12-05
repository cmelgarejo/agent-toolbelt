# Watch Toolbelt in Pixel Agents

The standalone Pixel Agents app can display one character per Toolbelt run. Its label shows the current phase, whether it needs attention, and the latest independent test result. An existing snapshot also appears when a browser connects after the run completes.

## Build and start on macOS

Install Python 3.11+, Git, and Node.js 22. From the Toolbelt checkout, build the patched standalone app once:

```sh
ATB_REPO=$(pwd)
PIXEL_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/atb-pixel.XXXXXXXX")
mkdir "$PIXEL_ROOT/app" "$PIXEL_ROOT/runs" "$PIXEL_ROOT/home"
git -C "$PIXEL_ROOT/app" init -q
git -C "$PIXEL_ROOT/app" fetch --depth=1 \
  https://github.com/pixel-agents-hq/pixel-agents.git 4dd14d612fd37d89ffbbc977959f572395c4eec8
git -C "$PIXEL_ROOT/app" switch --detach FETCH_HEAD
git -C "$PIXEL_ROOT/app" apply "$ATB_REPO/integrations/pixel-agents/adapter.patch"
(cd "$PIXEL_ROOT/app" && npm ci && npm run build)

printf 'Run the test with snapshot directory %s/runs\n' "$PIXEL_ROOT"
HOME="$PIXEL_ROOT/home" PIXEL_AGENTS_ATB_DIR="$PIXEL_ROOT/runs" \
  node "$PIXEL_ROOT/app/dist/cli.js" --host 127.0.0.1 --no-terminal
```

Open the URL printed by Pixel Agents. The sample launch uses a separate home for the office settings. To use your existing Pixel Agents settings and Claude sessions, launch the standalone app with your usual `HOME`.

The adapter is included as a patch pinned to the source revision above. Start that build for the test. This patch wires the standalone server, and the browser UI displays its workflow messages.

## Run a live test

From another terminal in your Toolbelt checkout, use the snapshot directory printed by the previous command:

```sh
./scripts/test-atb-pixel-agents-mac.sh /path/to/atb-pixel.XXXXXXXX/runs
```

The test runs a fresh SDLC in an isolated Git worktree. Agy plans and reviews, Codex implements and documents, and Toolbelt checks the exact bytes in `answer.txt`. The script prints the run ID and the location of the report. Look for that run's `ATB` character, then for `completed` and `test:pass` on its label.

For any existing run, use its original `TOOLBELT_HOME` and publish its status yourself:

```sh
atb watch "$RUN" --pixel-agents "$PIXEL_ROOT/runs"
```

Use `--once` to publish the current saved status and exit. To remove a character, stop its watcher and delete that run's `$RUN.json` from the snapshot directory. Multiple runs can share one directory. The V1 snapshot protocol is the same as [Pixtuoid's](../pixtuoid/README.md#snapshot-format).
