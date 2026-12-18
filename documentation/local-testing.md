# Local testing environment

The local test stack is separate from the default development Compose project.
It binds only to loopback, has its own named volumes, and uses generated passwords.
Docker's built-in Kubernetes is not needed for automated tests or OIDC validation.

## Installed tooling on this checkout

Docker Desktop (`/Applications/Docker.app` on macOS) is installed separately. Everything
else is installed into the checkout, ignored by Git, from the pinned versions and
checksums in [`scripts/tools.lock`](../scripts/tools.lock):

```sh
bash scripts/install-tools.sh --with-deps   # tools, backend/.venv, npm ci, Playwright Chromium
bash scripts/install-tools.sh --check       # compare what is installed with the lock; changes nothing
```

| Tool | Version | Location |
|---|---|---|
| Python (python-build-standalone) | 3.13.18 | `.tools/runtime/` |
| Node | 24.24.0 | `.tools/node/` |
| kubectl (with Kustomize 5.8.1) | 1.37.2 | `.tools/kubectl/bin/` |
| Helm | 4.3.2 | `.tools/helm/bin/` |
| age | 1.3.2 | `.tools/age/bin/` |
| PostgreSQL client | 17 | `.tools/postgres-client/bin/`, linked from Homebrew `postgresql@17` on macOS or the system package on Linux |

The versions are exact on purpose. GitOps rendering and the Helm runtime refuse any
Helm, kubectl or Kustomize other than the pinned one, and age 1.4 generates
post-quantum recipients by default, which the platform backup does not accept.
`backend/tests/test_tools_lock.py` fails if the lock and the backend's pins differ.
Backend development dependencies and Playwright live in `backend/.venv/`, Playwright
Chromium in `.tools/playwright-browsers/`, and frontend dependencies in
`frontend/node_modules/`.

From the repository root, use Bash (not zsh: `dev-env.sh` relies on `BASH_SOURCE`)
and activate the project tools:

```sh
source scripts/dev-env.sh
python scripts/configure-local.py
bash scripts/test-services.sh up -d --wait
bash scripts/test-services.sh ps
```

`configure-local.py` creates `.env.test-services`, `backend/.env`, and
`frontend/.env.local` with private file permissions, preserving existing files.
These files are ignored by Git. Keep `backend/.env` and its encryption key when
retaining application data; generating a different key cannot decrypt old data.
To recreate the setup on another machine, install Docker and run
`bash scripts/install-tools.sh --with-deps`; see [setup on a new machine](setup-on-new-machine-requirements.md)
for what else to carry over. (On the earlier Intel Mac the cryptography wheel had to
be selected with `pip install --only-binary=cryptography -e './backend[dev,browser]'`;
the Apple Silicon setup on December 18, 2026 needed no such step.)

| Service | Host address | Purpose |
|---|---|---|
| PostgreSQL 17 | `127.0.0.1:55432` | Separate `kplatform` application and `kplatform_test` test databases |
| Redis 7 | `127.0.0.1:56379` | Application DB 0; automated tests DB 15 |
| Keycloak | `http://localhost:18080` | Local identity provider; realm `kplatform` |

The service limits total approximately 1.6 GiB. On an 8 GiB Mac, keep Docker's
Kubernetes disabled and avoid running local multi-node clusters during builds.

## Automated checks

```sh
source scripts/dev-env.sh
bash scripts/checks.sh
```

This starts the test services and runs backend tests/Ruff/Mypy and frontend
type checking/ESLint/Vitest/build. On macOS the frontend checks default to the
Linux Docker image because the host Turbopack worker hit a socket permission
error; host type checking, lint and tests still work. To use the native frontend
build explicitly, set `KPLATFORM_FRONTEND_CHECKS=native` before running the script.
Backend tests deliberately recreate the test
database schema; the check script explicitly selects `kplatform_test`.
Never point them at a development or production database.

For individual backend tests:

```sh
source scripts/dev-env.sh
cd backend
DATABASE_URL="$TEST_DATABASE_URL" REDIS_URL="$TEST_REDIS_URL" python -m pytest tests/test_identity.py
```

An optional Linux frontend check image runs the same checks and production build
without using macOS native dependencies. Its context excludes local environment
files and installed dependencies:

```sh
docker build -f infrastructure/containers/frontend-checks.Dockerfile -t kplatform-frontend-checks frontend
```

On Docker Desktop, this image can also serve the verified UI against the host API:

```sh
docker run --rm --name kplatform-test-ui --memory=512m -p 127.0.0.1:3000:3000 kplatform-frontend-checks
```

Its build-time backend URL defaults to `http://host.docker.internal:8000` and can
be overridden with `--build-arg BACKEND_URL=...`. Do not run a native frontend on
port 3000 at the same time.

## Run the application with real OIDC

Start the services, activate the tools, and use separate terminals for:

```sh
# API
cd backend
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Worker (another terminal, with scripts/dev-env.sh sourced)
cd backend
celery -A app.orchestration.celery_app worker --pool=threads --concurrency=2 --loglevel=INFO

# Scheduler (another terminal)
cd backend
celery -A app.orchestration.celery_app beat --loglevel=INFO --schedule ../.tools/celerybeat-schedule

# UI (another terminal)
cd frontend
npm run dev
```

Open `http://localhost:3000` (use `localhost` consistently, matching the OIDC
redirect and cookie origin). The public PKCE client is `kubernetes-platform-web`;
access tokens have the separate audience `kubernetes-platform-api`.

Imported realm users are `platform-admin`, `operator`, and `viewer`. Their shared
test-only password is `KPLATFORM_TEST_USER_PASSWORD` in `.env.test-services`.
Keycloak's management console uses `admin` and the separate
`KPLATFORM_KEYCLOAK_ADMIN_PASSWORD`. View passwords locally; do not paste them into
issues or commit them. `sslRequired=none` is restricted to this loopback development
realm and is not a production identity-provider configuration.

The generated backend configuration bootstraps only the fixed `platform-admin`
subject on its first login. Remove `OIDC_BOOTSTRAP_SUBJECT` after initial setup.
Other users must sign in once, then receive explicit memberships through the
administration UI. Their Keycloak usernames/claims do not automatically grant
application roles. See [enterprise administration](enterprise-administration.md).

The realm is imported only if absent. Changing its JSON does not overwrite an
existing realm. Named volumes retain test data across service restarts.

With the API and UI running, execute the real browser check:

```sh
source scripts/dev-env.sh
python scripts/check-oidc.py
```

This signs in all three fixture users, runs the real worker self-check, grants the local operator/viewer their
documented memberships, verifies cookie flags and role boundaries, creates/deletes
one disposable operator credential, and signs the administrator out through the
UI. It also checks visible actions on machines and clusters, search results, direct
navigation to the deployment form, and automatic provider discovery. The discovery
check uses isolated browser fixtures. No live infrastructure actions run.

## Stop services

```sh
bash scripts/test-services.sh stop
```

Use `logs --tail=100` or `ps` with the same script for diagnostics. Do not delete
volumes unless you intend to discard the application and identity-provider data.

## Verified on 2026-11-11

On this Intel Mac running macOS 14.8.9:

- Docker Desktop 4.99.0, Docker Engine 29.9.3, Compose 5.7.0; all three test
  services healthy. Docker reports approximately 4 GiB of VM memory.
- Python 3.13.18, official Node 24.22.2, npm 11.19.1, Playwright 1.65.0 and
  downloaded Chromium; backend dependency consistency checked with `pip check`.
- Backend: **305 tests passed**, including 35 dedicated identity/authorization
  cases; Ruff lint/format and Mypy passed. One upstream Starlette/httpx
  deprecation warning remains.
- Frontend: type checking, ESLint, **27 tests**, and the production build passed
  in the Node 24 Linux check image. Native type checking/lint/tests also passed;
  native production build encountered the Turbopack worker socket restriction
  described above.
- Live Keycloak browser check passed for platform administrator, viewer and
  operator logins, cookie flags, credential permissions/UI visibility, and UI
  logout/session revocation. The real API/Redis/Celery operation self-check passed.
- The API's CLI dependency check reports PostgreSQL, Redis, worker and credential
  encryption as healthy; the scheduler runs recovery and health-probe tasks.

These are local development checks, not production certification or live cloud,
hypervisor, SSH installer, or managed-cluster integration validation.

### Real firewalld policy check

Run `bash scripts/check-firewall.sh` to build a cached Fedora 45 test image and
exercise the actual firewalld D-Bus API in a disposable container. The container
gets `NET_ADMIN` and `NET_RAW` in its own network namespace; it has no host network
or Docker socket access. A service-status wrapper adapts the check for a container
without systemd; firewalld, its client and packet-filter configuration are real.
The test covers creation, a second run without reload, changing allowed peers,
preserving an existing bridge binding and runtime-only port, and owned-policy
removal. It does not replace live VM/Calico/DNS testing. The stateful regression
suite is `backend/tests/test_firewall_policies.py` (use the isolated test DB).


## Local notification and observability recovery tests

The optional `notifications` Compose profile adds Mailpit with loopback-only SMTP
on 11025 and inbox at <http://localhost:18025>. Start it with
`bash scripts/test-services.sh --profile notifications up -d mailpit`. Native
API/worker settings must opt into development-only plaintext loopback SMTP and
allow `127.0.0.1/32`; production rejects that test mode. The retained local email
destination is paused and can send an explicit test message. No public SMTP relay
is configured. See [notifications](external-notifications.md).

Recovery requires age/kubectl, a private off-source repository shared by API and
worker, and a separately held recovery identity. Private drill artifacts are under
ignored `.tools/observability-validation/`; never publish the identity, kubeconfigs,
staging data or Secret-bearing fixture manifests. The encrypted proof archive is
retained. The disposable recovery Kind cluster was removed after app verification;
the original Fedora cluster remains. See [drill results and timing limits](observability-recovery-plan.md).
