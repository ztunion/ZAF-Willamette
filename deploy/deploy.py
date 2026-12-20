#!/usr/bin/env python3
"""Cross-platform operator helper for the existing ZAF-Willamette deployment."""

# Copyright © 2026 ZTUnion LLC. All rights reserved.

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
ZAF_HOME = Path(os.environ.get("ZAF_HOME", Path.home() / ".zaf"))
CONFIG_FILE = ZAF_HOME / "config.json"
DEFAULT_CONFIG = SCRIPT_DIR / "config.default.json"
LOG_FILE = ZAF_HOME / "deploy.log"
SSH_DIR = ZAF_HOME / "ssh"
SSH_KEY = SSH_DIR / "willamette"
GCLOUD_CONFIG = Path(os.environ.get("CLOUDSDK_CONFIG", ZAF_HOME / "gcloud"))
os.environ["CLOUDSDK_CONFIG"] = str(GCLOUD_CONFIG)

for directory in (ZAF_HOME, GCLOUD_CONFIG, SSH_DIR):
    directory.mkdir(parents=True, exist_ok=True)


def log(message: str) -> None:
    try:
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")
    except OSError:
        # Logging must never hide the real operator error.
        pass


def step(message: str) -> None:
    print(f"[ZAF] {message}")
    log(message)


def ok(message: str) -> None:
    print(f"  OK  {message}")
    log(f"OK: {message}")


def warn(message: str) -> None:
    print(f" WARN {message}")
    log(f"WARN: {message}")


def operator_command(command: str) -> str:
    prefix = "deploy" if os.name == "nt" else "./deploy"
    return f"{prefix} {command}"


def zaf_login_command() -> str:
    if os.name == "nt":
        return (
            'set "CLOUDSDK_CONFIG=%USERPROFILE%\\.zaf\\gcloud" && '
            "gcloud.cmd auth login"
        )
    return 'CLOUDSDK_CONFIG="$HOME/.zaf/gcloud" gcloud auth login'


def short_details(value: str, max_lines: int = 14, max_chars: int = 2600) -> str:
    lines = [line.rstrip() for line in value.strip().splitlines() if line.strip()]
    text = "\n".join(lines[:max_lines])
    if len(lines) > max_lines:
        text += "\n..."
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n..."
    return text


def fail_with_help(
    message: str,
    suggestions: list[str] | tuple[str, ...],
    details: str = "",
) -> "NoReturn":
    print(f" FAIL {message}", file=sys.stderr)
    log(f"FAIL: {message}")
    if details:
        cleaned = short_details(details)
        print("\nDetails:", file=sys.stderr)
        print(cleaned, file=sys.stderr)
        log(f"DETAILS: {cleaned}")
    if suggestions:
        print("\nWhat to do:", file=sys.stderr)
        for suggestion in suggestions:
            print(f"  -> {suggestion}", file=sys.stderr)
    raise SystemExit(1)


