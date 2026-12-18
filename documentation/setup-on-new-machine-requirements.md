# Setting up on a new machine: environment, process and rules

This is for whoever picks up the project on a new machine (a person or an AI coding agent). It
lists what to read first, how the local stack and tests run, and the order work is done and
rolled out in. It records working practice that is not written anywhere else. For current
progress, [`STATUS.md`](STATUS.md) is the source of truth, not this file.

---

## 1. Read first, in this order

| # | File | Why |
|---|---|---|
| 1 | [`../AGENTS.md`](../AGENTS.md) (loaded by `CLAUDE.md`) | Product goal, architecture, design choices that must not be replaced, non-negotiable rules, check commands |
| 2 | [`STATUS.md`](STATUS.md) | What is done, what is in progress, the local stack, explicit holds |
| 3 | [`phase-3-completion-plan.md`](phase-3-completion-plan.md) | The active phase: 12 steps, each with a "Completed <date>:" paragraph once done |
| 4 | [`phase-3-acceptance-checklist.md`](phase-3-acceptance-checklist.md) | The 48 criteria, per-step evidence, drill results, follow-ups |
| 5 | [`phases-1-8-loose-ends.md`](phases-1-8-loose-ends.md) | Everything still open, across all phases |
| 6 | [`local-testing.md`](local-testing.md) | Tooling, test services, running the app with real OIDC (Keycloak) |
| 7 | [`architecture.md`](architecture.md), [`api.md`](api.md), [`configuration.md`](configuration.md) | Module contracts, endpoints, settings |
| 8 | [`../frontend/AGENTS.md`](../frontend/AGENTS.md) | Required before editing `frontend/`; also consult `frontend/node_modules/next/dist/docs/` (Next.js 16) |

Read as needed:
- **Infrastructure work (Phase 3):** [`machine-inspection.md`](machine-inspection.md) (the published inspection rules; a test keeps it in step with `facts.py`), [`local-docker.md`](local-docker.md) (Local Docker host requirements, restart checks and failure codes), [`cluster-integrations.md`](cluster-integrations.md), [`fedora.md`](fedora.md), [`../automation/README.md`](../automation/README.md).
- **Earlier phases, for precedent:** [`phase-2-closure.md`](phase-2-closure.md), [`phase-2-completion-plan.md`](phase-2-completion-plan.md), [`phase-1-closure.md`](phase-1-closure.md).
- **Readiness and remaining work:** [`production-readiness-review.md`](production-readiness-review.md), [`phase-8-remaining.md`](phase-8-remaining.md).
- **History only:** [`handoffs/2026-11-to-12.md`](handoffs/2026-11-to-12.md). Never treat it as current authorization.

---

## 2. Moving to a new machine

Git does not carry these. Recreate them or copy them privately; never commit them.

| Item | Contents | On the new machine |
|---|---|---|
| `.env.test-services` | Test DB, Keycloak admin and test-user passwords | Generate with `python scripts/configure-local.py` (never overwrites), or copy it privately |
| `backend/.env` | Live `DATABASE_URL` (database `kplatform` on 127.0.0.1:55432), Redis, `SECRET_ENCRYPTION_KEYS`, OIDC, backup and observability settings | **Copy it privately to use the existing live data.** Stored credentials can only be decrypted with the same `SECRET_ENCRYPTION_KEYS`. |
| `.tools/` | Local tooling (node, git, helm, kubectl, postgres client, age, Playwright browsers), live drill scripts (`.tools/phase3-live/`), the Help browser check (`.tools/help-page-validation/browser.py`), the process ID file, logs | Reinstall the tooling with `bash scripts/install-tools.sh --with-deps` (pinned versions and checksums in `scripts/tools.lock`; see [`local-testing.md`](local-testing.md)). Copy `phase3-live/`, `help-page-validation/` and `notifications-validation/` if you want to keep the drills and checks. |
| Docker volumes | PostgreSQL (`kplatform` and `kplatform_test`), Redis, Keycloak realm | Copying the live data needs a database dump and restore; the test database can start empty |
| `documentation/sales-pitch.txt` | Private, excluded in `.git/info/exclude` | Copy only if wanted; never commit |

