# Deploy through ha-deploy's release mode: design

**Date:** 2026-12-05
**Repo:** `SDNick484/matinee`, `main` @ `16f34dc`
**Size:** one PR
**Status:** Implemented in the PR that adds this file

## 1. Intent

Every green merge to `main` reaches the host without a hand-run installer. The deployer is
[ha-deploy](https://github.com/SDNick484/ha-deploy) in release mode; its `docs/contract.md` is the format and is not
repeated here. The same change was made first in two sibling apps. This file records what is particular to Matinee.

## 2. Decisions

1. **The manifest covers the Flask app only.** `services = ["matinee"]`. `matinee-mcp` has its own user and a pip
   venv, and will be registered with the deployer as a project of its own later. Until then the installer keeps
   installing it.
2. **`matinee-mcp` must keep working after adoption.** Its init script (still written by the installer) runs
   `mcp_http.py` from `/opt/matinee/current` when that exists, and a release ships the three `mcp_*.py` files and
   `requirements-mcp.txt`. It `need`s `matinee`, so OpenRC restarts it whenever the deployer restarts the app; no
   deploy refreshes its venv. Its `/healthz` reads `/opt/matinee-mcp/COMMIT`, which the init script copies from
   the release at each start. Known gap: after a rolled-back deploy it is left stopped or on the failed release.
3. **`/healthz` reports the full SHA, read per request.** Before, it was a short hash read once at import. The
   installer's `COMMIT` keeps its four lines (commit, `owner/name`, date, `dirty`); line 1 becomes the full SHA,
   so lines 1 and 2 are what the deployer writes. The About page and the installer's upgrade line show seven
   characters. `mcp_remote.py` (a verbatim shared copy) already accepts 7 to 40 characters and is unchanged.
4. **The three cron jobs stay root-run and installer-installed.** A manifest job runs as the service user, and
   the backup must read a root-only config. `matinee-backup` and `matinee-restore-test` never name the app
   directory. `matinee-refresh` runs three Python scripts from it, so it picks `current` when it exists.
5. **`images/` is left out of the deploy snapshots.** It is most of `/var/lib/matinee`, it only grows, TMDB
   serves the art again, and uploaded covers are in the nightly backup. The deployer keeps five snapshots, each
   a full copy. A rollback therefore restores the database and leaves `images/` as it is.
6. **No venv in a release.** The app runs on Alpine's `py3-*` packages (rule 1), so `apk_packages` is the
   installer's first `apk add` list, and `deploy/build.sh` only copies files. It globs the top-level `*.py`, and a
   test compares its output with the installer's payload, so there is no third list of modules.
7. **The installer steps aside on an adopted host.** With `/opt/matinee/current` present it takes no pre-upgrade
   backup, does not stop, swap, or start `matinee`, and does not replace `/etc/init.d/matinee`. It still adds
   settings, cron jobs, log rotation, health checks, and `matinee-mcp` (venv pins from the current release).

## 3. Verification

`deploy/rehearse.sh`, the CI `release` job: the real deployer in `alpine:3.24`. Plain install, adopt over it, the
installer once more and a `matinee-mcp` restart (the host's steps), a good deploy, a deploy that cannot start and
is rolled back, the plain install's files removed, each cron job run, and the installer again. `matinee-mcp` is
started by OpenRC from the real init script with a stand-in for its venv's python, because building the venv
needs a package index. Static checks are in `tests/test_release_static.py` and `tests/test_installer_static.py`.

## 4. Not in this change

Registering `matinee-mcp` as its own project; changing the host's registry (the owner's steps are in the PR).
