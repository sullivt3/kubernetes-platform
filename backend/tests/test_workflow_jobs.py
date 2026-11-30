"""CronJob snapshots, actual executor checkpoints and at-most-once Job recovery."""

import copy
import json
import uuid

import pytest
import yaml

from app.core.errors import ValidationFailedError
from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows import jobs
from app.modules.custom_workflows.inputs import parse_document
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from tests.test_advanced_automation import env, workflow_base  # noqa: F401
from tests.test_identity import identity  # noqa: F401

SOURCE = "/apis/batch/v1/namespaces/default/cronjobs/smoke"
COLLECTION = "/apis/batch/v1/namespaces/default/jobs"
PRIVATE = "TEST_ONLY_CRONJOB_TEMPLATE_VALUE"


@pytest.fixture
def jobenv(env, monkeypatch):
    store = env[2]
    store.put(
        {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "metadata": {"name": "smoke", "namespace": "default"},
            "spec": {
                "schedule": "0 0 * * *",
                "suspend": True,
                "concurrencyPolicy": "Forbid",
                "jobTemplate": {
                    "metadata": {"labels": {"test": "smoke"}},
                    "spec": {
                        "template": {
                            "metadata": {"labels": {"test": "smoke"}},
                            "spec": {
                                "restartPolicy": "Never",
                                "containers": [
                                    {
                                        "name": "test",
                                        "image": "example.invalid/smoke:1",
                                        "env": [{"name": "PRIVATE", "value": PRIVATE}],
                                    }
                                ],
                            },
                        }
                    },
                },
            },
        }
    )
    original = store.request
    store.job_writes = 0
    store.job_pending = False
    store.job_failed = False
    store.lose_job_response = False
    store.job_admission = False

    def request(method, path, **kwargs):
        if method == "POST" and path == COLLECTION:
            body = kwargs.get("body")
            value = json.loads(body) if isinstance(body, bytes) else copy.deepcopy(body)
            if store.path_for(value) in store.objects:
                return store._err(409, "occupied")
            value["metadata"]["uid"] = "job-" + uuid.uuid4().hex
            spec = value["spec"]
            both_missing = "parallelism" not in spec and "completions" not in spec
            spec.setdefault("parallelism", 1)
            if both_missing:
                spec["completions"] = 1
            spec.setdefault("backoffLimit", 6)
            spec.setdefault("completionMode", "NonIndexed")
            spec.setdefault("suspend", False)
            spec.setdefault("manualSelector", False)
            uid = value["metadata"]["uid"]
            spec["selector"] = {"matchLabels": {"batch.kubernetes.io/controller-uid": uid}}
            labels = spec["template"].setdefault("metadata", {}).setdefault("labels", {})
            for key in jobs.UID_LABELS:
                labels[key] = uid
            for key in jobs.NAME_LABELS:
                labels[key] = value["metadata"]["name"]
            if store.job_admission:
                spec["template"]["spec"]["containers"][0]["image"] = "example.invalid/unreviewed:2"
            if (kwargs.get("params") or {}).get("dryRun") == "All":
                return store._ok(value)
            store.job_writes += 1
            value["status"] = (
                {}
                if store.job_pending
                else {"conditions": [{"type": "Failed" if store.job_failed else "Complete", "status": "True"}]}
            )
            created = store.put(value)
            if store.lose_job_response:
                store.lose_job_response = False
                raise OSError("Simulated lost create response")
            return store._ok(created, 201)
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", request)
    return env


def document(**changes):
    return {
        "steps": [
            {
                "id": "smoke",
                "action": "resource.run_job",
                "kind": "CronJob",
                "name": "smoke",
                "timeout_seconds": 1,
                **changes,
            }
        ]
    }


def create(env, doc=None):
    response = env[0].post(
        workflow_base(env), json={"name": "job-check", "document": yaml.safe_dump(doc or document())}
    )
    assert response.status_code == 201, response.text
    return workflow_base(env) + "/" + response.json()["id"]


def review(env, path, body=None):
    response = env[0].post(path + "/review", json=body) if body else env[0].post(path + "/review")
    assert response.status_code == 200, response.text
    return response.json()


def run(env, path, reviewed):
    response = env[0].post(path + "/run", json={"review_id": reviewed["id"], "confirm": "job-check"})
    assert response.status_code == 202, response.text
    return env[0].get("/api/v1/operations/" + response.json()["id"]).json()


def retry(env, result):
    response = env[0].post("/api/v1/operations/" + result["id"] + "/retry")
    assert response.status_code == 202, response.text
    return env[0].get("/api/v1/operations/" + result["id"]).json()


