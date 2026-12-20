"""docker-compose.yml, Dockerfile and .dockerignore.

The compose file is parsed by indentation, not with a YAML library (like AgenTack's
tests/test_compose.py): the file is ours and its layout is fixed.
"""

import re

import pytest
from pathlib import Path

from agent.config import Settings

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
DOCKERIGNORE = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()


def yaml_code(line: str) -> str:
    """The line without a trailing comment; empty for a whole-line comment."""
    if line.strip().startswith("#"):
        return ""
    return re.split(r"\s#", line, maxsplit=1)[0].rstrip()


def yaml_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def yaml_block(lines: list[str], key: str, indent: int) -> list[str]:
    """The lines nested under `key:` at exactly `indent` spaces."""
    for start, line in enumerate(lines):
        code = yaml_code(line).strip()
        if yaml_indent(line) == indent and (code == f"{key}:" or code.startswith(f"{key}: ")):
            body = []
            for nested in lines[start + 1 :]:
                if yaml_code(nested) and yaml_indent(nested) <= indent:
                    break
                body.append(nested)
            return body
    raise AssertionError(f"no {key!r} at indent {indent}")


def yaml_values(lines: list[str], indent: int) -> dict[str, str]:
    """`key: value` pairs at exactly `indent` spaces; a key that opens a block maps to ""."""
    pairs = {}
    for line in lines:
        code = yaml_code(line)
        if code and yaml_indent(line) == indent:
            key, _, value = code.strip().partition(":")
            pairs[key] = value.strip()
    return pairs


def list_items(lines: list[str]) -> list[str]:
    return [yaml_code(line).strip()[2:] for line in lines if yaml_code(line).strip().startswith("- ")]


SERVICES = yaml_block(COMPOSE, "services", 0)
AGENTS = yaml_block(SERVICES, "agents", 2)
SERVICE = yaml_values(AGENTS, 4)


# ---- compose -----------------------------------------------------------------------------------

def test_one_service():
    assert set(yaml_values(SERVICES, 2)) == {"agents"}


def test_port_bound_to_loopback_only():
    assert list_items(yaml_block(AGENTS, "ports", 4)) == ['"127.0.0.1:${AGENT_PORT:-8100}:8100"']
    assert not any("expose" in yaml_code(line) for line in COMPOSE)


def test_env_file_is_dot_env_only():
    assert SERVICE["env_file"] == ".env"
    assert sum("env_file" in yaml_code(line) for line in COMPOSE) == 1
    # The only inline settings are fixed container paths, none of them secret.
    assert yaml_values(yaml_block(AGENTS, "environment", 4), 6) == {
        "AGENT_DATA_DIR": "/data",
        "AGENT_HOST": "0.0.0.0",
        "AGENT_PORT": '"8100"',
    }


def test_no_literal_secrets():
    secret_name = re.compile(r"(KEY|SECRET|SALT|TOKEN|PASSWORD)", re.I)
    for line in COMPOSE:
        code = yaml_code(line)
        assert not re.search(r"[A-Fa-f0-9]{32,}", code), line
        key, sep, value = code.strip().partition(":")
        if sep and secret_name.search(key) and value.strip():
            assert value.strip().startswith("${"), line


def test_data_volume():
    assert list_items(yaml_block(AGENTS, "volumes", 4)) == ["agent_data:/data"]
    assert "agent_data" in yaml_values(yaml_block(COMPOSE, "volumes", 0), 2)


def test_healthcheck():
    health = yaml_values(yaml_block(AGENTS, "healthcheck", 4), 6)
    assert "urllib.request" in health["test"] and "http://127.0.0.1:8100/healthz" in health["test"]
    assert "curl" not in health["test"]


def test_external_network_from_env():
    assert set(yaml_values(yaml_block(AGENTS, "networks", 4), 6)) == {"agentack", "egress"}
    network = yaml_values(yaml_block(yaml_block(COMPOSE, "networks", 0), "agentack", 2), 4)
    assert network["external"] == "true"
    assert network["name"].startswith("${AGENT_DOCKER_NETWORK:?")


def test_hardening_limits_and_graceful_stop():
    assert SERVICE["restart"] == "unless-stopped"
    assert SERVICE["read_only"] == "true"
    assert SERVICE["tmpfs"] == "[/tmp]"
    assert SERVICE["init"] == "true"
    assert SERVICE["mem_limit"] == "${AGENT_MEM_LIMIT:-512m}"
    assert SERVICE["cpus"] == "${AGENT_CPUS:-1.0}"
    default_grace = Settings.model_fields["agent_shutdown_grace_seconds"].default
    assert SERVICE["stop_grace_period"] == f"${{AGENT_SHUTDOWN_GRACE_SECONDS:-{default_grace}}}s"


# ---- Dockerfile --------------------------------------------------------------------------------

def _final_stage() -> list[str]:
    starts = [i for i, line in enumerate(DOCKERFILE) if line.startswith("FROM ")]
    return DOCKERFILE[starts[-1] :]