def fail_gcloud(
    command: list[str],
    result: subprocess.CompletedProcess[str],
) -> "NoReturn":
    details = (result.stderr or result.stdout or "").strip()
    lower = details.lower()
    suggestions: list[str] = []

    if any(
        marker in lower
        for marker in (
            "reauthentication failed",
            "invalid_grant",
            "login required",
            "please run: gcloud auth login",
            "no credentialed accounts",
        )
    ):
        suggestions.extend(
            [
                f"Sign in to the isolated ZAF profile: {zaf_login_command()}",
                f"Then retry: {operator_command('start')}",
            ]
        )
    elif "permission" in lower or "403" in lower or "forbidden" in lower:
        joined = " ".join(command).lower()
        if "compute.firewalls.update" in lower or "firewall" in joined:
            suggestions.append(
                f"Ask the project administrator to allow your current public IP on "
                f"'{FIREWALL_RULE}' or grant the required compute.firewalls.update permission."
            )
        elif "compute.instances.start" in lower or (
            "instances" in command and "start" in command
        ):
            suggestions.append(
                f"Ask the project administrator for permission to start VM '{PROXY_VM}'."
            )
        elif "setcommoninstancemetadata" in lower or "ssh" in joined:
            suggestions.append(
                "Ask the project administrator to verify your Compute Engine SSH/OS Login permissions."
            )
        else:
            suggestions.append(
                f"Confirm your Google account has the required access to project '{PROJECT}'."
            )
        suggestions.extend(
            [
                "Do not grant a broad role just to bypass the error; use the missing permission shown above.",
                f"Run {operator_command('doctor')} and share the generated doctor.txt file.",
            ]
        )
    elif any(
        marker in lower
        for marker in ("api has not been used", "api is not enabled", "service_disabled")
    ):
        suggestions.extend(
            [
                f"Ask the project administrator to enable the required Google Cloud API in '{PROJECT}'.",
                f"Then retry: {operator_command('start')}",
            ]
        )
    elif any(marker in lower for marker in ("quota", "resource_exhausted", "429")):
        suggestions.extend(
            [
                "Check Google Cloud quota/billing for the project and retry after the quota condition clears.",
                f"Run {operator_command('doctor')} for the current environment state.",
            ]
        )
    elif "not found" in lower or "404" in lower:
        suggestions.extend(
            [
                f"Run {operator_command('doctor')} to identify the missing or renamed resource.",
                "If a persistent GCP resource was deleted, administrator bootstrap is required.",
            ]
        )
    else:
        suggestions.extend(
            [
                f"Run {operator_command('doctor')} for a shareable diagnostic.",
                f"Review {LOG_FILE} if more command detail is needed.",
            ]
        )

    log(f"GCLOUD COMMAND: {' '.join(command)}")
    fail_with_help(
        f"Google Cloud command failed (exit {result.returncode}).",
        suggestions,
        details,
    )


def ssh_failure_suggestions(details: str) -> list[str]:
    lower = details.lower()
    suggestions = [f"Run {operator_command('doctor')} and share the generated diagnostic."]
    if "permission denied" in lower or "publickey" in lower:
        suggestions.append(
            f"Ask the project administrator to verify SSH/OS Login access for "
            f"'{PROXY_SSH_USER}@{PROXY_VM}'."
        )
    elif "sudo" in lower and (
        "password is required" in lower or "a terminal is required" in lower
    ):
        suggestions.append(
            f"The VM user '{PROXY_SSH_USER}' needs non-interactive sudo for the "
            "willamette-mitm service checks."
        )
    elif any(
        marker in lower
        for marker in ("timed out", "connection refused", "network is unreachable")
    ):
        suggestions.append(
            "Check VPN/network connectivity and SSH access to the proxy VM, then retry."
        )
    else:
        suggestions.append(
            f"Verify that '{PROXY_VM}' is reachable and the configured SSH user is '{PROXY_SSH_USER}'."
        )
    return suggestions


def fail(message: str) -> "NoReturn":
    print(f" FAIL {message}", file=sys.stderr)
    log(f"FAIL: {message}")
    raise SystemExit(1)


def load_config() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        shutil.copyfile(DEFAULT_CONFIG, CONFIG_FILE)
        ok(f"Created one-time config: {CONFIG_FILE}")

    try:
        config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"Could not read {CONFIG_FILE}: {exc}")

    required = (
        "project",
        "region",
        "zone",
        "cms_service",
        "console_service",
        "proxy_vm",
        "proxy_ssh_user",
        "proxy_port",
        "firewall_rule",
    )
    missing = [key for key in required if not config.get(key)]
    if missing:
        fail(f"Missing config values in {CONFIG_FILE}: {', '.join(missing)}")
    return config


CONFIG = load_config()
PROJECT = str(CONFIG["project"])
REGION = str(CONFIG["region"])
ZONE = str(CONFIG["zone"])
CMS_SERVICE = str(CONFIG["cms_service"])
CONSOLE_SERVICE = str(CONFIG["console_service"])
PROXY_VM = str(CONFIG["proxy_vm"])
PROXY_SSH_USER = str(CONFIG["proxy_ssh_user"])
PROXY_PORT = int(CONFIG["proxy_port"])
FIREWALL_RULE = str(CONFIG["firewall_rule"])