def live_jobs(env):
    return [o for p, o in env[2].objects.items() if p.startswith(COLLECTION + "/")]


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "Job"},
        {"kind": "Deployment"},
        {"replicas": 1},
        {"container": "test"},
        {"image": "app:1"},
        {"revision": 1},
        {"timeout_seconds": 0},
        {"timeout_seconds": True},
        {"timeout_seconds": 601},
    ],
)
def test_run_job_parameters_are_narrow(changes):
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(document(**changes)))


def test_adding_cronjob_kind_does_not_enable_noop_readiness_waits():
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(document(action="resource.wait")))


def test_review_dry_run_is_private_and_job_template_is_pinned(jobenv):
    env = jobenv
    before = copy.deepcopy(env[2].objects[SOURCE])
    path = create(env)
    reviewed = review(env, path)
    assert env[2].job_writes == 0 and live_jobs(env) == []
    assert env[2].objects[SOURCE] == before and PRIVATE not in json.dumps(reviewed)
    name = reviewed["steps"][0]["job_runs"][0]["job_name"]
    assert name.startswith("kwf-")
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        assert PRIVATE.encode() not in row.ciphertext
        payload = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        assert (
            payload["steps"][0]["job_run"]["desired"]["spec"]["template"]
            == before["spec"]["jobTemplate"]["spec"]["template"]
        )
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded", result
    assert result["steps"][0]["output"]["job_name"] == name and result["steps"][0]["output"]["completed"]
    assert env[2].job_writes == 1 and env[2].objects[SOURCE] == before


@pytest.mark.parametrize("change", ["uid", "template", "schedule"])
def test_source_changes_before_creation_refuse_job(jobenv, change):
    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    source = env[2].objects[SOURCE]
    if change == "uid":
        source["metadata"]["uid"] = str(uuid.uuid4())
    if change == "template":
        source["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"] = "changed:1"
    if change == "schedule":
        source["spec"]["schedule"] = "0 1 * * *"
    assert run(env, path, reviewed)["status"] == "failed" and env[2].job_writes == 0


@pytest.mark.parametrize("case", ["selector", "indexed", "managed", "suspended", "reserved"])
def test_unsafe_or_unsupported_templates_are_refused(jobenv, case):
    env = jobenv
    spec = env[2].objects[SOURCE]["spec"]["jobTemplate"]["spec"]
    if case == "selector":
        spec["selector"] = {"matchLabels": {"other": "pods"}}
    if case == "indexed":
        spec["completionMode"] = "Indexed"
    if case == "managed":
        spec["managedBy"] = "other.example/controller"
    if case == "suspended":
        spec["suspend"] = True
    if case == "reserved":
        spec["template"]["metadata"]["labels"]["controller-uid"] = "foreign"
    path = create(env)
    response = env[0].post(path + "/review")
    assert response.status_code == 422, response.text
    assert env[2].job_writes == 0


def test_admission_cannot_change_reviewed_job_template(jobenv):
    env = jobenv
    path = create(env)
    env[2].job_admission = True
    assert env[0].post(path + "/review").status_code == 409 and env[2].job_writes == 0


def test_completion_requires_terminal_condition_not_only_succeeded_count(jobenv):
    env = jobenv
    env[2].job_pending = True
    path = create(env)
    reviewed = review(env, path)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and env[2].job_writes == 1
    job = live_jobs(env)[0]
    job["status"] = {"succeeded": 1}
    assert retry(env, failed)["status"] == "failed" and env[2].job_writes == 1
    job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
    assert retry(env, failed)["status"] == "succeeded" and env[2].job_writes == 1


def test_timeout_retry_reuses_uid_and_original_timer(jobenv):
    env = jobenv
    env[2].job_pending = True
    path = create(env)
    reviewed = review(env, path)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed"
    with get_session_factory()() as session:
        before = session.get(CustomResourceReview, uuid.UUID(reviewed["id"])).specification["progress"][
            "job-run-step-0"
        ]
    job = live_jobs(env)[0]
    uid = job["metadata"]["uid"]
    job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
    assert retry(env, failed)["status"] == "succeeded" and env[2].job_writes == 1
    with get_session_factory()() as session:
        after = session.get(CustomResourceReview, uuid.UUID(reviewed["id"])).specification["progress"]["job-run-step-0"]
    assert before["started_at"] == after["started_at"] and after["uid"] == uid


