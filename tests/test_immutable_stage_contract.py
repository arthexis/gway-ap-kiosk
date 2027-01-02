"""Increment 1 contract: immutable staging, no live AP/kiosk activation."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "ansible/playbooks/stage-release.yml"


def test_stage_playbook_syntax():
    result = subprocess.run(
        ["ansible-playbook", "--syntax-check", "-i", "localhost,", str(STAGE)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_stage_and_install_use_same_payload_writer():
    install = (ROOT / "ansible/playbooks/install.yml").read_text()
    stage = STAGE.read_text()
    assert "scripts/kiosk_release.py" in stage
    assert "scripts/kiosk_release.py" in install
    assert "systemd_service" not in stage
    assert "installed-revision" not in stage


def test_default_deployment_retained_and_stage_explicit():
    script = (ROOT / "deploy.sh").read_text()
    assert 'if [[ "${1:-}" == "--stage-release" ]]' in script
    assert 'exec "$repo_dir/bootstrap/run-playbook.sh"' in script
    assert "ansible/playbooks/stage-release.yml" in script
    assert 'ansible/playbooks/install.yml' in script
    assert "flock -n 9" in script
    parsed = subprocess.run(["bash", "-n", "deploy.sh"], cwd=ROOT,
                            text=True, capture_output=True)
    assert parsed.returncode == 0, parsed.stderr
