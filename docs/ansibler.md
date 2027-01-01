# Ansibler controller integration

The exact source revision is recorded in `bootstrap/ANSIBLER.REVISION`.
CI verifies the shared controller files against that revision and checks the
committed playbooks using Ansibler in an isolated development environment.
The supported Raspberry Pi controller is installed-native core 2.14.18 on
Python 3.11; the development linter remains on its independently pinned
Python/core environment. Native reuse does not require the Ansibler package
on the appliance or new system packages. No offline product bundle is claimed
by this change. No automatic deployment is added.

Both the existing normal install and owner-scoped --stage-release invoke the shared controller. The separate portal staging/cutover and host firewall authorization paths are unchanged. The existing healthy no-op bypass intentionally does not run Ansible.
