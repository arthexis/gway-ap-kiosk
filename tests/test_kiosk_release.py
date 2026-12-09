from pathlib import Path
import subprocess

import pytest

from scripts import kiosk_release as release


def data(value):
    return {name: value + name.encode() for name in release.FILES}


def test_stage_repeat_and_integrity(tmp_path):
    root = tmp_path / "root"
    rev = "a" * 40
    with release.locked(root):
        path = release.stage(root, rev, data(b"one"))
        assert release.verify(path)["revision"] == rev
        inode = path.stat().st_ino
        assert release.stage(root, rev, data(b"one")).stat().st_ino == inode
        with pytest.raises(ValueError):
            release.stage(root, rev, data(b"two"))
        (path / "bin/kiosk-mode").write_bytes(b"corrupted")
        with pytest.raises(ValueError):
            release.stage(root, rev, data(b"one"))


def test_pointer_replacement_and_preview(tmp_path):
    root = tmp_path / "root"
    a, b, c, d = (x * 40 for x in "abcd")
    with release.locked(root):
        for rev in (a, b, c, d):
            release.stage(root, rev, data(rev.encode()))
        release.set_pointer(root, "current", a)
        release.set_pointer(root, "previous", a)
        release.set_pointer(root, "current", b)
        assert release.pointer(root, "current") == b
        assert release.pointer(root, "previous") == a
        (root / "releases" / "unrelated").mkdir()
        assert release.retention_preview(root, {c}) == {
            a: "protected", b: "protected", c: "protected",
            d: "candidate-only", "unrelated": "unmanaged"}
        assert (root / "releases" / d).exists()


def test_lock_refuses_concurrent_writer(tmp_path):
    root = tmp_path / "root"
    with release.locked(root):
        with pytest.raises(BlockingIOError):
            with release.locked(root):
                pass


def test_no_adoption_of_incomplete_stage_or_symlink(tmp_path):
    root = tmp_path / "root"
    a, b = "a" * 40, "b" * 40
    with release.locked(root):
        (root / "releases" / a).mkdir(parents=True)
        with pytest.raises(OSError):
            release.stage(root, a, data(b"one"))
        (root / "releases" / b).symlink_to(a)
        with pytest.raises(ValueError):
            release.stage(root, b, data(b"one"))


def test_legacy_verifies_git_bytes(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    rev = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"]).decode().strip()
    source = release.payload(repo, rev)
    installed = tmp_path / "local"
    for name, blob in source.items():
        path = installed / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
        path.chmod(0o755)
    assert release.legacy_payload(installed, repo, rev) == source
    (installed / "bin/kiosk-mode").write_bytes(b"modified")
    with pytest.raises(ValueError):
        release.legacy_payload(installed, repo, rev)


def test_interrupted_switch_recovery(tmp_path):
    root = tmp_path / "root"
    a, b, c = (x * 40 for x in "abc")
    with release.locked(root):
        for rev in (a, b, c):
            release.stage(root, rev, data(rev.encode()))
        assert release.begin(root, a)
        release.switch_pending(root)
        release.complete(root)
        assert not release.begin(root, a)
        assert release.begin(root, b)
        release.switch_pending(root)
        release.complete(root)
        assert release.begin(root, c)
        release.set_pointer(root, "previous", b)
        assert set(release.retention_preview(root, {}).values()) == {"protected"}
        with pytest.raises(ValueError):
            release.begin(root, c)
        assert release.recover_pointers(root)
        assert release.recover_pointers(root)
        release.complete(root, recovered=True)
        assert release.pointer(root, "current") == b
        assert release.pointer(root, "previous") == a
        assert release.pending(root) is None


def test_status_activation_restores_previous_process_on_failed_verification(tmp_path):
    root = tmp_path / "root"
    a, b, c = (x * 40 for x in "abc")
    observed = []

    def check(revision):
        observed.append(revision)
        assert release.pointer(root, "current") == revision
        if revision == c:
            raise RuntimeError("candidate health failed")

    with release.locked(root):
        for revision in (a, b, c):
            release.stage(root, revision, data(revision.encode()))
        release.activate_status(root, a, check)
        release.activate_status(root, b, check)
        with pytest.raises(RuntimeError, match="candidate health failed"):
            release.activate_status(root, c, check)
        assert observed == [a, b, c, b]
        assert release.pointer(root, "current") == b
        assert release.pointer(root, "previous") == a
        assert release.pending(root) is None


def test_status_activation_recovers_interrupted_first_switch(tmp_path):
    root = tmp_path / "root"
    revision = "a" * 40
    observed = []
    with release.locked(root):
        release.stage(root, revision, data(b"stage"))
        release.begin(root, revision)
        release.switch_pending(root)
        release.activate_status(root, revision, observed.append)
        assert observed == [None, revision]
        assert release.pointer(root, "current") == revision
        assert release.pending(root) is None
