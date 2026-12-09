# Kiosk release migration (issue #46, draft implementation)

## Ownership boundary

The standalone installer owns eight runtime executables under /usr/local/{bin,sbin,libexec}, its kiosk units/drop-ins, desktop launchers, default configuration and restricted policies. The AP portal has its own candidate tree and cutover contract under /opt/gway-ap-kiosk/portal; RFID is independently deployed by gway-rfid. Neither is part of kiosk retention. Preserve /etc/default, user configuration, runtime state, portal state and existing service enablement.

## Baseline audit

On gway-001 the eight installed executable bytes matched Git revision 21adc986cd0960d1c23414ad32bd09cb60069456. The service was active and the status endpoint returned HTTP 200. The historical stages 39b7b1a89cec3bb5b5108b2d3ab37ab84e7eac82 and 3a1368fb21c4937b0984f54e83f90b58ed92df73 were created by the initial staging work (#28/#29), contain six executables and are not complete rollback payloads. No inspected system unit referenced them. Do not delete or adopt them automatically.

## Release contract

Both deployment entrypoints stage exact Git bytes in releases/<full SHA>, verifies all eight executable hashes and a revision manifest, fsyncs the publication, rejects conflicting/incomplete releases and provides a nonblocking lock. Relative current and previous symlinks are replaced atomically one at a time. A durable journal protects both old revisions and the target until service health is established, and pointer recovery is repeatable. The regular installer verifies all eight installed executables against the staged revision and checks that the status process started after its executable was installed. It publishes `installed-revision` only after successful HTTP and activation checks. The same-revision fast path also runs the activation checker. GWAY Remote uses that checker for deep status.

Historical six-file stages are left in place. An incomplete stage for the exact requested SHA is rejected, so provisioning never silently replaces prior evidence.

## Required before activation

- Extend the existing host-global staging lock to cover the entire live activation and rollback transaction.
- Journal the exact installed file/link and unit/drop-in metadata before migration. Retain canonical /usr/local paths for systemd, sudoers, desktop and callers, with managed links via current. Handle first install and mixed-path crash recovery; reject unexpected owners or links. Do not overwrite operational configuration.
- Quiesce applicable kiosk workers, handle running HDMI/layout/uplink services without silently enabling disabled services, restore/reload/restart on failure, and verify process identity and installed revision plus HTTP before clearing the journal. The existing verification checker must be made release-link aware.
- Wire explicit rollback through the same transaction. On a repeated deployment verify pointers, checksums, service identity and health before skipping.
- Retention preview reports protected, candidate-only and unmanaged. Actual deletion must use the same lock, revalidate all roots and references, prove no process or service can acquire the candidate during deletion (or refuse), and never delete incomplete historical stages or portal/RFID data. An incomplete scan is not evidence of absence.
- Test interruption between every durable step, migration, first install, repeated upgrade, failed health, rollback and retention races in CI; separately verify on authorized gway-001 before closure.

The installer still uses the existing direct-install paths. Release pointer activation, rollback and deletion are subsequent migration steps. Do not manually call the pointer methods on a live installation.
