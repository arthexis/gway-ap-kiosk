"""Immutable kiosk runtime payloads. Portal, RFID and mutable state are excluded."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.request import urlopen

FILES = {
    "bin/gway-kiosk-status": "kiosk/bin/gway-kiosk-status",
    "bin/kiosk-mode": "kiosk/bin/kiosk-mode",
    "sbin/gway-hdmi-kiosk-session": "kiosk/sbin/gway-hdmi-kiosk-session",
    "sbin/gway-hdmi-kiosk-layout": "kiosk/sbin/gway-hdmi-kiosk-layout",
    "libexec/gway-boot-stagger-until": "kiosk/libexec/gway-boot-stagger-until",
    "sbin/kiosk-ap": "scripts/ap/kiosk-ap",
    "sbin/gway-uplink-recovery": "scripts/ap/gway-uplink-recovery",
    "libexec/gway-kiosk-verify-activation": "scripts/verify_activation.py",
    "libexec/gway-kiosk-status-launch": "kiosk/libexec/gway-kiosk-status-launch",
}
SHA = re.compile(r"[0-9a-f]{40}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def trusted(path, kind):
    s = path.lstat()
    if not kind(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o022:
        raise ValueError(f"unsafe path: {path}")
    return s


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, data, mode):
    with path.open("xb") as out:
        os.fchmod(out.fileno(), mode)
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


@contextlib.contextmanager
def locked(root):
    root.mkdir(mode=0o755, exist_ok=True)
    trusted(root, stat.S_ISDIR)
    fd = os.open(root / ".release.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("unsafe release lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def payload(repo, revision):
    if not SHA.fullmatch(revision):
        raise ValueError("expected full Git revision")
    def git(*args):
        return subprocess.check_output(["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args])
    if git("rev-parse", "--verify", revision + "^{commit}").decode().strip() != revision:
        raise ValueError("not an exact commit")
    return {dst: git("show", revision + ":" + src) for dst, src in FILES.items()}


def manifest(revision, data):
    return {"schema": 1, "revision": revision,
            "files": {name: digest(data[name]) for name in sorted(FILES)}}


def verify(release, expected=None):
    trusted(release, stat.S_ISDIR)
    for dirname in ("bin", "sbin", "libexec"):
        trusted(release / dirname, stat.S_ISDIR)
    for name in ("REVISION", "manifest.json", *FILES):
        s = trusted(release / name, stat.S_ISREG)
        if name in FILES and not s.st_mode & 0o111:
            raise ValueError(f"not executable: {name}")
    marker = (release / "REVISION").read_text().strip()
    if marker != release.name or not SHA.fullmatch(marker):
        raise ValueError("invalid revision marker")
    actual = manifest(marker, {name: (release / name).read_bytes() for name in FILES})
    if actual != json.loads((release / "manifest.json").read_text()) or (expected is not None and actual != expected):
        raise ValueError("release payload mismatch")
    return actual


def stage(root, revision, data):
    """Caller holds the shared release lock. Never overwrite existing stages."""
    if not SHA.fullmatch(revision) or set(data) != set(FILES):
        raise ValueError("incomplete release")
    trusted(root, stat.S_ISDIR)
    releases = root / "releases"
    releases.mkdir(mode=0o755, exist_ok=True)
    trusted(releases, stat.S_ISDIR)
    sync_dir(root)
    target = releases / revision
    expected = manifest(revision, data)
    if os.path.lexists(target):
        verify(target, expected)
        return target
    temp = Path(tempfile.mkdtemp(prefix=".staging-", dir=releases))
    try:
        for dirname in ("bin", "sbin", "libexec"):
            (temp / dirname).mkdir(mode=0o755)
        for name, content in data.items():
            write(temp / name, content, 0o755)
        write(temp / "REVISION", (revision + "\n").encode(), 0o644)
        write(temp / "manifest.json", (json.dumps(expected, sort_keys=True) + "\n").encode(), 0o644)
        for dirname in ("bin", "sbin", "libexec"):
            sync_dir(temp / dirname)
        temp.chmod(0o755)
        sync_dir(temp)
        os.rename(temp, target)
        sync_dir(releases)
        verify(target, expected)
        return target
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def legacy_payload(installed, repo, revision):
    """Only adopt an exact verified installed revision; reject mixed payloads."""
    data = payload(repo, revision)
    trusted(installed, stat.S_ISDIR)
    for dirname in ("bin", "sbin", "libexec"):
        trusted(installed / dirname, stat.S_ISDIR)
    for name, expected in data.items():
        path = installed / name
        before = trusted(path, stat.S_ISREG)
        if path.read_bytes() != expected or trusted(path, stat.S_ISREG).st_ctime_ns != before.st_ctime_ns:
            raise ValueError(f"legacy payload differs: {name}")
    return data


def pointer(root, name):
    if name not in ("current", "previous"):
        raise ValueError("unknown pointer")
    path = root / name
    if not os.path.lexists(path):
        return None
    s = path.lstat()
    target = os.readlink(path)
    if s.st_uid != os.geteuid() or not re.fullmatch(r"releases/[0-9a-f]{40}", target):
        raise ValueError(f"invalid {name} pointer")
    release = root / target
    verify(release)
    return release.name


def set_pointer(root, name, revision):
    """Atomically replace one pointer; caller owns lock and transaction journal."""
    pointer(root, name)
    if not SHA.fullmatch(revision):
        raise ValueError("invalid revision")
    verify(root / "releases" / revision)
    with tempfile.TemporaryDirectory(prefix=".pointer-", dir=root) as temp:
        link = Path(temp) / name
        link.symlink_to("releases/" + revision)
        os.replace(link, root / name)
        sync_dir(root)


def retention_preview(root, in_use):
    """Classify only; deletion needs separately proven quiescence and a lock."""
    trusted(root / "releases", stat.S_ISDIR)
    protected = {pointer(root, "current"), pointer(root, "previous")} | set(in_use)
    journal = pending(root)
    if journal:
        protected.update(journal[k] for k in ("old_current", "old_previous", "target"))
    result = {}
    for entry in sorted((root / "releases").iterdir()):
        if entry.name in protected:
            result[entry.name] = "protected"
            continue
        try:
            verify(entry)
        except (OSError, ValueError):
            result[entry.name] = "unmanaged"
        else:
            result[entry.name] = "candidate-only"
    return result


def pending(root):
    path = root / ".activation.json"
    if not os.path.lexists(path):
        return None
    trusted(path, stat.S_ISREG)
    value = json.loads(path.read_text())
    if set(value) != {"schema", "old_current", "old_previous", "target"} or value["schema"] != 1:
        raise ValueError("invalid activation journal")
    for name in ("old_current", "old_previous", "target"):
        rev = value[name]
        if rev is None and name != "target":
            continue
        if not isinstance(rev, str) or not SHA.fullmatch(rev):
            raise ValueError("invalid journal revision")
        verify(root / "releases" / rev)
    return value


def begin(root, target):
    """Persist pre-switch evidence before altering either pointer."""
    if pending(root) is not None:
        raise ValueError("unresolved activation journal")
    old = pointer(root, "current")
    previous = pointer(root, "previous")
    if not SHA.fullmatch(target):
        raise ValueError("invalid target")
    verify(root / "releases" / target)
    if old is None and previous is not None:
        raise ValueError("previous without current")
    if old == target:
        return False
    value = {"schema": 1, "old_current": old, "old_previous": previous, "target": target}
    with tempfile.TemporaryDirectory(prefix=".journal-", dir=root) as temp:
        path = Path(temp) / "journal"
        write(path, json.dumps(value).encode(), 0o600)
        os.replace(path, root / ".activation.json")
        sync_dir(root)
    return True


def restore_pointer(root, name, revision):
    if revision is None:
        if pointer(root, name) is not None:
            (root / name).unlink()
            sync_dir(root)
    else:
        set_pointer(root, name, revision)


def switch_pending(root):
    value = pending(root)
    if value is None:
        raise ValueError("no pending activation")
    restore_pointer(root, "previous", value["old_current"])
    set_pointer(root, "current", value["target"])


def recover_pointers(root):
    """Restore pre-switch pointers, leaving journal until external health is proven."""
    value = pending(root)
    if value is None:
        return False
    restore_pointer(root, "current", value["old_current"])
    restore_pointer(root, "previous", value["old_previous"])
    return True


def complete(root, *, recovered=False):
    """Caller must already have verified process and service health."""
    value = pending(root)
    if value is None:
        raise ValueError("no pending activation")
    expected = (value["old_current"], value["old_previous"]) if recovered else (value["target"], value["old_current"])
    if (pointer(root, "current"), pointer(root, "previous")) != expected:
        raise ValueError("pointers not converged")
    (root / ".activation.json").unlink()
    sync_dir(root)


def activate_status(root, revision, restart_and_verify):
    """Caller holds the release lock. Recover an interrupted status switch first."""
    if recover_pointers(root):
        restart_and_verify(pointer(root, "current"))
        complete(root, recovered=True)

    if not begin(root, revision):
        restart_and_verify(revision)
        return
    try:
        switch_pending(root)
        restart_and_verify(revision)
    except Exception:
        recover_pointers(root)
        restart_and_verify(pointer(root, "current"))
        complete(root, recovered=True)
        raise
    complete(root)


def restart_status(revision):
    subprocess.run(["systemctl", "restart", "gway-kiosk-status.service"],
                   check=True, timeout=20)
    for attempt in range(5):
        try:
            with urlopen("http://127.0.0.1:8899/kiosk/status/data/", timeout=3) as response:
                if response.status != 200:
                    raise RuntimeError(f"kiosk status returned HTTP {response.status}")
            if revision is not None:
                subprocess.run(
                    ["/usr/local/libexec/gway-kiosk-verify-activation",
                     "--expected-revision", revision],
                    check=True, timeout=5,
                )
            return
        except (OSError, RuntimeError, subprocess.SubprocessError):
            if attempt == 4:
                raise
            time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description="Manage the kiosk release payload")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage", type=Path, metavar="REPOSITORY")
    mode.add_argument("--activate-status", metavar="REVISION")
    args = parser.parse_args()
    root = Path("/opt/gway-ap-kiosk")
    if args.activate_status:
        with locked(root):
            activate_status(root, args.activate_status, restart_status)
        return

    repo = args.stage.resolve()
    git = ["git", "-c", f"safe.directory={repo}", "-C", str(repo)]
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    subprocess.run([*git, "diff", "--quiet", revision, "--", *FILES.values()], check=True)
    data = payload(repo, revision)
    with locked(root):
        stage(root, revision, data)
    print(revision)


if __name__ == "__main__":
    main()