def gcloud_executable() -> str:
    configured = os.environ.get("ZAF_GCLOUD", "").strip()
    if configured and Path(configured).exists():
        return configured

    names = ["gcloud.cmd", "gcloud"] if os.name == "nt" else ["gcloud"]
    for name in names:
        path = shutil.which(name)
        if path:
            return path

    suggestions: list[str] = []
    if sys.platform == "darwin":
        if shutil.which("brew"):
            suggestions.append("Install gcloud: brew update && brew install --cask gcloud-cli")
        else:
            suggestions.extend(
                [
                    "Install Google Cloud CLI: https://cloud.google.com/sdk/docs/install",
                    "Homebrew is optional: https://brew.sh",
                ]
            )
    else:
        suggestions.append(
            "Install Google Cloud CLI: https://cloud.google.com/sdk/docs/install"
        )
    suggestions.append(f"Then retry: {operator_command('start')}")
    fail_with_help("Google Cloud CLI (gcloud) was not found.", suggestions)


GCLOUD = gcloud_executable()


def run_gcloud(
    *args: str,
    check: bool = False,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    command = [GCLOUD, *args]
    result = subprocess.run(
        command,
        text=True,
        capture_output=capture,
        env=os.environ.copy(),
        check=False,
    )
    if check and result.returncode != 0:
        fail_gcloud(command, result)
    return result


def gcloud_text(*args: str) -> str:
    result = run_gcloud(*args)
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def gcloud_json(*args: str) -> Any | None:
    result = run_gcloud(*args, "--format=json")
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


def ensure_auth() -> None:
    if run_gcloud("auth", "print-access-token").returncode != 0:
        warn("No usable Google Cloud login in the ZAF profile.")
        step("Opening Google sign-in in your browser...")
        result = run_gcloud("auth", "login", capture=False)
        if result.returncode != 0:
            fail_with_help(
                "Google sign-in did not complete.",
                [
                    f"Try the login directly: {zaf_login_command()}",
                    f"Then retry: {operator_command('start')}",
                ],
            )

    run_gcloud("config", "set", "project", PROJECT, "--quiet", check=True)
    account = gcloud_text("config", "get-value", "account")
    if not account or account == "(unset)":
        fail("No active Google Cloud account.")
    ok(f"Signed in as {account}; project {PROJECT}")


def firestore_exists() -> bool:
    return (
        run_gcloud(
            "firestore",
            "databases",
            "describe",
            "--database=(default)",
            "--project",
            PROJECT,
            "--quiet",
        ).returncode
        == 0
    )


def cloud_run_service(name: str) -> dict[str, Any] | None:
    value = gcloud_json(
        "run",
        "services",
        "describe",
        name,
        "--region",
        REGION,
        "--project",
        PROJECT,
    )
    return value if isinstance(value, dict) else None


def cloud_run_url(name: str) -> str:
    service = cloud_run_service(name)
    if not service:
        return ""
    return str(service.get("status", {}).get("url", ""))


def vm_info() -> dict[str, Any] | None:
    value = gcloud_json(
        "compute",
        "instances",
        "describe",
        PROXY_VM,
        "--zone",
        ZONE,
        "--project",
        PROJECT,
    )
    return value if isinstance(value, dict) else None


def vm_status() -> str:
    info = vm_info()
    return str(info.get("status", "")) if info else ""


def proxy_ip() -> str:
    info = vm_info()
    if not info:
        return ""
    try:
        return str(info["networkInterfaces"][0]["accessConfigs"][0]["natIP"])
    except (KeyError, IndexError, TypeError):
        return ""


def ensure_existing_infrastructure() -> None:
    step("Checking existing ZAF infrastructure...")
    if not firestore_exists():
        fail("Firestore is missing. Administrator bootstrap is required.")
    if not cloud_run_url(CMS_SERVICE):
        fail(
            f"CMS service '{CMS_SERVICE}' is missing or not ready. "
            "Administrator bootstrap is required."
        )
    if not cloud_run_url(CONSOLE_SERVICE):
        fail(
            f"CMS Console '{CONSOLE_SERVICE}' is missing or not ready. "
            "Administrator bootstrap is required."
        )
    if not vm_status():
        fail(f"Proxy VM '{PROXY_VM}' is missing. Administrator bootstrap is required.")
    ok("Existing Firestore, CMS, Console and proxy VM found")


def public_ip() -> str:
    for endpoint in (
        "https://checkip.amazonaws.com",
        "https://api.ipify.org",
    ):
        try:
            with urllib.request.urlopen(endpoint, timeout=8) as response:
                value = response.read().decode("ascii").strip()
                if value:
                    return value
        except Exception:
            continue
    return ""


def ensure_firewall() -> None:
    ip = public_ip()
    if not ip:
        fail_with_help(
            "Could not determine this computer's public IP.",
            [
                "Check internet/VPN connectivity and retry.",
                "If your network blocks public-IP lookup services, ask an administrator to allowlist your public IP manually.",
            ],
        )
    wanted = f"{ip}/32"

    firewall = gcloud_json(
        "compute",
        "firewall-rules",
        "describe",
        FIREWALL_RULE,
        "--project",
        PROJECT,
    )
    if not isinstance(firewall, dict):
        fail(f"Firewall rule '{FIREWALL_RULE}' is missing. Administrator bootstrap is required.")

    ranges = [str(item) for item in firewall.get("sourceRanges", [])]
    if wanted in ranges:
        ok(f"Proxy firewall allows this computer ({wanted})")
        return

    step(f"Adding this computer ({wanted}) to proxy firewall allowlist...")
    new_ranges = list(dict.fromkeys([*ranges, wanted]))
    result = run_gcloud(
        "compute",
        "firewall-rules",
        "update",
        FIREWALL_RULE,
        "--project",
        PROJECT,
        f"--source-ranges={','.join(new_ranges)}",
        "--quiet",
    )
    if result.returncode != 0:
        fail_gcloud(
            [GCLOUD, "compute", "firewall-rules", "update", FIREWALL_RULE],
            result,
        )
    ok(f"Proxy firewall allows this computer ({wanted})")


def ensure_vm_running() -> None:
    status = vm_status()
    if not status:
        fail(f"Proxy VM '{PROXY_VM}' does not exist.")
    if status == "RUNNING":
        ok("Proxy VM running")
        return

    step("Starting proxy VM...")
    run_gcloud(
        "compute",
        "instances",
        "start",
        PROXY_VM,
        "--zone",
        ZONE,
        "--project",
        PROJECT,
        "--quiet",
        check=True,
    )
    for _ in range(30):
        if vm_status() == "RUNNING":
            ok("Proxy VM running")
            return
        time.sleep(2)
    fail("Proxy VM did not reach RUNNING state.")


def ssh_args(remote_command: str, strict: str = "yes") -> list[str]:
    args = [
        "compute",
        "ssh",
        f"{PROXY_SSH_USER}@{PROXY_VM}",
        "--zone",
        ZONE,
        "--project",
        PROJECT,
        f"--ssh-key-file={SSH_KEY}",
        "--force-key-file-overwrite",
        "--quiet",
    ]
    if os.name == "nt":
        args.append(f"--strict-host-key-checking={strict}")
    else:
        if strict == "yes":
            args.append("--ssh-flag=-o StrictHostKeyChecking=accept-new")
        else:
            args.append("--ssh-flag=-o StrictHostKeyChecking=no")
    args.append(f"--command={remote_command}")
    return args


def run_proxy_ssh(remote_command: str) -> subprocess.CompletedProcess[str]:
    result = run_gcloud(*ssh_args(remote_command, "yes"))
    if result.returncode == 0 or os.name != "nt":
        return result

    details = f"{result.stdout}\n{result.stderr}".lower()
    host_key_problem = any(
        marker in details
        for marker in (
            "host key is not cached",
            "store key in cache",
            "host key verification failed",
        )
    )
    if not host_key_problem:
        return result

    step("Trusting the current proxy VM host key for this ZAF profile...")
    bootstrap = run_gcloud(*ssh_args("echo SSH_OK", "no"))
    if bootstrap.returncode != 0:
        return bootstrap
    return run_gcloud(*ssh_args(remote_command, "yes"))


def proxy_service_healthy() -> bool:
    command = (
        "systemctl is-active --quiet willamette-mitm && "
        f"sudo -n ss -ltn | grep -q ':${{PORT}} '"
    ).replace("${PORT}", str(PROXY_PORT))
    return run_proxy_ssh(command).returncode == 0


def ensure_proxy_service() -> None:
    step("Checking the existing MITM proxy service (safe adoption mode)...")
    if proxy_service_healthy():
        ok(f"Existing MITM proxy service already active and listening on TCP {PROXY_PORT}")
        return

    warn("MITM proxy is not healthy. Restarting it...")
    command = (
        "sudo -n systemctl restart willamette-mitm && "
        "for i in $(seq 1 15); do "
        "systemctl is-active --quiet willamette-mitm && "
        f"sudo -n ss -ltn | grep -q ':{PROXY_PORT} ' && exit 0; "
        "sleep 2; done; "
        "systemctl status willamette-mitm --no-pager -l; "
        f"sudo -n ss -ltnp | grep '{PROXY_PORT}' || true; "
        "journalctl -u willamette-mitm -n 30 --no-pager; exit 1"
    )
    result = run_proxy_ssh(command)
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "").strip()
        fail_with_help(
            "The existing willamette-mitm service did not become healthy.",
            ssh_failure_suggestions(details),
            details,
        )
    ok(f"Existing MITM proxy service active and listening on TCP {PROXY_PORT}")


