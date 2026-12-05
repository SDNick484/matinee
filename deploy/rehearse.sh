#!/bin/sh
# CI: rehearse ha-deploy's release mode against this repo, with the real deployer, in a
# throwaway Alpine container of the deploy host's release.
#
#   docker run --rm -v "$PWD":/src:ro alpine:3.24 sh /src/deploy/rehearse.sh
#
# It installs ha-deploy (pinned below), then:
#   0. builds the one-file installer and runs it (the plain install), and puts a marker in the
#      settings and in the data; /healthz reports the commit under test (A); the three root
#      cron jobs run, and matinee-mcp starts from /opt/matinee
#   1. adopts the running install into release mode at A: the build runs unprivileged, the
#      service restarts from /opt/matinee/current, and the markers survive; then, as on the
#      host, runs the installer once and restarts matinee-mcp, which moves to current
#   2. deploys a second commit (B) and sees /healthz report B, and matinee-mcp restarted
#      with the app onto B
#   3. deploys a commit that cannot start (C) and sees the deployer put B back by itself
#   4. removes what the plain install left in /opt/matinee and checks that a restart still
#      serves B, that matinee-mcp starts from /opt/matinee/current, and that each cron job
#      still runs; then runs the installer again and checks it left the releases and the
#      service alone
# After every step the three cron jobs must be the installer's copies, unchanged.
# Prints "ALL OK" last. It tests the commit that is checked out (HEAD), not uncommitted changes.
# What it cannot show: OpenRC as PID 1, the real network, and the real settings and data.
#
# matinee-mcp is not in the manifest: the installer installs it, with a pip venv this rehearsal
# does not build (no package index but Alpine's is needed here). A stand-in for the venv's
# python records how OpenRC starts the service, which is what the init script decides: the file
# it runs and the directory it runs in. That mcp_http.py itself works is the test suite's job.
set -eu

# The ha-deploy commit this was written against (0.7.2: the first that leaves a hand-installed
# `<id>-*` cron job, such as this app's nightly backup, alone). Bump it with the contract.
HA_DEPLOY_REPO=https://github.com/SDNick484/ha-deploy
HA_DEPLOY_SHA=97eff1b2e54ae70849af477508f13718a7f8090d

ID=matinee
SERVICE=matinee
SVC_USER=matinee
DEST=/opt/matinee
CONF=/etc/conf.d/matinee
DATA=/var/lib/matinee
HEALTH=http://127.0.0.1:8771/healthz
CHECKOUT=/srv/apps/matinee
ORIGIN=/srv/origin/matinee.git
WORK=/srv/origin/work
STATE=/var/lib/ha-deploy-status/$ID.json
OPS_LOG=/var/log/ops.log
MCP_LOG=/var/log/matinee-mcp.log
MCP_PYTHON=/opt/matinee-mcp/venv/bin/python
# The root cron jobs the installer installs, as "<period>/<name>"; each is a copy of ops/<name>.
CRON_JOBS="daily/matinee-backup daily/matinee-refresh weekly/matinee-restore-test"

