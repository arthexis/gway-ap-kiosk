# Legacy uplink recovery opt-out

Unmanaged nodes retain the existing connectivity-probing timer by default.
An explicit site choice to retire it is stored in a root-owned durable
journal at `/var/lib/gway-ap-kiosk/uplink-recovery-retired.json`.
Both unit conditions and the recovery executable honor this inhibit.
A fresh installation or reinstall with no policy arguments retains the
recorded choice; an interrupted operation requires explicit reconciliation.
The AP portal, Wi-Fi role dispatcher, NetworkManager and all other services
remain owned by their existing components.

## Operator-only transition

Before approval, confirm NetworkManager has both intended uplinks and a
working management path. Ensure a local console and pause other network
administration. Inspect the timer, service, and IPv4 main-table defaults:

```sh
systemctl status gway-uplink-recovery.timer gway-uplink-recovery.service
ip -4 route show default
ip -4 route show default proto 242
```

Use the normal reviewed installer with the explicit policy setting
`kiosk_uplink_recovery_policy: retire`. For a migrated installation with an
existing override, provide both `kiosk_uplink_legacy_gateway` and
`kiosk_uplink_legacy_interface` matching the observed simple protocol-242,
metric-5 main-table default. The old helper does not record the gateway in
its state, so this operator attestation plus exact route attributes and
the matching ordinary active NetworkManager default are required. No
automatic inference from protocol alone. Multiple, foreign-shaped, or
unapproved routes cause refusal, and unrelated routes are never flushed.

After the new units and executable are installed, retirement records the
previous timer enablement/activity, inhibits new starts, stops and disables
the timer, drains the running oneshot and rechecks ownership. It deletes
only the approved exact override. A subsequent install with default
`preserve` does not start the retired timer. Fresh opt-out needs no
gateway/interface when no override exists.

If interrupted, use the same explicit retirement request to resume,
or explicitly restore instead; the durable pending receipt is retained.
Review any unexpected route locally. Restore using
`kiosk_uplink_recovery_policy: restore`. This reinstates the recorded
timer enablement/activity; a separate durable restore receipt supports
resumption after interruption. The previous temporary route is never
reinserted: the recovery daemon may select a new route only from fresh
health observations. A subsequent normal install without a retirement
marker resumes the unmanaged default behavior. Do not manually remove
journal files or force-start old binaries during migration.

Static NetworkManager metrics handle link/route loss, not every upstream
Internet outage with Wi-Fi carrier still present. Retiring the daemon
intentionally gives up its active Internet-health switching. Verify
Internet, WireGuard and Ethernet OCPP connectivity before and after the
authorized trial. GWay Remote #1015/PR #1018 and OCPP CSMS #415/PR #416
remain separate rollout prerequisites. No service retirement occurs
merely by staging this code.
