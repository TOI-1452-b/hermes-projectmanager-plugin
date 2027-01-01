"""Is a vault connected in Hermes? The page runs Hermes' own two commands, ``hermes secrets <vault> status`` and
``sync`` (a test read that changes nothing), and this file reads what they printed.

Nothing here sees the token: neither command prints it, and neither prints a secret's value. Only ``staff.py`` hands it
on, when an employee reads the entry the owner approved.
"""

import platform
import re
import shlex
from pathlib import Path

NAMES = {"onepassword": "1Password", "bitwarden": "Bitwarden"}

_OP_VERSION = "2.44.0"
_OP_MACHINES = {"x86_64": "amd64", "aarch64": "arm64"}
_DETAIL_LIMIT = 400


def judge(provider: str, status: str, code: int, sync: str) -> dict:
    """The checklist: ``installed``, ``connected`` and ``read``, and what the last command said when it failed."""
    if provider == "onepassword":
        installed = not value(status, "op binary").startswith("not found")
        signed_in = value(status, "Token in env").startswith("yes") or "Active op session" in status
        # Hermes ends with 0 also when nothing could be read. Only a row "would export" was really read.
        read = code == 0 and any(re.search(r"\bwould\b", line) for line in sync.splitlines() if _in_table(line))
    else:
        installed = not value(status, "bws binary").startswith("not installed")
        signed_in = value(status, "Token validation").startswith("passed")
        read = code == 0
    connected = value(status, "Enabled").startswith("yes") and signed_in
    if read:
        return {"installed": True, "connected": True, "read": True, "detail": ""}
    return {"installed": installed and bool(value(status, "Enabled")), "connected": connected, "read": False,
            "detail": _said(sync)}


def _in_table(line: str) -> bool:
    return line.lstrip().startswith(("│", "|"))


def value(status: str, label: str) -> str:
    """One value from the status panel, or an empty text when the panel is not there."""
    found = re.search(rf"^\s*[│|]\s+{re.escape(label)}\s{{2,}}(\S.*?)\s*[│|]\s*$", status, re.MULTILINE)
    return found[1] if found else ""


def _said(output: str) -> str:
    """The message of a command, without its tables and without the report every Hermes start prints."""
    text = output.split("This was a dry-run")[0]
    lines = [line.strip() for line in text.splitlines()
             if not re.match(r"\s*[│|┃┏┡└├╭╰+]|\s+(1Password|Bitwarden)[^:]*:", line)]
    return " ".join(line for line in lines if line)[:_DETAIL_LIMIT]


def install_op(home: Path) -> str | None:
    """The command that puts 1Password's tool next to our data and tells Hermes where it is.

    Not into a folder on PATH: in a container those can be outside the volume, and a redeploy empties them.
    None where 1Password has no such file for this computer. The owner then installs the tool the usual way.
    """
    machine = _OP_MACHINES.get(platform.machine())
    if platform.system() != "Linux" or machine is None:
        return None
    address = f"https://cache.agilebits.com/dist/1P/op2/pkg/v{_OP_VERSION}/op_linux_{machine}_v{_OP_VERSION}.zip"
    op = shlex.quote(str(home / "plugin-data" / "pm-hub" / "bin" / "op"))
    return (f'cd "$(mktemp -d)" && curl -fsSLo op.zip {address} && python3 -m zipfile -e op.zip . '
            f"&& install -D -m 755 op {op} && hermes -p default config set secrets.onepassword.binary_path {op}")