def test_runs_as_non_root_user():
    users = [line.split()[1] for line in _final_stage() if line.startswith("USER ")]
    assert users, "no USER in the final stage"
    assert users[-1].split(":")[0] not in ("root", "0")


def test_no_env_file_or_secrets_in_image():
    for line in DOCKERFILE:
        if line.startswith(("COPY", "ADD")):
            assert ".env" not in line, line
            assert not re.search(r"\s\.\s+\.?/?\s*$", line), f"copies the whole context: {line}"
        assert not re.match(r"(ARG|ENV)\s+\S*(KEY|SECRET|SALT|TOKEN|PASSWORD)", line, re.I), line


def test_healthcheck_and_build_rules():
    text = "\n".join(DOCKERFILE)
    assert re.search(r"^HEALTHCHECK .*\n?.*urllib\.request.*127\.0\.0\.1:8100/healthz", text, re.M)
    assert "curl" not in text
    assert text.count("uv sync --frozen --no-dev") == 2
    assert "FROM python:3.12-slim AS builder" in text
    assert "PYTHONDONTWRITEBYTECODE=1" in text and "PYTHONUNBUFFERED=1" in text


def test_dockerignore_keeps_secrets_and_data_out():
    entries = {line.strip() for line in DOCKERIGNORE if line.strip() and not line.startswith("#")}
    assert {".env", "data/", "out/", ".git", ".venv", ".pytest_cache"} <= entries


# ---- public through the tunnel (Milestone 4) ---------------------------------------------------

def test_tunnel_reaches_the_service_by_a_stable_name_on_the_network():
    agentack = yaml_values(yaml_block(yaml_block(AGENTS, "networks", 4), "agentack", 6), 8)
    assert agentack["aliases"] == "[agentack-agents]"
    # The container listens on all its interfaces (for cloudflared), on the port the route names.
    env = yaml_values(yaml_block(AGENTS, "environment", 4), 6)
    assert env["AGENT_HOST"] == "0.0.0.0" and env["AGENT_PORT"] == '"8100"'


def test_no_tunnel_or_public_port_in_this_compose_file():
    """The tunnel is AgenTack's cloudflared; this file publishes nothing beyond loopback."""
    text = "\n".join(yaml_code(line) for line in COMPOSE)
    assert "cloudflared" not in text and "TUNNEL_TOKEN" not in text
    assert "0.0.0.0:" not in text
    for line in list_items(yaml_block(AGENTS, "ports", 4)):
        assert line.strip('"').startswith("127.0.0.1:")


ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
RUNBOOK = (ROOT / "deploy" / "RUNBOOK.md").read_text(encoding="utf-8")


def env_example() -> dict[str, str]:
    pairs = {}
    for line in ENV_EXAMPLE:
        if line.strip() and not line.startswith("#"):
            key, _, value = line.partition("=")
            pairs[key] = value
    return pairs


def test_env_example_keeps_guest_builds_off():
    assert env_example()["AGENT_GUEST_BUILDS"] == "false"
    assert Settings.model_fields["agent_guest_builds"].default is False


def test_runbook_covers_the_tunnel_route_and_env():
    assert "Zero Trust" in RUNBOOK and "http://agentack-agents:8100" in RUNBOOK
    for setting in ("AGENT_CLIENT_IP_HEADER=CF-Connecting-IP", "AGENT_ALLOWED_ORIGIN=", "AGENT_GUEST_BUILDS=false"):
        assert setting in RUNBOOK
    assert "build.example.com" in RUNBOOK


def test_docs_use_placeholder_domains_only():
    """No real domain in the docs: example.com (and its subdomains), localhost and the Docker names only."""
    hosts = re.compile(r"https?://([A-Za-z0-9.-]+)")
    # 169.254.169.254: the cloud instance metadata service's fixed address (the lead finder's runbook checks it).
    allowed = re.compile(
        r"^(?:[\w-]+\.)*example\.(?:com|net)$|^(localhost|127\.0\.0\.1|169\.254\.169\.254|api|agentack-agents|sites)$"
    )
    for name in ("README.md", "deploy/RUNBOOK.md", ".env.example", "docker-compose.yml", "docs/API.md"):
        for host in hosts.findall((ROOT / name).read_text(encoding="utf-8")):
            assert allowed.match(host), f"{name}: {host}"


# ---- instance metadata: only this service (deploy/imds-guard.sh) -------------------------------

ENV_DEFAULT_SUBNET = "10.203.0.0/28"


def test_own_egress_network_is_the_default_route():
    nets = yaml_block(AGENTS, "networks", 4)
    assert yaml_values(yaml_block(nets, "egress", 6), 8)["gw_priority"] == "100"
    assert yaml_values(yaml_block(nets, "agentack", 6), 8)["gw_priority"] == "0"
    egress = yaml_block(yaml_block(COMPOSE, "networks", 0), "egress", 2)
    assert yaml_values(egress, 4)["name"] == "agentack-agents-egress"
    assert "external" not in yaml_values(egress, 4)  # ours: created by this compose file, with our subnet
    assert list_items(egress) == [f"subnet: ${{AGENT_EGRESS_SUBNET:-{ENV_DEFAULT_SUBNET}}}"]
    assert env_example()["AGENT_EGRESS_SUBNET"] == ENV_DEFAULT_SUBNET


