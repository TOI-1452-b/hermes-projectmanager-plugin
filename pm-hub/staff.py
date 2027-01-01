"""Create the agent of an employee, remove it again, and read the one entry of the vault an employee may have.

The SDK has no function to create an agent, so this runs Hermes' own commands, as a person would in a terminal. See
``docs/15-answers.md``.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .dashboard import projects, vault

# Switching the plugin on prepares the agent's own Python environment, which takes about a minute.
_SLOW_S = 240
_FAST_S = 60
# Where Hermes keeps the token of each vault, unless somebody changed the name.
TOKENS = {"onepassword": "OP_SERVICE_ACCOUNT_TOKEN", "bitwarden": "BWS_ACCESS_TOKEN"}
_ENTRY = {"onepassword": r"op://[^/\s][^/\n]*(/[^/\n]+){2,3}", "bitwarden": r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"}


class Failed(Exception):
    """It did not work. The message has no secret in it."""


def _run(argv: list[str], timeout: int, env: dict[str, str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Failed(f"{Path(argv[0]).name} did not finish ({type(error).__name__}).") from None


def hermes(home: Path, *command: str, timeout: int = _FAST_S) -> str:
    """Run one of Hermes' commands for the home all agents share, and give what it printed."""
    # Wide, so that its tables do not cut a value.
    env = {**os.environ, "HERMES_HOME": str(home), "COLUMNS": "400"}
    done = _run([sys.executable, "-m", "hermes_cli.main", *command], timeout, env)
    if done.returncode:
        said = " ".join((done.stderr or done.stdout).split())[-300:]
        raise Failed(f"Hermes could not run '{' '.join(command[:4])}': {said}")
    return done.stdout


def _mark(agent: str) -> str:
    """Hermes writes the description together with the agent, so this shows from the first moment that it is ours."""
    return f"pm-hub:{agent}"


def create(home: Path, agent: str, description: str, soul: str, off: tuple[str, ...], folder: Path) -> None:
    """The same steps as the page takes for a Project Manager."""
    hermes(home, "profile", "create", agent, "--no-alias", "--description", f"{description} ({_mark(agent)})", timeout=_SLOW_S)
    own = projects.agent_home(home, agent)
    if not own.is_dir():
        raise Failed(f"Hermes did not create the agent '{agent}'.")
    (own / "SOUL.md").write_text(soul, encoding="utf-8")
    projects.link_plugin(home, agent)
    hermes(home, "-p", agent, "config", "set", "agent.disabled_toolsets", json.dumps(off))
    hermes(home, "-p", agent, "config", "set", "terminal.cwd", str(folder))
    hermes(home, "-p", agent, "plugins", "enable", "pm-hub", timeout=_SLOW_S)


def remove(home: Path, agent: str) -> None:
    """Undo ``create``. An agent that somebody else made with the same name stays."""
    try:
        ours = _mark(agent) in (projects.agent_home(home, agent) / "profile.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        ours = False
    if ours:
        hermes(home, "profile", "delete", agent, "-y", timeout=_SLOW_S)


def is_entry(provider: str, entry: str) -> bool:
    return entry.isprintable() and re.fullmatch(_ENTRY[provider], entry) is not None


def read_entry(home: Path, provider: str, entry: str, secret: Callable[[str], str | None]) -> str:
    """The value of one entry, read with the vault's own tool. The token is only handed on to it."""
    if not is_entry(provider, entry):
        raise Failed("The name of the entry does not fit the vault that is connected now.")
    token = secret(TOKENS[provider])
    if not token:
        raise Failed("This agent has no token for the vault. Tell the Project Manager.")
    status = hermes(home, "secrets", provider, "status")
    # Hermes prints "/path/of/the/tool (version)".
    tool = re.sub(r"\s+\([^()]*\)$", "", vault.value(status, "op binary" if provider == "onepassword" else "bws binary"))
    if not shutil.which(tool):
        raise Failed("The vault's tool is not installed.")
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE") if key in os.environ}
    env[TOKENS[provider]] = token
    if provider == "onepassword":
        command = [tool, "read", "--", entry]
    else:
        server = vault.value(status, "Server URL")
        if server.startswith("https://"):
            env["BWS_SERVER_URL"] = server
        command = [tool, "secret", "get", entry, "--output", "json"]
    done = _run(command, _FAST_S, env)
    try:
        found = done.stdout.rstrip("\r\n") if provider == "onepassword" else json.loads(done.stdout)["value"]
    except (ValueError, KeyError, TypeError):
        found = ""
    if done.returncode or not found:
        # What the tool printed is not repeated: nobody knows what is in it.
        raise Failed("The vault did not give this entry. It may be gone, or the token may not read it.")
    return found