def test_lost_create_response_is_adopted_without_another_post(jobenv):
    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    env[2].lose_job_response = True
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and env[2].job_writes == 1
    assert retry(env, failed)["status"] == "succeeded" and env[2].job_writes == 1


def test_disappeared_job_is_never_recreated(jobenv):
    env = jobenv
    env[2].job_pending = True
    path = create(env)
    reviewed = review(env, path)
    failed = run(env, path, reviewed)
    job = live_jobs(env)[0]
    env[2].objects.pop(COLLECTION + "/" + job["metadata"]["name"])
    assert retry(env, failed)["status"] == "failed" and env[2].job_writes == 1


def test_durable_completion_survives_checkpoint_gap_and_ttl_cleanup(jobenv, monkeypatch):
    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    original = jobs._record
    once = []

    def record(*args, **kwargs):
        result = original(*args, **kwargs)
        if (kwargs.get("updates") or {}).get("state") == "completed" and not once:
            once.append(1)
            raise OSError("Simulate loss after durable completion")
        return result

    monkeypatch.setattr(jobs, "_record", record)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed"
    env[2].objects.pop(COLLECTION + "/" + live_jobs(env)[0]["metadata"]["name"])
    assert retry(env, failed)["status"] == "succeeded" and env[2].job_writes == 1


def test_failed_job_retry_reports_same_failure_without_recreating(jobenv):
    env = jobenv
    env[2].job_failed = True
    path = create(env)
    failed = run(env, path, review(env, path))
    assert failed["status"] == "failed" and retry(env, failed)["status"] == "failed" and env[2].job_writes == 1


def test_replaced_accepted_job_is_refused(jobenv):
    env = jobenv
    env[2].job_pending = True
    path = create(env)
    failed = run(env, path, review(env, path))
    live_jobs(env)[0]["metadata"]["uid"] = str(uuid.uuid4())
    assert retry(env, failed)["status"] == "failed" and env[2].job_writes == 1


def test_existing_name_collision_is_untouched(jobenv):
    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    name = reviewed["steps"][0]["job_runs"][0]["job_name"]
    foreign = env[2].put(
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": name, "namespace": "default"},
            "spec": {"template": {"metadata": {}, "spec": {}}},
        }
    )
    before = copy.deepcopy(foreign)
    assert run(env, path, reviewed)["status"] == "failed" and env[2].job_writes == 0
    assert env[2].objects[COLLECTION + "/" + name] == before


def test_forbid_and_replace_never_delete_active_owned_jobs(jobenv):
    env = jobenv
    source = env[2].objects[SOURCE]
    existing = env[2].put(
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": "existing",
                "namespace": "default",
                "ownerReferences": [
                    {
                        "apiVersion": "batch/v1",
                        "kind": "CronJob",
                        "name": "smoke",
                        "uid": source["metadata"]["uid"],
                        "controller": True,
                    }
                ],
            },
            "spec": {},
            "status": {},
        }
    )
    path = create(env)
    for policy in ["Forbid", "Replace"]:
        source["spec"]["concurrencyPolicy"] = policy
        assert env[0].post(path + "/review").status_code == 409
        assert env[2].objects[COLLECTION + "/existing"] == existing
    source["spec"]["concurrencyPolicy"] = "Allow"
    assert review(env, path)


def test_branch_job_completion_field_and_safe_job_name_are_available(jobenv):
    env = jobenv
    doc = document()
    doc["steps"].append(
        {"id": "after", "action": "cluster.check", "when": {"step": "smoke", "field": "completed", "value": True}}
    )
    path = create(env, doc)
    result = run(env, path, review(env, path))
    assert result["status"] == "succeeded", result
    row = env[0].get(path + "/history").json()[0]
    assert row["execution"]["steps"][0]["result"]["job_name"] == live_jobs(env)[0]["metadata"]["name"]
    assert PRIVATE not in json.dumps(row)


def test_static_false_branch_does_not_fetch_missing_cronjob(jobenv):
    env = jobenv
    doc = document(name="missing")
    doc["variables"] = {"run": {"type": "boolean", "default": False}}
    doc["steps"][0]["when"] = {"input": "run", "value": True}
    path = create(env, doc)
    result = run(env, path, review(env, path, {"generation": 1, "inputs": {}}))
    assert result["status"] == "succeeded" and result["result"]["skipped_steps"] == 1 and env[2].job_writes == 0


