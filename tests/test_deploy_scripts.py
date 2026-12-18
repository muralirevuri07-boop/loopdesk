"""Static guards for scripts we cannot execute in CI (PowerShell, bash)."""

import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"


def test_powershell_functions_never_shadow_native_commands():
    """PowerShell resolves names case-insensitively: a function called `Gcloud` that runs `& gcloud`
    calls itself forever ('call depth overflow'). Fail if any helper shares a name with a command."""
    for script in DEPLOY.glob("*.ps1"):
        text = script.read_text()
        functions = {f.lower() for f in re.findall(r"^function\s+([\w-]+)", text, flags=re.M)}
        natives = {c.lower() for c in re.findall(r"&\s+([A-Za-z][\w.-]*)", text)}
        natives |= {c.lower() for c in re.findall(r"^\s*(gcloud|git|docker)\s", text, flags=re.M)}
        assert not (functions & natives), (
            f"{script.name}: function shadows a native command: {functions & natives}"
        )


def test_powershell_script_has_balanced_braces():
    for script in DEPLOY.glob("*.ps1"):
        text = re.sub(r'"(?:`.|[^"`])*"|\'[^\']*\'|#.*', "", script.read_text())  # drop strings/comments
        assert text.count("{") == text.count("}"), script.name
        assert text.count("(") == text.count(")"), script.name


def test_shell_scripts_use_unix_line_endings_and_strict_mode():
    for script in DEPLOY.glob("*.sh"):
        raw = script.read_bytes()
        assert b"\r\n" not in raw, f"{script.name} has CRLF line endings"
        assert b"set -euo pipefail" in raw


def test_redis_url_validation_rejects_placeholders_and_accepts_real_urls():
    """Pull the regex out of the PowerShell script and check it. (.NET and Python agree on this syntax.)"""
    text = (DEPLOY / "gcp-setup.ps1").read_text()
    pattern = re.search(r"\$RedisPattern = '([^']+)'", text).group(1)
    assert "YOUR_" in text  # explicit placeholder check exists too
    good = [
        "redis://default:abc123XYZ@redis-12345.c1.ap-south-1-1.ec2.cloud.redislabs.com:12345",
        "redis://default:pw@10.0.0.5:6379",
        "rediss://default:pw@host.example.com:6380/0",
        "redis://host.example.com:6379",
    ]
    bad = [
        "redis://default:YOUR_PASSWORD@YOUR_HOST:YOUR_PORT",  # the exact mistake from the first deploy
        "redis://default:pw@host",  # no port
        "http://default:pw@host:6379",
        "redis://default:pw@host:port",
        "",
    ]
    assert all(re.match(pattern, u) for u in good)
    assert not any(re.match(pattern, u) for u in bad)


def test_setup_script_no_longer_uses_fragile_log_query():
    assert "logging read" not in (DEPLOY / "gcp-setup.ps1").read_text()


def test_deploy_workflow_is_self_diagnosing_and_avoids_reserved_paths():
    text = (DEPLOY.parent / ".github" / "workflows" / "deploy.yml").read_text()
    assert "/healthz" not in text  # Cloud Run reserves it; the smoke test must use /health
    assert "Missing or empty GitHub Actions variables" in text  # clear error for a missing variable
    assert "docker push" in text and "gcloud builds submit" not in text  # no Cloud Build permission maze
    assert "git rev-parse --short=12 HEAD" in text  # tag the tested commit, not the branch tip