def proxy_reachable(ip: str) -> bool:
    try:
        with socket.create_connection((ip, PROXY_PORT), timeout=5):
            return True
    except OSError:
        return False


def start_zaf() -> None:
    ensure_auth()
    step("Starting ZAF-Willamette (safe adoption mode)...")
    ensure_existing_infrastructure()
    ensure_firewall()
    ensure_vm_running()
    ensure_proxy_service()

    ip = proxy_ip()
    if not ip:
        fail("Proxy VM has no external IP.")
    if not proxy_reachable(ip):
        fail_with_help(
            f"Proxy TCP {PROXY_PORT} is not reachable from this computer.",
            [
                "If you connected/disconnected a VPN after startup began, rerun deploy start so the firewall uses your current public IP.",
                f"Run {operator_command('doctor')} to verify the VM, firewall and proxy service state.",
                "Confirm your network allows outbound TCP access to the proxy port.",
            ],
        )
    ok(f"Proxy reachable from this computer on TCP {PROXY_PORT}")

    print("\n======================================")
    print(" ZAF-Willamette READY")
    print("======================================")
    print(f"Proxy   : {ip}:{PROXY_PORT}")
    print(f"CMS     : {CMS_SERVICE}")
    print(f"Console : {CONSOLE_SERVICE}")
    print("\nExisting CMS, Firestore, secrets and proxy code were preserved.")


