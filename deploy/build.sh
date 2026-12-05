#!/bin/sh
# Build one release for ha-deploy's release mode (deploy/app.toml names this as `build`).
#
# ha-deploy runs it as the unprivileged deploy-build user, in a read-only export of the commit,
# with only PATH, HOME, HADEPLOY_OUT, and HADEPLOY_SHA set. Everything the app needs to run goes
# into $HADEPLOY_OUT, which ha-deploy then installs as /opt/matinee/releases/<sha> and stamps
# with COMMIT (what /healthz reports). This script must not write COMMIT itself.
#
# There is no venv: the service runs Alpine's gunicorn and py3-* packages (apk_packages in
# deploy/app.toml), so a release is the app's own files and nothing else.
#
# What it ships is what installer/build.sh puts in its payload to run: every top-level Python
# module (the Flask app and its sibling modules, and the three mcp_*.py files the matinee-mcp
# service runs from the release), static/, ops/ (the nightly matinee-refresh job runs its Python
# scripts from the release), and requirements-mcp.txt (the pins the installer builds the
# matinee-mcp venv from). The modules are a glob, not a third list to keep in step:
# tests/test_release_static.py compares this output with the installer's payload.
set -eu
: "${HADEPLOY_OUT:?run by ha-deploy, or set HADEPLOY_OUT to an empty directory}"
cp -R ./*.py requirements-mcp.txt static ops "$HADEPLOY_OUT/"
