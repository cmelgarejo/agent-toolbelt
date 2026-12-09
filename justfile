# Release and packaging helpers. Uploads run in GitHub Actions (OIDC), not with local Twine.

set shell := ["bash", "-eu", "-o", "pipefail", "-c"]

default:
    @just --list

# Local gates: test_release_check + verify_distributions (needs build + twine installed).
preflight:
    python3 scripts/release_publish.py preflight

# Push release/testpypi-VERSION and dispatch TestPyPI (VERSION must be X.Y.ZrcN).
testpypi version *FLAGS:
    python3 scripts/release_publish.py testpypi {{version}} {{FLAGS}}

# Update main to VERSION, require CHANGELOG ## VERSION, push, and tag vVERSION for PyPI.
pypi version *FLAGS:
    python3 scripts/release_publish.py pypi {{version}} {{FLAGS}}

# Only create and push vVERSION when main already records VERSION in pyproject.toml.
pypi-tag version *FLAGS:
    python3 scripts/release_publish.py pypi-tag {{version}} {{FLAGS}}

# Show what git/gh would do without changing the repo.
dry-testpypi version:
    python3 scripts/release_publish.py --dry-run testpypi {{version}}

dry-pypi version:
    python3 scripts/release_publish.py --dry-run pypi {{version}}

# Watch the most recent Publish workflow (PyPI or TestPyPI upload in Actions).
watch-pypi-deploy:
    python3 scripts/release_publish.py watch

# Alias for watch-pypi-deploy.
watch: watch-pypi-deploy

# Watch Package smoke (build + pipx matrix on main/PR; does not upload to PyPI).
watch-package:
    python3 scripts/release_publish.py watch --workflow package.yml

# End-to-end: TestPyPI rc1, auto changelog PR, merge, tag, PyPI (requires clean main).
ship spec *FLAGS:
    python3 scripts/release_publish.py --wait ship {{spec}} {{FLAGS}}

dry-ship spec:
    python3 scripts/release_publish.py --dry-run --wait ship {{spec}}