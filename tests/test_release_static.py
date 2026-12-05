"""Static checks on what ha-deploy's release mode reads from this repo (no Alpine and no deployer needed).

deploy/app.toml is the manifest, deploy/build.sh builds one release, and deploy/matinee.initd is the init script.
The real adopt, deploy, and rollback run in deploy/rehearse.sh (the CI `release` job); these tests keep the three
files in step with the installer, which stays the way to install the app by hand.
"""
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = tomllib.loads((ROOT / "deploy" / "app.toml").read_text(encoding="utf-8"))
HEAD = (ROOT / "installer" / "setup-head.sh").read_text(encoding="utf-8")
BUILD = (ROOT / "installer" / "build.sh").read_text(encoding="utf-8")
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
# In the installer's payload but not needed to run the app: reading matter, and the test suite.
NOT_RUN_TIME = {"README.md", ".env.example", "tests"}


def _release(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, check=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HADEPLOY_OUT": str(out), "HADEPLOY_SHA": "0" * 40})
    return out


def test_manifest_names_the_matinee_service_only():
    assert MANIFEST["schema"] == 1
    assert MANIFEST["service_user"] == "matinee" and MANIFEST["services"] == ["matinee"]
    assert MANIFEST["init_scripts"] == {"matinee": "deploy/matinee.initd"}
    assert (ROOT / "deploy" / "matinee.initd").is_file()
    # matinee-mcp has its own user and venv and is not deployed with the app: the installer keeps it
    assert "matinee-mcp" not in (ROOT / "deploy" / "app.toml").read_text(encoding="utf-8").split("[init_scripts]")[1]
    # the backup, refresh, and restore-test jobs run as root, and a manifest job runs as the service user
    assert "cron" not in MANIFEST
    # the app migrates its own schema when it starts (init_db at import)
    assert "migrate" not in MANIFEST
    assert MANIFEST["data_dirs"] == ["/var/lib/matinee"]
    assert MANIFEST["snapshot_exclude"] == ["/var/lib/matinee/images"]
    assert MANIFEST["build"] == ["sh", "deploy/build.sh"] and (ROOT / "deploy" / "build.sh").is_file()


def test_manifest_packages_are_the_ones_the_installer_installs_for_the_app():
    apk = next(l for l in HEAD.splitlines() if l.startswith("apk add --no-cache python3"))
    installed = apk.split(">", 1)[0].split()[3:]
    assert MANIFEST["apk_packages"] == installed
    assert "py3-pip" not in installed          # only the matinee-mcp venv needs it, in a separate apk add


def test_manifest_ignores_only_paths_that_exist_and_that_no_release_ships(tmp_path):
    shipped = {p.name for p in _release(tmp_path).iterdir()}
    for path in MANIFEST["ignore_paths"]:
        assert (ROOT / path).exists(), path
        assert path.split("/")[0] not in shipped | {"deploy"}, path


def test_release_ships_what_the_installer_ships_to_run(tmp_path):
    # installer/build.sh lists the payload by name (tests/test_installer_static.py checks every module is on it);
    # deploy/build.sh globs the modules. Neither may ship less than the other, or a release would start without a
    # file that a plain install has.
    payload = set(re.search(r'^cp -r (.*) "\$STAGE/matinee/"$', BUILD, re.M).group(1).split())
    out = _release(tmp_path)
    assert {p.name for p in out.iterdir()} == payload - NOT_RUN_TIME
    # the three files the matinee-mcp service runs from the release, and the pins its venv is built from
    for name in ("mcp_http.py", "mcp_server.py", "mcp_remote.py", "requirements-mcp.txt"):
        assert (out / name).is_file(), name
    for name in ("matinee-refresh", "refresh_ratings.py", "refresh_titles.py", "check_prices.py"):
        assert (out / "ops" / name).is_file(), name
    assert (out / "static" / "js" / "main.js").is_file() and (out / "static" / "sw.js").is_file()


def test_release_build_leaves_the_commit_file_to_the_deployer(tmp_path):
    out = _release(tmp_path)
    assert not (out / "COMMIT").exists() and not (out / ".ha-deploy").exists()
    assert not (out / "venv").exists()          # Alpine's own gunicorn and py3-* packages run it
    assert not [p for p in out.rglob("*") if p.is_symlink()]


def test_release_build_refuses_to_run_without_an_output_directory(tmp_path):
    r = subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode != 0 and "HADEPLOY_OUT" in r.stderr


def _refresh(tmp_path, app_dir):
    """Run ops/matinee-refresh with its three fixed paths moved under tmp_path and a python3 that only reports."""
    text = (ROOT / "ops" / "matinee-refresh").read_text(encoding="utf-8")
    for fixed in ("/etc/conf.d/matinee", "/var/log/ops.log", "/opt/matinee"):
        assert fixed in text, fixed
    conf, log, stub = tmp_path / "conf", tmp_path / "ops.log", tmp_path / "bin"
    conf.write_text("OMDB_API_KEY=k\nTMDB_READ_TOKEN=t\nEBAY_CLIENT_ID=e\n")
    log.write_text("")
    stub.mkdir(exist_ok=True)
    (stub / "python3").write_text('#!/bin/sh\n[ -f "$1" ] || { echo "missing $1"; exit 2; }\necho "ran $1"\n')
    (stub / "python3").chmod(0o755)
    text = text.replace("/etc/conf.d/matinee", str(conf)).replace("/var/log/ops.log", str(log))
    text = text.replace("/opt/matinee", str(app_dir))
    subprocess.run(["sh", "-c", text], check=True, env={"PATH": f"{stub}:/usr/bin:/bin"})
    return log.read_text().splitlines()


def test_refresh_job_runs_the_scripts_of_the_current_release_when_there_is_one(tmp_path):
    # The cron copy in /etc/periodic/daily outlives the files a plain install left in /opt/matinee: once ha-deploy
    # has adopted the app the code is in the release that current points at.
    app = tmp_path / "matinee"
    names = ("refresh_ratings.py", "refresh_titles.py", "check_prices.py")
    (app / "ops").mkdir(parents=True)
    for n in names:
        (app / "ops" / n).write_text("")
    assert _refresh(tmp_path, app) == [f"ran {app}/ops/{n}" for n in names]
    rel = app / "releases" / ("a" * 40) / "ops"
    rel.mkdir(parents=True)
    for n in names:
        (rel / n).write_text("")
        (app / "ops" / n).unlink()      # the leftovers of the plain install are removed after adoption
    (app / "current").symlink_to("releases/" + "a" * 40)
    assert _refresh(tmp_path, app) == [f"ran {app}/current/ops/{n}" for n in names]


def test_backup_and_restore_test_jobs_do_not_depend_on_the_app_directory():
    # They are copied into /etc/periodic and read only the data, the config, and the backups.
    for job in ("matinee-backup", "matinee-restore-test"):
        assert "/opt/matinee" not in (ROOT / "ops" / job).read_text(encoding="utf-8"), job


def test_ci_has_the_release_job():
    job = CI.split("\n  release:\n", 1)[1]
    assert "timeout-minutes: 15" in job
    assert 'docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh' in job
    rehearse = (ROOT / "deploy" / "rehearse.sh").read_text(encoding="utf-8")
    assert "HA_DEPLOY_SHA=97eff1b2e54ae70849af477508f13718a7f8090d" in rehearse
    assert rehearse.rstrip().endswith("printf '\\nALL OK\\n'")