Machine-specific values: `dev-env.sh` adds `/Applications/Docker.app/...` to the path and, on macOS,
sets `KPLATFORM_FRONTEND_CHECKS=docker`, so frontend checks run in a container. On Linux the default
is `native` (`npm` on the host).

The live hosts are reached over SSH from the API and worker: **worker1** (worker) and **tsnode1**
(control plane), nodes of the platform-managed cluster **`test-cluster`**. The new machine must reach
them on port 22. Their host keys are pinned in the database, so a copied database keeps trusting them.

### What the move took (December 18, 2026, Intel Mac → Apple Silicon Mac)

The private files came over as a migration bundle (`env/`, `database/kplatform-live.dump`, `tools/`,
private documentation and Claude's memory notes) with its own `RESTORE.md`. In order:

1. **Clone** the repository and `git checkout claude`. If the bundle is unpacked inside the checkout,
   add its folder to `.git/info/exclude` first so none of its secrets can be committed; delete it
   once the restore is verified.
2. **Put the private files in place:** `backend/.env`, `.env.test-services` and `frontend/.env.local`
   (then `chmod 600`), `.tools/`, `documentation/sales-pitch.txt` and `documentation/tutorial-videos/`.
   Add `documentation/sales-pitch.txt` to `.git/info/exclude`.
3. **Fix absolute paths.** `backend/.env` names the old checkout in `BACKUP_DIRECTORY`,
   `BACKUP_IDENTITY_FILE`, `RECOVERY_KEY_DIRECTORY`, `OBSERVABILITY_DIRECTORY` and
   `OBSERVABILITY_IDENTITY_FILE`; change only the leading folder, never `SECRET_ENCRYPTION_KEYS`.
   Some drill scripts also hard-code the old checkout and the old user's `~/.docker/bin/kubectl`
   (`.tools/fedora-recovery-drill/setup.py`, `.tools/observability/*.py`,
   `.tools/loki-validation/fixture.py`); find them with `grep -rlI <old path> .tools`. The JSON run
   records under `.tools/` also mention the old paths; leave them, they are history.
4. **Docker.** Start Docker Desktop. Its command-line tools are not on a zsh PATH by default; with
   `/Applications/Docker.app/Contents/Resources/bin` missing from PATH, `docker build` fails with
   "docker-credential-desktop: executable file not found". `scripts/dev-env.sh` adds it.
5. **Services:** `bash scripts/test-services.sh --profile notifications up -d --wait`. The
   `notifications` profile adds Mailpit, which the live configuration uses
   (`NOTIFICATION_ALLOW_TEST_SMTP`).
6. **Restore the live database** into the fresh PostgreSQL container:
   `docker exec -i kplatform-test-postgres-1 pg_restore -U kplatform -d kplatform --clean --if-exists --no-owner < kplatform-live.dump`.
   Check `select version_num from alembic_version` (it must match the code's head; do not run
   `alembic upgrade` on a restore), and that no operation is in an active state before starting the
   worker, which would otherwise resume it.
7. **Tooling:** `bash scripts/install-tools.sh --with-deps` (Homebrew must be present on macOS for
   the PostgreSQL 17 client). The old machine's `.tools` binaries were Intel builds and are not
   reused. The exact versions matter: GitOps rendering and the Helm runtime accept only Helm 4.3.2 and
   kubectl 1.37.2, and age must stay on 1.3.x (see `scripts/tools.lock`). With other versions the
   backend suite fails 8 tests (GitOps rendering and the backup recovery drill).
8. **Use bash for `dev-env.sh`.** It relies on `BASH_SOURCE`; sourced from zsh (the macOS default
   shell) it silently leaves PATH unchanged. Use `bash -c 'source scripts/dev-env.sh && …'`.
9. **Rebuild the UI image** and start it (section 3). Its build also runs the frontend checks.
10. **Start the API, worker and beat** (section 3). Rename the copied `.tools/command-recovery/*.log`
    first if you want fresh logs, and write the new process IDs to
    `.tools/notifications-validation/local-pids.json` and `STATUS.md`.
11. **Check:** readiness returns 200, sign in at `http://localhost:3000`, stored credentials decrypt
    (unseal each credential with the app's secret store; print only success and length), and
    worker1 and tsnode1 become reachable. On the first monitor cycles both showed unreachable and
    even ping failed with "No route to host" while the new machine's network settled; they turned
    reachable within a minute without any change.
12. **Allow the browsers into the Documents folder.** The checkout (and so
    `.tools/playwright-browsers`) is under `~/Documents`, which macOS protects. Until
    `chrome-headless-shell` was given access, every browser check failed with
    `TargetClosedError: Target page, context or browser has been closed` (no console error, no crash
    event). Grant it when macOS asks, or in System Settings → Privacy & Security → Files and Folders,
    or keep the checkout outside Documents.
13. **Claude's memory notes** (optional): copy them to
    `~/.claude/projects/<folder key of the directory Claude Code starts in>/memory/`.
14. **Pushing** needs GitHub credentials on the new machine (for example `brew install gh`,
    `gh auth login`, `gh auth setup-git`).
15. **Run the full backend suite** once to confirm the machine (section 4).

---

## 3. Local stack

All processes run from `backend/` on the host, with `scripts/dev-env.sh` sourced.

| Role | Command | Log |
|---|---|---|
| API (:8000) | `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 10` | `.tools/command-recovery/api.log` |
| Worker | `python -m celery -A app.orchestration.celery_app worker --pool=threads --concurrency=2 --loglevel=INFO` | `.tools/command-recovery/worker.log` |
| Scheduler (beat) | `python -m celery -A app.orchestration.celery_app beat --loglevel=INFO --schedule ../.tools/celerybeat-schedule` | `.tools/command-recovery/beat.log` |
| UI (:3000) | Container `kplatform-test-ui`, built from `infrastructure/containers/frontend-checks.Dockerfile` | `docker logs kplatform-test-ui` |
| Data | PostgreSQL :55432 (live `kplatform`, tests `kplatform_test`), Redis :56379, Keycloak; via `scripts/test-services.sh up -d --wait` | |

- **Start the live processes with `env -u DATABASE_URL -u TEST_DATABASE_URL -u KPLATFORM_ROOT`,
  under `nohup`.** `dev-env.sh` exports test variables that would otherwise point the live API at
  the test database. Without them, the app reads `backend/.env`.
- Record the process IDs in `.tools/notifications-validation/local-pids.json` as
  `{"api": …, "worker": …, "scheduler": …}`.
- Readiness check: `curl http://127.0.0.1:8000/api/v1/health/ready` returns 200.
- Sign in through Keycloak as `platform-admin`, `operator` or `viewer`, at
  `http://localhost:3000` (`localhost`, not `127.0.0.1`).

**UI swap.** Build with a tag per step, then replace the container:

```sh
docker build -f infrastructure/containers/frontend-checks.Dockerfile -t kplatform-test-ui:<phase-step> frontend
docker rm -f kplatform-test-ui
docker run -d --name kplatform-test-ui --restart unless-stopped --memory=512m \
  -p 127.0.0.1:3000:3000 -e BACKEND_URL=http://host.docker.internal:8000 \
  kplatform-test-ui:<phase-step> npm start -- --hostname 0.0.0.0
```

The build also runs the frontend typecheck, lint, tests and build.

---

## 4. Tests

### Rules
- **Tests run only against `kplatform_test`.** Source `scripts/dev-env.sh` first; it sets
  `TEST_DATABASE_URL` (and `TEST_REDIS_URL`, Redis DB 15). Tests recreate and truncate tables.
- **One pytest run at a time.** The test database is shared. Before starting, check with
  `pgrep -f "bin/pytest"`, and never run a second pytest, even a single file, while a full-suite run
  is in progress.
- **Report only checks actually run and observed**, with their counts.

### Commands
Backend, from `backend/`:

```sh
source ../scripts/dev-env.sh
ruff check app tests
ruff format --check app tests
mypy app
pytest -p no:cacheprovider -q            # full suite, about 1,700 tests: 32 to 40 minutes on the Intel Mac, about 7 on Apple Silicon
pytest -q tests/test_phase3_discovery.py # one file while developing
```

Frontend, from `frontend/`: `npm run typecheck`, `npm run lint`, `npm test` (Vitest),
`npm run build`. On macOS these run inside the UI image build. All of it at once: `scripts/checks.sh`.

Browser checks, against the running :3000 UI and :8000 API (from the repository root, with
`dev-env.sh` sourced):
- `python scripts/check-phase3-<area>.py`: per-step Phase 3 checks (`machines`, `credentials`,
  `inspection`, `detect`, `connectivity`, `discovery`). Each signs in the three Keycloak roles.
  `check-phase3-detect.py` runs `detect.sh` in 14 OS containers and proves it read-only.
- `python .tools/help-page-validation/browser.py`: the in-app Help.
- `python scripts/check-phase1-ui.py`: Phase 1 UI regression.
- `python scripts/check-oidc.py`: sign-in, roles and cookies.

### Querying the live database
Read-only, from `backend/`:
`env -u DATABASE_URL -u TEST_DATABASE_URL .venv/bin/python -c "…"` with
`app.db.session.get_session_factory()`. Confirm `session.get_bind().url.database` is `kplatform`
before trusting the result.

---

## 5. The flow of a step

1. **Authorization.** Begin only a step that has been explicitly authorized, and never the next one
   on your own. Read the step in the completion plan and its criteria in the checklist.
2. **Build.** Change the code; add tests (`backend/tests/test_phase3_<area>.py`,
   `frontend/tests/<area>.test.ts`); update the browser check. Where a migration is needed, add it
   under `backend/migrations/` and update the head in `AGENTS.md` and `STATUS.md`.
3. **Focused tests.** Run the new and affected test files, plus lint, format and mypy.
4. **Full suite.** Run the full backend suite once (the rules in section 4 apply: no other pytest during it).
5. **Roll out.** Ask before rolling out to the live stack, offering "Roll out now" or later. Then:
   1. **Idle check:** no operations in an active state on the live database (`Operation.status` in
      `ACTIVE_STATUSES`, from `app.orchestration.models`). If something is running, wait.
   2. **Migration**, if any: `alembic upgrade head` against the live database, only with explicit
      approval.
   3. **Restart the API** (standing approval after an idle check) and **the worker** (ask first). Ask
      before touching beat; restart it only when its code changed. Update `local-pids.json` and
      check readiness.
   4. **UI swap** (standing approval once the full backend suite has passed): build the new image,
      replace the container, then run the Help check and `check-phase1-ui.py`, plus the step's
      own browser check.
6. **Live drill.** Only when explicitly authorized, and only after the rollout, so it exercises the
   deployed code. Drills are Level 1: bounded, real API calls with real Keycloak sign-ins, on
   worker1 and tsnode1 or in a disposable organization, with the database only read. The driver
   lives at `.tools/phase3-live/level1_step<N>.py`, run from `backend/` with `dev-env.sh` sourced;
   it writes `level1_step<N>.json`, and its output goes to `level1_step<N>-output.txt`. Each drill
   cleans up after itself and confirms the Default organization's records are unchanged. A drill
   finding is fixed, tested, redeployed and re-drilled.
7. **Records.** Add a "Completed <date>:" paragraph under the step in the completion plan. Check the
   criteria and add evidence in the checklist. Update `STATUS.md` (counts, the local stack, process
   IDs), the area docs, and `phases-1-8-loose-ends.md`. Regenerate Help only with
   `python scripts/generate-help-guide.py`, never by editing `guide.json`.
8. **Commit and push** only when asked: to branch `claude`, staging explicit paths (never `git add -A`).
   End the message with
   `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

---

## 6. Standing rules

- **Never commit** `.env` files, keys or credentials, or `documentation/sales-pitch.txt`. Never print
  or reuse the values in `.env.test-services` or `backend/.env`, and never print SSH keys.
- **No live drills, migrations, worker or beat restarts without approval.** Keep the backup schedules
  paused (see the holds in `STATUS.md`).
- **Docker:** touch only `kplatform-*` containers, never those of other projects.
- **Blockers:** when a big problem is in the way, ask for a decision instead of working around it.
- **Honesty:** never simulate success or show sample data as live; mark preview and planned work
  as such (`AGENTS.md`, section 4).