def test_job_lookup_does_not_return_commands_env_or_full_template(jobenv):
    env = jobenv
    response = env[0].post(workflow_base(env) + "/cronjob-template", json={"namespace": "default", "name": "smoke"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store" and PRIVATE not in response.text
    assert response.json()["schedule_suspended"] and response.json()["concurrency_policy"] == "Forbid"


def test_uncertain_missing_create_never_issues_another_post(jobenv, monkeypatch):
    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    original = env[2].request
    once = []

    def request(method, path, **kwargs):
        if method == "GET" and path.startswith(COLLECTION + "/") and not once:
            once.append(1)
            raise OSError("Simulate crash after durable creation claim")
        return original(method, path, **kwargs)

    monkeypatch.setattr(env[2], "request", request)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and env[2].job_writes == 0
    assert retry(env, failed)["status"] == "failed" and env[2].job_writes == 0


def test_cancelled_job_is_retained_and_retry_reuses_it(jobenv, monkeypatch):
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.orchestration.models import Operation, OperationStatus

    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    original = jobs._record
    once = []

    def record(*args, **kwargs):
        value = original(*args, **kwargs)
        if (kwargs.get("updates") or {}).get("state") == "accepted" and not once:
            once.append(1)
            with get_session_factory()() as session:
                operation = session.scalar(
                    select(Operation).where(Operation.params["review_id"].as_string() == reviewed["id"])
                )
                operation.status = OperationStatus.CANCELLING
                operation.cancel_requested_at = datetime.now(UTC)
                session.commit()
        return value

    monkeypatch.setattr(jobs, "_record", record)
    cancelled = run(env, path, reviewed)
    assert cancelled["status"] == "cancelled" and len(live_jobs(env)) == 1
    assert retry(env, cancelled)["status"] == "succeeded" and env[2].job_writes == 1


def test_repeated_schedule_runs_create_distinct_jobs_and_bind_template(jobenv):
    from tests.test_workflow_scheduling import fire

    env = jobenv
    path = create(env)
    reviewed = review(env, path)
    response = env[0].post(
        path + "/schedule",
        json={
            "review_id": reviewed["id"],
            "revision": 0,
            "rule": {"timezone": "UTC", "time": "09:00"},
            "confirm": "job-check",
            "acknowledge_recurring_mutations": True,
        },
    )
    assert response.status_code == 200, response.text
    for _ in range(2):
        _, op_id = fire(response.json())
        result = env[0].get("/api/v1/operations/" + str(op_id)).json()
        assert result["status"] == "succeeded", result
    assert env[2].job_writes == 2 and len({j["metadata"]["name"] for j in live_jobs(env)}) == 2
    env[2].objects[SOURCE]["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"] = "changed:2"
    _, op_id = fire(response.json())
    assert env[0].get("/api/v1/operations/" + str(op_id)).json()["status"] == "failed" and env[2].job_writes == 2


def test_job_template_lookup_and_queued_creation_recheck_roles(
    jobenv, identity, monkeypatch, executor, recording_dispatcher
):
    from app.api import deps
    from app.modules.kubernetes import client as kc
    from tests.fake_kube import kubeconfig_text

    env = jobenv
    client, headers = identity.client, identity.bearer()
    identity.role("org-admin")
    # Keep the already installed Job API transport, but import in the identity-scoped organization.
    kc.set_client_factory(env[2].factory)
    imported = client.post(
        "/api/v1/clusters/import", headers=headers, json={"name": "job-roles", "kubeconfig": kubeconfig_text()}
    )
    base = "/api/v1/clusters/" + imported.json()["cluster_id"] + "/custom-workflows"
    created = client.post(base, headers=headers, json={"name": "job-check", "document": yaml.safe_dump(document())})
    assert created.status_code == 201, created.text
    path = base + "/" + created.json()["id"]
    identity.role("viewer")
    assert (
        client.post(
            base + "/cronjob-template", headers=headers, json={"namespace": "default", "name": "smoke"}
        ).status_code
        == 403
    )
    identity.role("operator")
    assert (
        client.post(
            base + "/cronjob-template", headers=headers, json={"namespace": "default", "name": "smoke"}
        ).status_code
        == 200
    )
    reviewed = client.post(path + "/review", headers=headers).json()
    monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
    queued = client.post(path + "/run", headers=headers, json={"review_id": reviewed["id"], "confirm": "job-check"})
    assert queued.status_code == 202, queued.text
    identity.role("viewer")
    executor.execute(uuid.UUID(queued.json()["id"]))
    result = client.get("/api/v1/operations/" + queued.json()["id"], headers=headers).json()
    assert result["status"] == "failed" and env[2].job_writes == 0
