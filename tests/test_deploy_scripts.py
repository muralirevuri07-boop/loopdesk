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