def stop_zaf() -> None:
    ensure_auth()
    status = vm_status()
    if not status:
        fail(f"Proxy VM '{PROXY_VM}' does not exist.")
    if status == "TERMINATED":
        ok("Proxy VM already stopped")
        return

    step("Stopping proxy VM...")
    run_gcloud(
        "compute",
        "instances",
        "stop",
        PROXY_VM,
        "--zone",
        ZONE,
        "--project",
        PROJECT,
        "--quiet",
        check=True,
    )
    ok("Proxy VM stopped. CMS, Firestore and secrets were preserved.")


def status_zaf() -> None:
    ensure_auth()
    cms_url = cloud_run_url(CMS_SERVICE)
    console_url = cloud_run_url(CONSOLE_SERVICE)
    status = vm_status()
    ip = proxy_ip()

    print("\nZAF-Willamette status")
    print(f"{'Project:':12} {PROJECT}")
    print(f"{'Firestore:':12} {'READY' if firestore_exists() else 'MISSING'}")
    print(f"{'CMS:':12} {cms_url or 'MISSING'}")
    print(f"{'Console:':12} {console_url or 'MISSING'}")
    print(f"{'Proxy VM:':12} {status or 'MISSING'}")
    print(f"{'Proxy:':12} {f'{ip}:{PROXY_PORT}' if ip else 'NONE'}")
    mitm = "READY" if status == "RUNNING" and proxy_service_healthy() else "NOT READY"
    print(f"{'MITM:':12} {mitm}")