step() { printf '\n==== %s\n' "$*"; }
dump() {
	# shellcheck disable=SC2012  # newest two by mtime; the deployer names these logs
	for f in $(ls -t /var/log/ha-deploy/$ID/*.log 2>/dev/null | head -n 2); do
		printf '\n---- %s\n' "$f"; tail -n 60 "$f"
	done
	for f in /var/log/matinee.log $MCP_LOG $OPS_LOG; do
		[ -f "$f" ] && { printf '\n---- %s\n' "$f"; tail -n 30 "$f"; }
	done
	[ -f "$STATE" ] && { printf '\n---- %s\n' "$STATE"; cat "$STATE"; }
	return 0
}
fail() {
	printf '\nFAIL: %s\n' "$*" >&2
	echo "::error title=Release rehearsal failed::$*"
	dump
	exit 1
}
ok() { printf 'ok: %s\n' "$*"; }
as_deploy() { su -s /bin/sh deploy -c "cd / && $*"; }
git_deploy() { as_deploy "git -c user.name=Rehearsal -c user.email=rehearsal@example.com $*"; }
health_commit() {
	curl -s -m 5 "$HEALTH" 2>/dev/null |
		python3 -c 'import json, sys; print(json.load(sys.stdin).get("commit") or "")' 2>/dev/null || true
}
wait_commit() {
	for _ in $(seq 100); do [ "$(health_commit)" = "$1" ] && return 0; sleep 0.2; done
	return 1
}
state() { python3 -c 'import json, sys; print(eval(sys.argv[2], {"s": json.load(open(sys.argv[1]))}))' "$STATE" "$1"; }
# The app runs on the system gunicorn and Python, with no venv, so the interpreter path is the
# same for the plain install and for every release. What tells them apart is where gunicorn
# runs: its --chdir argument, and the directory that resolved to when it started.
# The pid of gunicorn's master, from /proc: busybox ps cuts long command lines short. The
# supervisor's own command line also holds gunicorn's arguments, so match the interpreter.
server_pid() {
	for d in /proc/[0-9]*; do
		if tr '\0' ' ' <"$d/cmdline" 2>/dev/null | grep -q '^[^ ]*python[^ ]* .*gunicorn.* app:app'; then
			echo "${d#/proc/}"
			return 0
		fi
	done
	return 0
}
# The value of gunicorn's --chdir argument.
server_chdir() {
	pid=$(server_pid)
	[ -n "$pid" ] || return 0
	tr '\0' '\n' <"/proc/$pid/cmdline" | sed -n '/^--chdir$/{n;p;q;}'
}
# The directory gunicorn really runs in (current resolved to a release when it started). Read
# as the service user: without CAP_SYS_PTRACE, root may not read another user's /proc/<pid>/cwd.
server_cwd() {
	pid=$(server_pid)
	[ -n "$pid" ] || return 0
	su-exec $SVC_USER readlink "/proc/$pid/cwd" 2>/dev/null || true
}
runs_from() {   # runs_from CHDIR CWD
	[ "$(server_chdir)" = "$1" ] && [ "$(server_cwd)" = "$2" ]
}
where() { echo "--chdir '$(server_chdir)' in '$(server_cwd)'"; }
markers() {
	grep -q '^# rehearsal marker$' $CONF || fail "$1 lost the marker in $CONF"
	[ "$(cat $DATA/marker)" = marker ] || fail "$1 lost the marker in $DATA"
	[ "$(cat $DATA/images/marker)" = marker ] || fail "$1 lost the marker in $DATA/images"
}
# The backup, refresh, and restore-test jobs run as root, so they are not in the manifest: they
# are the installer's copies, and nothing the deployer does may remove or change them.
cron_jobs() {
	for j in $CRON_JOBS; do
		cmp -s "/etc/periodic/$j" "/src/ops/${j#*/}" || fail "$1 removed or changed /etc/periodic/$j"
		[ -x "/etc/periodic/$j" ] || fail "$1 left /etc/periodic/$j not executable"
	done
}
# Run each cron job once, as cron would, and check what it did. matinee-refresh runs three
# Python scripts from the installed app, so it is the one that has to find the code:
# run_jobs WHAT CODE_DIR, where CODE_DIR is where the scripts must have run from.
run_jobs() {
	: >$OPS_LOG
	rm -rf /var/backups/matinee
	/etc/periodic/daily/matinee-backup || fail "matinee-backup failed $1"
	ls /var/backups/matinee/*/matinee-matinee.db.gz >/dev/null 2>&1 || fail "matinee-backup wrote no copy $1"
	/etc/periodic/weekly/matinee-restore-test || fail "matinee-restore-test failed $1"
	grep -q 'matinee-restore-test: ok ' $OPS_LOG || fail "matinee-restore-test did not log ok $1"
	/etc/periodic/daily/matinee-refresh || fail "matinee-refresh failed $1"
	for line in 'No titles require ratings refresh' 'No titles need a TMDB refresh' 'No wanted movie has a target price'; do
		grep -q "$line" $OPS_LOG || fail "matinee-refresh $1 did not log '$line'"
	done
	if grep -Eq "can't open file|Traceback|No such file" $OPS_LOG; then fail "matinee-refresh $1 could not run a script"; fi
	# the scripts it ran are the ones in the code that is installed now
	for s in refresh_ratings refresh_titles check_prices; do
		[ -f "$2/ops/$s.py" ] || fail "$2/ops/$s.py is missing $1"
	done
	[ "$(health_commit)" != "" ] || fail "the app stopped answering after the cron jobs ran $1"
}
# matinee-mcp, started by OpenRC from the installer's init script, with the stand-in python.
# Its last "stand-in" line says what was run and where: mcp_runs FILE DIRECTORY
mcp_line() { grep '^stand-in: ' $MCP_LOG 2>/dev/null | tail -n 1; }
mcp_runs() {
	for _ in $(seq 50); do
		[ "$(mcp_line)" = "stand-in: $1 in $2" ] && rc-service matinee-mcp status >/dev/null 2>&1 && return 0
		sleep 0.2
	done
	return 1
}
mcp_up() { rc-service matinee-mcp status >/dev/null 2>&1; }
# What is in /opt/matinee, as one line: "current releases " once the plain install's files are gone.
dest_holds() { find $DEST -mindepth 1 -maxdepth 1 | sed "s#^$DEST/##" | sort | tr '\n' ' '; }
# Everything about the releases that the installer must not change.
releases_print() {
	readlink $DEST/current
	find $DEST/releases -exec stat -c '%n %F %s %Y %a %U:%G' {} + | sort
}

step "What the host already has: OpenRC, git, curl"
apk add --no-cache openrc git curl su-exec python3 >/dev/null
# OpenRC in a container: it needs to believe it has booted, and that the network (which the
# service `need`s) is provided by the host
printf 'rc_sys="docker"\nrc_provide="loopback net"\n' >>/etc/rc.conf
mkdir -p /run/openrc /etc/logrotate.d && touch /run/openrc/softlevel

step "ha-deploy at ${HA_DEPLOY_SHA%"${HA_DEPLOY_SHA#???????}"}"
git clone -q "$HA_DEPLOY_REPO" /tmp/ha-deploy
git -C /tmp/ha-deploy -c advice.detachedHead=false checkout -q "$HA_DEPLOY_SHA"
sh /tmp/ha-deploy/install.sh >/tmp/ha-deploy-install.log 2>&1 || { cat /tmp/ha-deploy-install.log; fail "ha-deploy's install.sh failed"; }

step "The repo: A is the commit under test, B is a good change, C cannot start"
A=$(git -c safe.directory=/src -C /src rev-parse HEAD)
install -d -o deploy -g deploy /srv/origin /srv/apps
git -c safe.directory='*' clone -q --bare file:///src "$ORIGIN"
chown -R deploy:deploy "$ORIGIN"
git_deploy "clone -q $ORIGIN $WORK"
git_deploy "-C $WORK checkout -q -B main $A"
as_deploy "echo '# rehearsal: release B' >>$WORK/app.py"
git_deploy "-C $WORK commit -q -am B"
B=$(as_deploy "git -C $WORK rev-parse HEAD")
as_deploy "echo 'raise SystemExit(\"rehearsal: release C cannot start\")' >$WORK/app.py"
git_deploy "-C $WORK commit -q -am C"
C=$(as_deploy "git -C $WORK rev-parse HEAD")
git_deploy "-C $WORK push -q -f $ORIGIN $A:refs/heads/main"
git_deploy "clone -q -b main $ORIGIN $CHECKOUT"
echo "A=$A B=$B C=$C"

step "0. the plain install (dist/setup-matinee.sh), running, with a marker in the settings and in the data"
# The stand-in for matinee-mcp's venv python. With no pip beside it the installer cannot build
# the venv, says so, and does not start matinee-mcp: the rehearsal starts it instead.
mkdir -p "${MCP_PYTHON%/*}"
cat >$MCP_PYTHON <<'EOF'
#!/bin/sh
# deploy/rehearse.sh: stands in for the matinee-mcp venv's python. Says what OpenRC ran and
# where, refuses a script that is not there, then stays up like the real service.
[ -f "$1" ] || { echo "stand-in: $1 is missing"; exit 1; }
echo "stand-in: $1 in $(pwd -P)"
exec sleep 86400
EOF
chmod 755 $MCP_PYTHON
cp -R /src /tmp/app   # the installer is built into dist/, and /src is read-only
sh /tmp/app/installer/build.sh >/dev/null
sed -n '/^__PAYLOAD_BELOW__$/q;p' /tmp/app/dist/setup-matinee.sh | grep -q 'deploy/matinee.initd' ||
	fail "the installer does not install the tracked init script"
sh /tmp/app/dist/setup-matinee.sh >/tmp/setup-0.log 2>&1 || { cat /tmp/setup-0.log; fail "the installer failed"; }
[ -x $MCP_PYTHON ] && [ ! -e "${MCP_PYTHON%/*}/pip" ] || fail "the installer replaced the stand-in for matinee-mcp's python"
echo '# rehearsal marker' >>$CONF
# matinee-refresh runs a script only when its key is set: three keys nothing will be asked with
# (the collection is empty, so no script has anything to look up)
for k in OMDB_API_KEY TMDB_READ_TOKEN EBAY_CLIENT_ID EBAY_CLIENT_SECRET; do
	grep -q "^$k=\$" $CONF || fail "$CONF has no empty $k"
	sed -i "s/^$k=\$/$k=rehearsal/" $CONF
done
su-exec $SVC_USER sh -c "echo marker >$DATA/marker && echo marker >$DATA/images/marker"
wait_commit "$A" || fail "the plain install does not report A on $HEALTH ('$(health_commit)')"
runs_from $DEST $DEST || fail "the plain install runs gunicorn with $(where)"
[ "$(stat -c '%U:%G %a' $DEST)" = "root:root 755" ] || fail "$DEST is $(stat -c '%U:%G %a' $DEST), expected root:root 755"
cmp -s /etc/init.d/$SERVICE /src/deploy/matinee.initd || fail "/etc/init.d/$SERVICE is not deploy/matinee.initd"
# A host that was installed before this change has the installer's older init script, which
# differs from the tracked one: adoption has to replace it.
echo '# rehearsal: an older init script' >>/etc/init.d/$SERVICE
cron_jobs "the installer"
run_jobs "after the plain install" $DEST
rc-service matinee-mcp start >/dev/null 2>&1 || fail "matinee-mcp did not start after the plain install"
mcp_runs $DEST/mcp_http.py $DEST || fail "after the plain install matinee-mcp ran '$(mcp_line)'"
# The same for matinee-mcp: the init script an older installer wrote names /opt/matinee itself.
cp /etc/init.d/matinee-mcp /tmp/matinee-mcp.initd
# shellcheck disable=SC2016  # the init script's own variable, not this shell's
sed -i 's#${matinee_dir}#/opt/matinee#g' /etc/init.d/matinee-mcp
grep -q '^command_args="/opt/matinee/mcp_http.py"$' /etc/init.d/matinee-mcp || fail "could not write the older matinee-mcp init script"
ok "the installer's service runs from $DEST and reports A; the cron jobs run; matinee-mcp runs $DEST/mcp_http.py"

step "1. adopt at A, over the running plain install"
cat >/etc/ha-deploy/projects.conf <<REG
$ID name="Matinee" mode=release repo=SDNick484/matinee src=$CHECKOUT dest=$DEST service=$SERVICE user=$SVC_USER health=$HEALTH
REG
/opt/ha-deploy/bin/ha-deploy-root sync-doas
as_deploy "ha-deploy manifest-check $CHECKOUT/deploy/app.toml --project $ID" || fail "deploy/app.toml is outside the registry pins"
as_deploy "ha-deploy adopt $ID --sha $A" || fail "adopt failed"
wait_commit "$A" || fail "health reports '$(health_commit)' after adopt, expected A"
[ "$(readlink -f $DEST/current)" = "$DEST/releases/$A" ] || fail "current points at $(readlink -f $DEST/current)"
runs_from $DEST/current "$DEST/releases/$A" || fail "after adopt gunicorn runs with $(where)"
[ "$(state 's["result"]')" = adopted ] || fail "state file result is $(state 's["result"]')"
markers adopt
cron_jobs adopt
[ "$(sed -n 1p $DEST/current/COMMIT)" = "$A" ] || fail "COMMIT in the release is not A"
[ ! -e $DEST/current/venv ] || fail "the release has a venv"
for f in app.py mcp_http.py mcp_server.py mcp_remote.py requirements-mcp.txt ops/matinee-refresh static/js/main.js; do
	[ -f "$DEST/current/$f" ] || fail "the release has no $f"
done
cmp -s /etc/init.d/$SERVICE $DEST/current/deploy/matinee.initd || fail "adopt did not install the release's init script"
ok "adopted: the service runs releases/A, health reports A, and the markers survive"

# OpenRC restarted matinee-mcp with the app (it needs matinee), still from the files the plain
# install left: its older init script does not know current. The host step after adoption is
# to run the new installer once. It restarts matinee-mcp when it could build the venv and the
# service is configured; here it could not (the stand-in), so the rehearsal restarts it.
mcp_runs $DEST/mcp_http.py $DEST || fail "after adopt, with its older init script, matinee-mcp ran '$(mcp_line)'"
before=$(releases_print)
pid=$(server_pid)
sh /tmp/app/dist/setup-matinee.sh >/tmp/setup-1.log 2>&1 || { cat /tmp/setup-1.log; fail "the installer failed right after adoption"; }
[ "$(releases_print)" = "$before" ] && [ "$(server_pid)" = "$pid" ] || fail "the installer, right after adoption, changed the releases or restarted the service"
cmp -s /etc/init.d/matinee-mcp /tmp/matinee-mcp.initd || fail "the installer did not write matinee-mcp's init script"
rc-service matinee-mcp restart >/dev/null 2>&1 || fail "matinee-mcp did not restart"
mcp_runs $DEST/current/mcp_http.py "$DEST/releases/$A" || fail "after the installer and a restart matinee-mcp ran '$(mcp_line)'"
cmp -s /opt/matinee-mcp/COMMIT "$DEST/releases/$A/COMMIT" || fail "matinee-mcp's COMMIT is not the release it started from"
cron_jobs "the installer, right after adoption,"
markers "the installer, right after adoption,"
ok "after the installer and a restart, matinee-mcp runs $DEST/current/mcp_http.py in releases/A"

step "2. deploy B"
git_deploy "-C $WORK push -q $ORIGIN $B:refs/heads/main"
as_deploy "ha-deploy run $ID deploy" >/dev/null || fail "deploy of B failed"
wait_commit "$B" || fail "health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after B gunicorn runs with $(where)"
[ "$(state '(s["result"], s["running"], s["previous"])')" = "('deployed', '$B', '$A')" ] || fail "state file after B: $(state 's')"
loose=$(find $DEST/releases $DEST/current ! -type l \( ! -user root -o -perm -0020 -o -perm -0002 \) | head -n 5)
[ -z "$loose" ] || fail "not root-owned, or writable by others, in a release: $loose"
markers "the deploy of B"
cron_jobs "the deploy of B"
# matinee-mcp is not in the manifest, but it needs matinee, so OpenRC restarted it with the app
mcp_runs $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "after the deploy of B matinee-mcp ran '$(mcp_line)'"
cmp -s /opt/matinee-mcp/COMMIT "$DEST/releases/$B/COMMIT" || fail "matinee-mcp's COMMIT is not B's"
ok "deployed B: health reports B from releases/B, and matinee-mcp restarted onto B"

step "3. deploy C, which cannot start: the deployer must put B back"
git_deploy "-C $WORK push -q $ORIGIN $C:refs/heads/main"
if as_deploy "ha-deploy run $ID deploy" >/dev/null; then fail "deploy of C reported success"; fi
wait_commit "$B" || fail "health reports '$(health_commit)' after the rollback, expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after the rollback gunicorn runs with $(where)"
[ "$(state 's["result"]')" = rolled_back ] || fail "state file result is $(state 's["result"]')"
[ "$(state '"'"$C"'" in s["bad"]')" = True ] || fail "C is not on the state file's bad list"
markers "the rollback"
cron_jobs "the rollback"
# Not checked, only shown: the deployer restarts the services in the manifest, and matinee-mcp
# is not one. After a rollback it is stopped, or still running the release that failed, until
# someone restarts it (step 4 does).
echo "note: after the rollback matinee-mcp is $(mcp_up && echo up || echo down); its last start was '$(mcp_line)'"
ok "C was rolled back: health reports B, C is marked bad, and the markers survive"

step "4. without what the plain install left in $DEST: a restart, matinee-mcp, the cron jobs, and then the installer again"
find $DEST -mindepth 1 -maxdepth 1 ! -name releases ! -name current -exec rm -rf {} +
[ "$(dest_holds)" = "current releases " ] || fail "$DEST holds: $(dest_holds)"
rc-service $SERVICE restart >/dev/null
wait_commit "$B" || fail "after a restart health reports '$(health_commit)', expected B"
runs_from $DEST/current "$DEST/releases/$B" || fail "after a restart gunicorn runs with $(where)"
ok "the service needs only $DEST/current"
rc-service matinee-mcp restart >/dev/null 2>&1 || fail "matinee-mcp did not restart"
mcp_runs $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "matinee-mcp ran '$(mcp_line)', expected $DEST/current/mcp_http.py in releases/B"
cmp -s /opt/matinee-mcp/COMMIT "$DEST/releases/$B/COMMIT" || fail "matinee-mcp's COMMIT is not the release it started from"
ok "matinee-mcp runs $DEST/current/mcp_http.py in releases/B"
cron_jobs "removing the leftovers"
run_jobs "without the leftovers" $DEST/current
ok "the backup, refresh, and restore-test jobs run without the leftovers"

before=$(releases_print)
pid=$(server_pid)
sh /tmp/app/dist/setup-matinee.sh >/tmp/setup-4.log 2>&1 || { cat /tmp/setup-4.log; fail "the installer failed on an adopted host"; }
grep -q 'deployed by ha-deploy' /tmp/setup-4.log || { cat /tmp/setup-4.log; fail "the installer did not say the app is deployed by ha-deploy"; }
[ "$(releases_print)" = "$before" ] || fail "the installer changed $DEST/releases or $DEST/current"
[ "$(dest_holds)" = "current releases " ] || fail "the installer unpacked into $DEST: $(dest_holds)"
[ ! -e $DEST.new ] && [ ! -e $DEST.old ] || fail "the installer left $DEST.new or $DEST.old"
cmp -s /etc/init.d/$SERVICE $DEST/current/deploy/matinee.initd || fail "the installer replaced the init script"
[ "$(server_pid)" = "$pid" ] || fail "the installer restarted the service"
mcp_runs $DEST/current/mcp_http.py "$DEST/releases/$B" || fail "after the installer matinee-mcp is down, or ran '$(mcp_line)'"
cron_jobs "the installer, on an adopted host,"
wait_commit "$B" || fail "after the installer health reports '$(health_commit)', expected B"
markers "the installer"
run_jobs "after the installer ran on the adopted host" $DEST/current
ok "the installer left the releases, the init script, and the running services alone"

rc-service matinee-mcp stop >/dev/null 2>&1 || true
rc-service $SERVICE stop >/dev/null
printf '\nALL OK\n'
