# Release runbook

`pyproject.toml` is the only version source. The production tag `vX.Y.Z` must match that version. `atb --version` reads the installed distribution metadata and does not copy the number into code.

The package workflow builds one sdist and one wheel, checks them with `twine check --strict`, rebuilds a wheel from the sdist, and installs that same wheel with pipx on Windows, macOS, and Linux for Python 3.11 and 3.13. Publish jobs download those files. They do not build again.

## Operator actions still required

The GitHub environments, tag rules, pending publishers, and MIT license are in place.

1. **The license is MIT.** `LICENSE` is included in the sdist and the wheel. The SPDX expression is `MIT`.
2. **Keep the distribution name `agent-toolbelt`.** The command stays `atb`. On 7 December 2026, [pypi.org/project/atb](https://pypi.org/project/atb/) belonged to another maintainer (`devtud`, Async Telegram Bot). `agent-toolbelt` was not visible on PyPI or TestPyPI. A 404 does not prove the name is free; the pending publisher is the confirmation. If PyPI rejects it, stop and agree another distribution name.
3. **GitHub environments are already in place.** `pypi` accepts tags `v*` and `testpypi` accepts branch `main`. Both require a review from `cmelgarejo`. Approve the deployment in Actions. Admins can bypass that review; use the approval instead.
4. **Release tags are protected.** Ruleset `Protect release tags` blocks deleting or moving `v*` tags, including for the repository admin. Creating a new `vX.Y.Z` tag is still allowed. A wrong tag has to be released by editing that ruleset; do not force-push it.
5. **Pending publishers are configured** on PyPI and TestPyPI. The names match this workflow:

   | Field | PyPI | TestPyPI |
   |---|---|---|
   | Project name | `agent-toolbelt` | `agent-toolbelt` |
   | Owner | `cmelgarejo` | `cmelgarejo` |
   | Repository | `agent-toolbelt` | `agent-toolbelt` |
   | Workflow | `publish.yml` | `publish.yml` |
   | Environment | `pypi` | `testpypi` |

   If the project does not exist yet, add a pending publisher. If it already exists and this account owns it, add a Trusted Publisher in the project settings. Do not create a Twine token for the normal path. Trusted Publishing uses OpenID Connect: [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers/).

## What the workflows do

`.github/workflows/package.yml` runs on pull requests and on `main`. It does not publish.

`.github/workflows/publish.yml` has two destinations:

- A tag push `vX.Y.Z` publishes to PyPI. The commit must already be in `main`, and the tag text after `v` must equal `project.version`. Prerelease tags fail.
- `workflow_dispatch` publishes to TestPyPI. The operator passes a full 40-character lowercase SHA and a version `X.Y.ZrcN` that is already in that commit. The SHA must be `main` or a descendant of `main`. Pull requests cannot publish.

The build job has no publish permission. The install matrix downloads its artifact. Only `publish-pypi` and `publish-testpypi` set `id-token: write`. Concurrency is per destination and version, and an upload already running is not cancelled.

A Git tag also starts [Standalone binaries](https://github.com/cmelgarejo/agent-toolbelt/actions/workflows/standalone.yml). That result is separate from the PyPI files.

## TestPyPI

After this pull request is merged:

1. Merge the packaging pull request. `main` stays at `0.1.0` for the first production release because that version has not been uploaded.
2. From that commit, push a branch whose only intended change is `version = "0.1.0rc1"` (use a new `rcN` if that candidate was already uploaded). Do not merge that bump back if `main` should remain `0.1.0`. Do not tag it.
3. Dispatch `Publish` from `main` with the branch commit SHA and version `0.1.0rc1`.
4. Wait until the install matrix and `publish-testpypi` are green. The last step compares the index digests with `packaging-evidence/SHA256SUMS`.
5. Download that exact wheel, without using TestPyPI to resolve dependencies, and install it with pipx:

   ```sh
   pip download --no-deps --index-url https://test.pypi.org/simple/ \
     --only-binary=:all: agent-toolbelt==0.1.0rc1
   PIPX_HOME=/tmp/atb-pipx PIPX_BIN_DIR=/tmp/atb-bin \
     pipx install --python "$(python3 -c 'import sys; print(sys.executable)')" ./agent_toolbelt-*.whl
   /tmp/atb-bin/atb --help
   ```

   Compare the downloaded file with the SHA-256 recorded in the workflow artifact before installing. Dependencies come from PyPI because the wheel is local.

## Production

Show the operator the commit and tag before pushing the tag. The commit must be the reviewed `main` commit, its `project.version` must be the release, and the package checks must be green. The project name must be under this account's control.

```sh
git checkout main
git pull
git rev-parse HEAD
python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
git tag v0.1.0
git push origin v0.1.0
```

Replace `0.1.0` with the version in that commit. Watch the `Publish` workflow until PyPI lists the wheel and sdist and their digests match the artifact. Then watch the standalone workflow for the same tag. A GitHub Release can link the PyPI project and these notes; it is optional and is not created by the publish workflow.

On a clean machine with pipx and Python 3.11 or newer:

```sh
pipx install agent-toolbelt
atb --help
atb doctor
pipx upgrade agent-toolbelt
```

On Windows, run `pipx ensurepath` and open a new terminal if `atb` is not on `PATH`.

Someone who installed from Git moves to the index with:

```sh
pipx install --force --index-url https://pypi.org/simple/ agent-toolbelt
```

`TOOLBELT_HOME` and each checkout's `atb.toml` stay where they are. The package matrix checks that path with a Git install, `pipx upgrade`, and then the wheel that is about to be published.

## If an upload is defective

Yank the release on PyPI when it should no longer be selected automatically, then publish a new version. PyPI will not replace a filename that was already uploaded. Do not move or reuse a tag that was pushed. Document the last usable version so it can be pinned:

```sh
pipx install 'agent-toolbelt==X.Y.Z'
```

If the publish action fails after any bytes may have reached the index, read the project JSON and the "Show the index if the upload result is ambiguous" log before running the job again. Do not delete the tag and push it again in order to retry the same filenames.

## One-command release (just)

Uploads still run in GitHub Actions with Trusted Publishing. From a checkout you only need **git**, **`gh` authenticated** (`gh auth login`), **Python 3.11+**, and **[just](https://github.com/casey/just)**. You do **not** need Twine or PyPI tokens on the machine; approve the `pypi` or `testpypi` environment in Actions when GitHub asks.

Prerequisites on the host:

```sh
gh auth status
python3 --version
just --version
```

Recipes:

| Command | Effect |
|---|---|
| `just preflight` | `test_release_check` + `verify_distributions` locally |
| `just testpypi 0.1.2rc1` | Branch `release/testpypi-…`, push, dispatch TestPyPI |
| `just testpypi 0.1.2rc1 -- --wait` | Same, then `gh run watch` |
| `just pypi 0.1.2` | Requires `## 0.1.2` in `CHANGELOG.md`, bumps `pyproject.toml`, push `main`, tag `v0.1.2` |
| `just pypi-tag 0.1.2` | Tag only when `main` already has `version = "0.1.2"` |
| `just dry-testpypi …` / `just dry-pypi …` | Print planned git/gh steps |
| `just watch-pypi-deploy` | Watch the latest `publish.yml` run (PyPI/TestPyPI); `just watch` is an alias |
| `just watch-package` | Watch `package.yml` smoke CI (no index upload) |

Script entry point: `python3 scripts/release_publish.py --help`.

### One-shot after a feature lands on `main`

When `main` is green and your working tree is clean:

```sh
just ship patch
# or: just ship minor | just ship 0.2.0
```

`just ship` (via `release_publish.py ship --wait`) will:

1. Compute the next version (`patch` / `minor` / `major`, or an explicit `X.Y.Z`).
2. Publish **`X.Y.Zrc1`** to TestPyPI from a throwaway branch (same as `just testpypi`).
3. Open a **release PR** that bumps `pyproject.toml` and prepends `CHANGELOG.md` with commits since the last `v*` tag.
4. **Auto-merge** the PR when checks pass (squash; requires auto-merge enabled on the repo).
5. Tag **`vX.Y.Z`** on updated `main` and trigger PyPI publish.
6. **Approve** `testpypi` / `pypi` environments through `gh` when your account is allowed to, then wait for both workflows to finish.

Flags:

| Flag | Effect |
|---|---|
| `just dry-ship patch` | Print the full sequence without changing git or GitHub |
| `just ship patch -- --skip-testpypi` | Skip the TestPyPI rc step |
| `just ship patch -- --no-auto-merge` | Open the PR only; you merge manually, then `just pypi-tag X.Y.Z` |
| `just ship patch -- --no-approve` | Do not approve environments; approve in the Actions UI and use `just watch-pypi-deploy` |

Requirements: `gh` must be logged in as someone who can merge to `main` and approve the `pypi` / `testpypi` environments. If `X.Y.Zrc1` was already uploaded, use a manual `just testpypi X.Y.Zrc2` before shipping or adjust the rc logic in a follow-up.

## Local checks

```sh
python3 -m pip install 'build>=1.2' 'twine>=6' pipx
python3 -m unittest test_release_check
python3 scripts/verify_distributions.py
PIPX_HOME=/tmp/atb-pipx PIPX_BIN_DIR=/tmp/atb-bin \
  python3 scripts/pipx_smoke.py dist/*.whl
```

The smoke test installs the current `main` branch from GitHub first, upgrades that install, then force-installs the wheel. It runs outside the checkout and refuses the default pipx home.

## Updating pinned actions

The workflows pin actions to commit SHAs, with the reviewed tag in a trailing comment. To move a pin:

1. Read the release tag, then resolve an annotated tag to its commit:

   ```sh
   gh api repos/OWNER/ACTION/git/ref/tags/TAG
   ```

   If `object.type` is `tag`, open `object.url` and use the inner `object.sha`. If it is `commit`, use `object.sha` directly.
2. Replace the SHA and the comment in both workflows when the action is used in both.
3. Review the release notes, then merge that change on its own. Do not switch the pin back to a floating tag such as `@v4`.

Pins used here, resolved on 7 December 2026:

| Action | Tag | Commit |
|---|---|---|
| `actions/checkout` | `v7.0.1` | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | `v5.6.0` | `a26af69be951a213d495a4c3e4e4022e16d87065` |
| `actions/upload-artifact` | `v4.6.2` | `ea165f8d65b6e75b540449e92b4886f43607fa02` |
| `actions/download-artifact` | `v4.3.0` | `d3f86a106a0bac45b974a628896c90dbdf5c8093` |
| `pypa/gh-action-pypi-publish` | `v1.14.3` | `7245906fb61fa33a13554f9d5fb856fe61758086` |
