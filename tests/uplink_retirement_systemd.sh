#!/usr/bin/env bash
# Full appliance installer and actual systemd on a disposable hosted VM only.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted && $(id -u) == 0 ]]
[[ $(ps -p 1 -o comm=) == systemd ]]
cd "$(dirname "$0")/.."
timer=gway-uplink-recovery.timer
service=gway-uplink-recovery.service
journal=/var/lib/gway-ap-kiosk/uplink-recovery-retired.json
restore_journal=/var/lib/gway-ap-kiosk/uplink-recovery-restore.json
dropin=/etc/systemd/system/$service.d/99-ci-isolation.conf
# Refuse a pre-existing installation or a route that belongs to another owner.
[[ ! -e "$journal" && ! -e "$restore_journal" ]]
[[ ! -e /etc/systemd/system/$timer && ! -e /etc/systemd/system/$service ]]
[[ -z $(ip -4 route show default proto 242) ]]
[[ ! -e "$dropin" ]]
mkdir -p "$(dirname "$dropin")"
# The actual recovery executable still runs, but cannot probe or mutate the
# hosted runner's network. The slow pre-start makes draining observable.
printf '%s\n' '[Service]' 'PrivateNetwork=yes' 'ExecStartPre=/bin/sleep 5' > "$dropin"
cleanup() {
    systemctl stop "$timer" "$service" || :
    rm -f "$dropin"
    systemctl daemon-reload || :
}
trap cleanup EXIT
assert_retired() {
    [[ $(systemctl is-enabled "$timer" || :) == disabled ]]
    [[ $(systemctl is-active "$timer" || :) == inactive ]]
    [[ $(systemctl is-active "$service" || :) == inactive ]]
    python3 - "$journal" <<'PY'
import json, os, stat, sys
p = sys.argv[1]
s = os.stat(p)
assert s.st_uid == 0 and stat.S_IMODE(s.st_mode) == 0o600
assert json.load(open(p))["phase"] == "retired"
PY
    [[ ! -e "$restore_journal" ]]
    [[ -z $(ip -4 route show default proto 242) ]]
}
assert_restored() {
    [[ ! -e "$journal" && ! -e "$restore_journal" ]]
    [[ -z $(ip -4 route show default proto 242) ]]
}
# First install opts out without ever enabling the timer.
bash ./deploy.sh -e kiosk_uplink_recovery_policy=retire
assert_retired
echo "PASS: fresh install explicitly retired real systemd timer"
bash ./deploy.sh
assert_retired
# Conditions guard manual starts, not only installer-driven starts.
systemctl start "$timer"
systemctl start "$service"
[[ $(systemctl show "$timer" -p ConditionResult --value) == no ]]
[[ $(systemctl show "$service" -p ConditionResult --value) == no ]]
assert_retired
echo "PASS: default reinstall and manual starts preserve opt-out"
bash ./deploy.sh -e kiosk_uplink_recovery_policy=restore
assert_restored
[[ $(systemctl is-enabled "$timer" || :) == disabled ]]
[[ $(systemctl is-active "$timer" || :) == inactive ]]
echo "PASS: fresh retirement restores original disabled/inactive timer"
# Default unmanaged behavior still enables and starts the timer.
bash ./deploy.sh -e kiosk_uplink_recovery_policy=preserve
systemctl is-enabled --quiet "$timer"
systemctl is-active --quiet "$timer"
# Start an actual isolated oneshot and retire while it is running. Call the
# installed policy directly so installation latency cannot hide the drain.
systemctl start --no-block "$service"
for _ in {1..40}; do
    [[ $(systemctl show "$service" -p ActiveState --value) == activating ]] && break
    sleep .1
done
[[ $(systemctl show "$service" -p ActiveState --value) == activating ]]
/usr/local/sbin/gway-uplink-recovery --policy retire
assert_retired
echo "PASS: active oneshot drained and enabled timer retired"
bash ./deploy.sh
assert_retired
bash ./deploy.sh -e kiosk_uplink_recovery_policy=restore
assert_restored
systemctl is-enabled --quiet "$timer"
systemctl is-active --quiet "$timer"
systemctl is-active --quiet gway-kiosk-status.service
curl --fail --silent --show-error http://127.0.0.1:8899/kiosk/status/data/ >/dev/null
echo "PASS: reinstall preserved retirement; explicit restore reinstated enabled/active timer and kiosk health"
