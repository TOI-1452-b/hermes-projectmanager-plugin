"""Is a vault connected in Hermes? The page runs Hermes' own two commands, ``hermes secrets <vault> status`` and
``sync`` (a test read that changes nothing), and this file reads what they printed.

The plugin never sees the token: neither command prints it, and neither prints a secret's value.
"""

import os
import platform
import re
import shlex

NAMES = {"onepassword": "1Password", "bitwarden": "Bitwarden"}

_OP_VERSION = "2.44.0"
_OP_MACHINES = {"x86_64": "amd64", "aarch64": "arm64"}
_DETAIL_LIMIT = 400


def judge(provider: str, status: str, code: int, sync: str) -> dict:
    """The checklist: ``installed``, ``connected`` and ``read``, and what the last command said when it failed."""
    if provider == "onepassword":
        installed = not _value(status, "op binary").startswith("not found")
        signed_in = _value(status, "Token in env").startswith("yes") or "Active op session" in status
        # Hermes ends with 0 also when nothing could be read. Only a row "would export" was really read.
        read = code == 0 and any(re.search(r"\bwould\b", line) for line in sync.splitlines() if _in_table(line))
    else:
        installed = not _value(status, "bws binary").startswith("not installed")
        signed_in = _value(status, "Token validation").startswith("passed")
        read = code == 0
    connected = _value(status, "Enabled").startswith("yes") and signed_in
    if read:
        return {"installed": True, "connected": True, "read": True, "detail": ""}
    return {"installed": installed and bool(_value(status, "Enabled")), "connected": connected, "read": False,
            "detail": _said(sync)}


def _in_table(line: str) -> bool:
    return line.lstrip().startswith(("│", "|"))


def _value(status: str, label: str) -> str:
    """One value from the status panel, or an empty text when the panel is not there."""
    found = re.search(rf"^\s*[│|]\s+{re.escape(label)}\s{{2,}}(\S.*?)\s*[│|]\s*$", status, re.MULTILINE)
    return found[1] if found else ""


def _said(output: str) -> str:
    """The message of a command, without its tables and without the report every Hermes start prints."""
    text = output.split("This was a dry-run")[0]
    lines = [line.strip() for line in text.splitlines()
             if not re.match(r"\s*[│|┃┏┡└├╭╰+]|\s+(1Password|Bitwarden)[^:]*:", line)]
    return " ".join(line for line in lines if line)[:_DETAIL_LIMIT]


def install_op() -> str | None:
    """The command that puts 1Password's tool into the personal programs folder, when Hermes looks there.

    In a container that folder is on the volume with Hermes' data, so the tool is still there after a redeploy.
    None on a computer where the owner installs programs the usual way.
    """
    machine = _OP_MACHINES.get(platform.machine())
    # From PATH, not from the home folder: in a container a named agent can run with a home folder of its own.
    folder = next((entry for entry in os.environ.get("PATH", "").split(os.pathsep)
                   if entry.endswith("/.local/bin")), None)
    if platform.system() != "Linux" or machine is None or folder is None:
        return None
    address = f"https://cache.agilebits.com/dist/1P/op2/pkg/v{_OP_VERSION}/op_linux_{machine}_v{_OP_VERSION}.zip"
    return (f'cd "$(mktemp -d)" && curl -fsSLo op.zip {address} && python3 -m zipfile -e op.zip . '
            f"&& install -D -m 755 op {shlex.quote(folder + '/op')} && op --version")
