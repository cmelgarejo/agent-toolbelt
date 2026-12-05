# Watch Toolbelt in Pixtuoid

Build the adapter from a pinned [Pixtuoid](https://github.com/pixtuoid/pixtuoid) revision. You'll need Git and Rust installed through [rustup](https://rustup.rs/). Pixtuoid's toolchain file selects the compiler. On macOS, install the Xcode command line tools if Cargo reports a missing compiler or linker.

From your Toolbelt checkout, prepare a separate build directory:

```sh
ATB_REPO=$(pwd)
PIXTUOID_TEST=$(mktemp -d "${TMPDIR:-/tmp}/atb-pixtuoid.XXXXXXXX")
PIXTUOID_REV=79fd62afaddd74ded3e11a8b064b62defd098699
mkdir "$PIXTUOID_TEST/pixtuoid" "$PIXTUOID_TEST/runs"
git -C "$PIXTUOID_TEST/pixtuoid" init -q
git -C "$PIXTUOID_TEST/pixtuoid" fetch --depth=1 https://github.com/pixtuoid/pixtuoid.git "$PIXTUOID_REV"
git -C "$PIXTUOID_TEST/pixtuoid" switch --detach FETCH_HEAD
git -C "$PIXTUOID_TEST/pixtuoid" apply "$ATB_REPO/integrations/pixtuoid/adapter.patch"
(cd "$PIXTUOID_TEST/pixtuoid" && cargo build --locked -p pixtuoid --no-default-features)
printf 'Pixtuoid build and snapshots: %s\n' "$PIXTUOID_TEST"
```

Close your current Pixtuoid instance so the patched one can use its local hook socket. Launch it with the snapshot directory enabled:

```sh
PIXTUOID_ATB_DIR="$PIXTUOID_TEST/runs" "$PIXTUOID_TEST/pixtuoid/target/debug/pixtuoid" run
```

In another terminal, set `PIXTUOID_TEST` to the printed directory and use the same `TOOLBELT_HOME` as your run. Try a saved run first:

```sh
atb watch "$RUN" --pixtuoid "$PIXTUOID_TEST/runs" --once
```

Look for `atb completed <short-id>` if the run finished. For a live test, start `atb sdlc --worktree` in another terminal, copy the printed run ID to `RUN`, and leave the watcher running:

```sh
atb watch "$RUN" --pixtuoid "$PIXTUOID_TEST/runs"
```

Each run gets its own sprite and label, alongside any native harness sessions Pixtuoid already tracks. The sprite works during an active attempt and shows Pixtuoid's attention indicator if an attempt fails, is interrupted, or needs repair. Resume the same run and the sprite returns to work. Its label retains the latest independent test result when available and gains a `PR` marker after Toolbelt records publication. The badge can clip long labels in compact layouts. Short phases can finish between polls. The final label and test result persist in the snapshot.

Run one watcher per run. You can visualize multiple runs by pointing their watchers at the same directory. Stop a watcher with Ctrl-C. The last snapshot stays available when Pixtuoid restarts. To clear a sprite, stop its watcher and remove that run's `$RUN.json` from the snapshot directory.

## Snapshot format

Toolbelt writes one JSON file per run via atomic replacement. Pixtuoid reads the latest snapshot and ignores unsupported versions. V1 contains the full run ID, phase, status (`pending`, `running`, `blocked`, or `completed`), test result (`pass`, `fail`, or `null`), and a draft PR boolean. Requests, logs, diffs, working directories and PR URLs stay in Toolbelt.

Run the adapter tests from the patched Pixtuoid checkout:

```sh
cargo test --locked -p pixtuoid --no-default-features --lib runtime::atb
```
