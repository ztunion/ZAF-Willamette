# ZAF-Willamette deployment helper

Copyright © 2026 ZTUnion LLC. All rights reserved.

This helper provides one cross-platform operator interface for the existing
ZAF-Willamette development deployment in the `santiam` Google Cloud project.
Both macOS/Linux and Windows wrappers execute the same `deploy.py` engine using
the Python interpreter already used by Google Cloud CLI.

The helper is intentionally **safe-adoption tooling**. Routine operations
preserve the existing Firestore database, Secret Manager secrets, Cloud Run
services, proxy installation, and IAM configuration.

It does not yet provision a complete deployment in an empty Google Cloud
project. Privileged first-time infrastructure bootstrap remains a separate
administrator operation.

## Commands

```text
deploy start
deploy stop
deploy restart
deploy status
deploy doctor
```

On macOS/Linux use `./deploy`. On Windows use `deploy` or `deploy.cmd`.

## Bootstrap runtime

The preflight itself needs a shell runtime before it can inspect or install
anything. On macOS, `/bin/bash` is the bootstrap runtime.

For the **first run**, the most defensive command is:

```bash
/bin/bash ./deploy start
```

This works even if the Git executable bit was lost during download/copy. The
script verifies Bash before checking the rest of the deployment prerequisites.

If `./deploy start` reports permission denied, use the command above or run:

```bash
chmod +x ./deploy
./deploy start
```

The Python deployment engine is not required before this bootstrap step. After
Google Cloud CLI is available, the helper uses gcloud's Python runtime when
possible, with system Python 3 as a fallback.

## Prerequisite preflight

On macOS/Linux, every operational command runs a local preflight first.
You can run it separately with:

```bash
./deploy setup
```

The preflight lists the local deployment requirements before making changes:

```text
ZAF deployment prerequisites
----------------------------
[OK]      Operating system: macOS
[OK]      SSH
[OK]      Git
[MISSING] Google Cloud CLI (required)
[OK]      Homebrew (installer helper)

Install the missing required deployment component (Google Cloud CLI) now? [Y/n]
```

Required local components are Google Cloud CLI, an SSH client, and a usable
Python runtime. Git is needed to clone/update the repository. Homebrew is
optional and is used only as an installer helper on macOS.

If gcloud is missing and Homebrew exists, the helper asks before running:

```bash
brew update && brew install --cask gcloud-cli
```

If Homebrew is also missing, the helper separately asks whether to launch the
official Homebrew installer. Nothing is installed without an explicit yes.

After installation, the preflight reruns its checks and startup continues.

## macOS quick start

```bash
git clone https://github.com/ztunion/ZAF.git
cd ZAF
git checkout feature/reorganize-willamette
./deploy start
```

If `gcloud --version` is not available and Homebrew is installed:

```bash
brew update && brew install --cask gcloud-cli
```

The first run creates isolated operator state under `~/.zaf`:

```text
~/.zaf/
├── config.json
├── gcloud/
├── ssh/
└── deploy.log
```

If the ZAF-specific Google Cloud session is not authenticated, browser sign-in
opens automatically. The operator uses their own Google account; no GCP user
account is hard-coded in the repository.

## Current environment

| Setting | Value |
|---|---|
| Project | `santiam` |
| Region | `northamerica-northeast1` |
| Zone | `northamerica-northeast1-a` |
| CMS Cloud Run service | `willamette-cms-grpc` |
| CMS Console Cloud Run service | `ztu-cms-webpage` |
| Proxy VM | `willamette-dev-vm` |
| Proxy Linux SSH user | `nischal` |
| Proxy port | `18080` |
| Firewall rule | `allow-willamette-mitm-18080` |

The proxy VM currently uses a dynamic external IP. Use `./deploy status` (or
`deploy status` on Windows) for the current endpoint rather than saving an old
address in client configuration.

## What `start` does

`start`:

1. Uses an isolated gcloud profile under `~/.zaf/gcloud` (or `%USERPROFILE%\.zaf\gcloud`).
2. Opens Google browser sign-in when required.
3. Verifies the existing Firestore database.
4. Verifies the CMS and CMS Console Cloud Run services.
5. Verifies the existing proxy VM.
6. Adds the operator's current public `/32` address to the existing proxy
   firewall allowlist when the account has permission.
7. Starts the proxy VM if it is stopped.
8. Checks `willamette-mitm.service` and TCP `18080`.
9. Restarts the proxy only when it is unhealthy.
10. Verifies the proxy port is reachable before reporting `READY`.

Normal startup does not recreate IAM, Cloud Run, Firestore, or secrets.

## What `stop` does

`stop` stops only `willamette-dev-vm`. It preserves Firestore metadata, Secret
Manager secrets, Cloud Run services, IAM, and network configuration.

## Diagnostics

```bash
./deploy status
./deploy doctor
```

`doctor` is read-only and writes `~/.zaf/doctor.txt`. Secret values are never
included.

## Security notes

- Do not commit provider keys, CMS passwords, private SSH keys, or generated
  files under `~/.zaf`.
- Real provider credentials remain in Google Secret Manager.
- Keep the proxy firewall restricted to approved tester addresses.
- Salesforce/provider-specific request handling belongs in the proxy
  application layer, not deployment configuration.

## Known limitation

The current helper operates the existing development environment. A future
administrator bootstrap command should provision IAM, Secret Manager, Cloud
Run, Firestore, VM, and network resources for a completely new project.

## Common errors

The helper prints a short **What to do** section for common Google Cloud,
IAM, SSH, firewall, network, and authentication failures. Prefer following
that guidance instead of granting broad permissions.

### macOS: `deploy: command not found`

Run the repository script with `./`:

```bash
./deploy start
```

### macOS: `permission denied: ./deploy`

The executable bit may have been lost in the checkout:

```bash
chmod +x ./deploy
./deploy start
```

### `gcloud` not found

If Homebrew is installed:

```bash
brew update && brew install --cask gcloud-cli
```

Otherwise install Google Cloud CLI from:

```text
https://cloud.google.com/sdk/docs/install
```

Open a new Terminal/Command Prompt after installation if the command is still
not found.

### Google sign-in or expired credentials

`deploy start` normally opens browser login automatically. If that fails,
the error output prints the platform-specific command for signing into the
isolated ZAF gcloud profile.

### 403 / permission denied

The helper identifies common cases such as firewall updates, VM startup, and
Compute Engine SSH. Ask the GCP administrator for the **specific missing
permission shown in the error** rather than granting a broad role.

### Proxy cannot be reached

If a VPN or network change caused your public IP to change, rerun
`./deploy start` (or `deploy start` on Windows). Use `deploy doctor` for
a shareable diagnostic when the problem remains.


### Windows prerequisite install

`deploy setup` and `deploy start` also run a prerequisite check on Windows.
If Google Cloud CLI is missing, the helper asks before downloading and
launching Google's official signed installer. The installer normally includes
the required Python runtime. After installation, the helper rechecks the local
environment before continuing.

Nothing is installed unless the operator answers yes.