def test_egress_subnet_overlaps_no_known_network():
    import ipaddress

    subnet = ipaddress.ip_network(ENV_DEFAULT_SUBNET)
    # Docker's default bridge and first user networks, and the default VPC range.
    for taken in ("172.17.0.0/16", "172.18.0.0/16", "172.31.0.0/16", "169.254.0.0/16"):
        assert not subnet.overlaps(ipaddress.ip_network(taken))


GUARD = ROOT / "deploy" / "imds-guard.sh"
FAKE_IPTABLES = """#!/usr/bin/env python3
import json, os, sys
state_file = os.environ["FAKE_IPTABLES_STATE"]
state = json.load(open(state_file)) if os.path.exists(state_file) else {"DOCKER-USER": [["-j", "RETURN"]]}
args = sys.argv[1:]
with open(state_file + ".log", "a") as log:
    log.write(" ".join(args) + "\\n")
def save():
    json.dump(state, open(state_file, "w"))
op, chain, rule = args[0], (args[1] if len(args) > 1 else ""), args[2:]
if op == "-n":
    sys.exit(0 if args[2] in state else 1)
if op == "-N":
    if chain in state: sys.exit(1)
    state[chain] = []; save(); sys.exit(0)
if op == "-A":
    state[chain].append(rule); save(); sys.exit(0)
if op == "-I":
    state[chain].insert(int(rule[0]) - 1, rule[1:]); save(); sys.exit(0)
if op == "-C":
    sys.exit(0 if chain in state and rule in state[chain] else 1)
if op == "-D":
    if chain not in state: sys.exit(1)
    if rule and rule[0].isdigit():
        state[chain].pop(int(rule[0]) - 1); save(); sys.exit(0)
    if rule in state[chain]:
        state[chain].remove(rule); save(); sys.exit(0)
    sys.exit(1)
if op == "-S":
    print("-N " + chain)
    for r in state.get(chain, []): print("-A " + chain + " " + " ".join(r))
    sys.exit(0)
if op == "-F":
    if chain not in state: sys.exit(1)
    state[chain] = []; save(); sys.exit(0)
if op == "-X":
    if chain not in state: sys.exit(1)
    del state[chain]; save(); sys.exit(0)
sys.exit(3)
"""


def run_guard(tmp_path, *args):
    import json
    import os
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "iptables"
    fake.write_text(FAKE_IPTABLES)
    fake.chmod(0o755)
    state = tmp_path / "state.json"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_IPTABLES_STATE": str(state)}
    result = subprocess.run(["sh", str(GUARD), *args], env=env, capture_output=True, text=True, timeout=30)
    rules = json.loads(state.read_text()) if state.exists() else {}
    return result, rules


def test_guard_lets_only_the_subnet_reach_the_metadata_service(tmp_path):
    result, rules = run_guard(tmp_path, ENV_DEFAULT_SUBNET)
    assert result.returncode == 0, result.stderr
    assert rules["AGENTS-IMDS-GUARD"] == [["-s", ENV_DEFAULT_SUBNET, "-j", "RETURN"], ["-j", "DROP"]]
    assert rules["DOCKER-USER"][0] == ["-d", "169.254.169.254/32", "-j", "AGENTS-IMDS-GUARD"]


def test_guard_runs_again_without_copies_and_can_change_subnet(tmp_path):
    run_guard(tmp_path, ENV_DEFAULT_SUBNET)
    result, rules = run_guard(tmp_path, "10.204.0.0/28")
    assert result.returncode == 0, result.stderr
    assert rules["AGENTS-IMDS-GUARD"] == [["-s", "10.204.0.0/28", "-j", "RETURN"], ["-j", "DROP"]]
    jumps = [r for r in rules["DOCKER-USER"] if r[-1] == "AGENTS-IMDS-GUARD"]
    assert len(jumps) == 1


def test_guard_can_be_removed(tmp_path):
    run_guard(tmp_path, ENV_DEFAULT_SUBNET)
    result, rules = run_guard(tmp_path, "--remove")
    assert result.returncode == 0
    assert "AGENTS-IMDS-GUARD" not in rules and rules["DOCKER-USER"] == [["-j", "RETURN"]]


@pytest.mark.parametrize("arg", ["", "10.203.0.0", "10.203.0.0/28; reboot", "0.0.0.0/0 -j ACCEPT", "fd00::/8"])
def test_guard_refuses_anything_but_one_ipv4_subnet(tmp_path, arg):
    result, rules = run_guard(tmp_path, arg)
    assert result.returncode == 2 and rules == {}


def test_guard_needs_docker_running(tmp_path):
    import json

    (tmp_path / "state.json").write_text(json.dumps({}))  # no DOCKER-USER chain yet
    result, rules = run_guard(tmp_path, ENV_DEFAULT_SUBNET)
    assert result.returncode != 0 and "AGENTS-IMDS-GUARD" not in rules