def doctor_zaf() -> None:
    ensure_auth()
    report = ZAF_HOME / "doctor.txt"
    account = gcloud_text("config", "get-value", "account")
    status = vm_status()
    ip = proxy_ip()
    firewall = gcloud_json(
        "compute",
        "firewall-rules",
        "describe",
        FIREWALL_RULE,
        "--project",
        PROJECT,
    )
    ranges = firewall.get("sourceRanges", []) if isinstance(firewall, dict) else []

    lines = [
        "ZAF-Willamette diagnostic",
        f"Generated: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        "",
        f"Repository: {REPO_ROOT}",
        f"ZAF home: {ZAF_HOME}",
        f"gcloud: {GCLOUD}",
        f"Account: {account}",
        f"Project: {PROJECT}",
        f"Region: {REGION}",
        f"Zone: {ZONE}",
        "",
        f"Firestore: {'READY' if firestore_exists() else 'MISSING'}",
    ]

    for secret in (
        "willamette-admin-username",
        "willamette-admin-password",
        "willamette-app-secret-key",
    ):
        exists = run_gcloud("secrets", "describe", secret, "--project", PROJECT).returncode == 0
        lines.append(f"Secret: {secret} {'EXISTS' if exists else 'MISSING/INACCESSIBLE'}")

    lines.extend(
        [
            f"CMS: {cloud_run_url(CMS_SERVICE) or 'MISSING'}",
            f"Console: {cloud_run_url(CONSOLE_SERVICE) or 'MISSING'}",
            f"Proxy VM: {status or 'MISSING'}",
            f"Proxy IP: {ip or 'NONE'}",
            f"Firewall ranges: {','.join(str(x) for x in ranges) or 'MISSING/INACCESSIBLE'}",
        ]
    )

    if status == "RUNNING":
        result = run_proxy_ssh(
            "echo SSH_OK; whoami; hostname; systemctl is-active willamette-mitm; "
            f"sudo -n ss -ltnp | grep '{PROXY_PORT}' || true"
        )
        output = (result.stdout or result.stderr or "").strip()
        if output:
            lines.extend(["", "Proxy diagnostic:", output])

    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok(f"Diagnostic written to {report}")
    print(report.read_text(encoding="utf-8"), end="")


def usage() -> None:
    print(
        """Usage: deploy <command>

Commands:
  setup     Check/install local deployment prerequisites
  start     Start/adopt the existing ZAF-Willamette environment
  stop      Stop only the proxy VM; preserve CMS/data/secrets
  restart   Stop and start the proxy runtime
  status    Show current deployment status
  doctor    Write a read-only diagnostic report
"""
    )


def main() -> None:
    command = sys.argv[1].lower() if len(sys.argv) > 1 else "help"
    if command == "setup":
        ok("Local deployment prerequisites are ready.")
    elif command == "start":
        start_zaf()
    elif command == "stop":
        stop_zaf()
    elif command == "restart":
        stop_zaf()
        start_zaf()
    elif command == "status":
        status_zaf()
    elif command == "doctor":
        doctor_zaf()
    elif command in {"help", "-h", "--help"}:
        usage()
    else:
        usage()
        raise SystemExit(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        raise SystemExit(130)
    except PermissionError as exc:
        fail_with_help(
            "A local file or directory could not be accessed.",
            [
                f"Check permissions under {ZAF_HOME}.",
                f"Then retry: {operator_command('start')}",
            ],
            str(exc),
        )
    except FileNotFoundError as exc:
        fail_with_help(
            "A required local command or file was not found.",
            [
                f"Run {operator_command('doctor')} if gcloud is installed.",
                "Verify the repository checkout is complete and Google Cloud CLI is installed.",
            ],
            str(exc),
        )