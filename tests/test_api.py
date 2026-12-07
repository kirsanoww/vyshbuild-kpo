from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.conftest import submit
from vyshbuild.analyze.app import create_app as analyze_app
from vyshbuild.gateway.app import create_app as gateway_app
from vyshbuild.http import MAX_UPLOAD
from vyshbuild.store.app import create_app as store_app


def test_full_flow_and_assignment_isolation(system):
    result = submit(system).json()
    submission, report = result["submission"], result["report"]
    assert submission["status"] == "completed"
    assert report["success"] is True
    assert report["submission_id"] == submission["id"]
    assert system["gateway"].get(f"/reports/{report['id']}").json() == report
    assert system["gateway"].get(f"/submissions/{submission['id']}").json() == submission
    assert (
        system["gateway"].get(f"/artifacts/{submission['artifact_id']}/content").content
        == b"print('hello')\n"
    )
    assert submit(system, b"def broken(").json()["report"]["success"] is False
    submit(system, assignment="other")
    summary = system["gateway"].get("/assignments/hw-3/reports").json()
    assert (summary["total"], summary["passed"], summary["failed"], summary["incomplete"]) == (
        2,
        1,
        1,
        0,
    )
    assert system["store_peer"].calls[:3] == [
        ("POST", "/artifacts"),
        ("GET", f"/artifacts/{submission['artifact_id']}"),
        ("GET", f"/artifacts/{submission['artifact_id']}/content"),
    ]


def test_empty_file_is_saved_and_has_failed_report(system):
    response = submit(system, b"")
    assert response.status_code == 201
    result = response.json()
    assert result["submission"]["artifact_id"]
    assert result["report"]["success"] is False
    assert result["report"]["checks"][0]["name"] == "nonempty"


@pytest.mark.parametrize("service", ["store", "analyze"])
@pytest.mark.parametrize(
    "failure,status", [("unavailable", 503), ("timeout", 504), ("crash", 502), ("invalid", 502)]
)
def test_upstream_errors_are_explicit_and_submission_is_preserved(system, service, failure, status):
    system[service + "_peer"].failure = failure
    response = submit(system)
    assert response.status_code == status
    error = response.json()["error"]
    assert error["service"] == service
    saved = system["gateway"].get("/submissions/" + error["submission_id"]).json()
    assert saved["status"] == ("storage_failed" if service == "store" else "analysis_failed")
    assert bool(saved["artifact_id"]) is (service == "analyze")


def test_retry_after_analyze_outage_does_not_duplicate_report(system):
    system["analyze_peer"].failure = "unavailable"
    failed = submit(system).json()["error"]
    system["analyze_peer"].failure = None
    summary = system["gateway"].get("/assignments/hw-3/reports").json()
    assert (summary["total"], summary["incomplete"]) == (1, 1)
    retry = system["gateway"].post(f"/submissions/{failed['submission_id']}/retry")
    assert retry.status_code == 200
    repeat = system["gateway"].post(f"/submissions/{failed['submission_id']}/retry")
    assert repeat.json()["report"] == retry.json()["report"]
    assert (
        len(system["analyze"].get("/reports", params={"assignment_id": "hw-3"}).json()["reports"])
        == 1
    )
    assert len(list((system["directory"] / "store/artifacts").iterdir())) == 1


def test_retry_without_file_is_rejected(system):
    system["store_peer"].failure = "unavailable"
    submission_id = submit(system).json()["error"]["submission_id"]
    assert system["gateway"].post(f"/submissions/{submission_id}/retry").status_code == 409


def test_retry_recovers_report_after_lost_response(system):
    system["analyze_peer"].failure = "lost_response"
    response = submit(system)
    assert response.status_code == 504
    submission_id = response.json()["error"]["submission_id"]
    saved = system["analyze"].get("/reports", params={"assignment_id": "hw-3"}).json()["reports"]
    assert len(saved) == 1
    system["analyze_peer"].failure = None
    retry = system["gateway"].post(f"/submissions/{submission_id}/retry")
    assert retry.status_code == 200
    assert retry.json()["report"] == saved[0]
    assert retry.json()["submission"]["status"] == "completed"


def test_analyze_rejects_modified_artifact(system):
    stored = system["store"].post("/artifacts", files={"file": ("main.py", b"print(1)")}).json()
    (system["directory"] / "store/artifacts" / stored["id"]).write_bytes(b"print(2)")
    response = system["analyze"].post(
        "/reports",
        json={
            "submission_id": str(uuid4()),
            "artifact_id": stored["id"],
            "student_id": "student",
            "assignment_id": "hw-3",
        },
    )
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "artifact_integrity"
    assert system["analyze"].get("/reports", params={"assignment_id": "hw-3"}).json() == {
        "reports": []
    }


def test_analyze_idempotency_and_conflict(system):
    result = submit(system).json()
    body = {
        key: result["report"][key]
        for key in ["submission_id", "artifact_id", "student_id", "assignment_id"]
    }
    assert system["analyze"].post("/reports", json=body).json() == result["report"]
    body["artifact_id"] = str(uuid4())
    assert system["analyze"].post("/reports", json=body).status_code == 409


def test_summary_failure_is_not_an_empty_success(system):
    submit(system)
    system["analyze_peer"].failure = "unavailable"
    response = system["gateway"].get("/assignments/hw-3/reports")
    assert response.status_code == 503
    assert response.json()["error"]["service"] == "analyze"


@pytest.mark.parametrize(
    "student,assignment",
    [("", "hw"), (" ", "hw"), ("student", ""), ("student", "../hw"), ("a" * 121, "hw")],
)
def test_invalid_metadata_does_not_store_file(system, student, assignment):
    assert submit(system, student=student, assignment=assignment).status_code == 422
    assert system["store_peer"].calls == []


def test_upload_limits_on_both_entry_points(system):
    data = b"x" * (MAX_UPLOAD + 1)
    assert submit(system, data).status_code == 413
    assert system["store"].post("/artifacts", files={"file": ("a.py", data)}).status_code == 413
    assert not list((system["directory"] / "store/artifacts").iterdir())


def test_filename_does_not_control_storage_path(system):
    response = system["store"].post("/artifacts", files={"file": ("../../escape.py", b"print(1)")})
    assert response.status_code == 201
    data = response.json()
    assert data["filename"] == "escape.py"
    assert (system["directory"] / "store/artifacts" / data["id"]).is_file()
    assert not (system["directory"] / "escape.py").exists()


def test_missing_resources(system):
    identity = uuid4()
    for path in [
        f"/submissions/{identity}",
        f"/reports/{identity}",
        f"/artifacts/{identity}/content",
    ]:
        assert system["gateway"].get(path).status_code == 404
    assert system["gateway"].get("/submissions/not-a-uuid").status_code == 422
    summary = system["gateway"].get("/assignments/missing/reports").json()
    assert summary["total"] == 0


def test_persistence_after_recreating_all_services(system):
    original = submit(system).json()
    root = system["directory"]
    with TestClient(store_app(root / "store")) as store:
        with TestClient(analyze_app(root / "analyze", store)) as analyze:
            with TestClient(gateway_app(root / "gateway", store, analyze)) as gateway:
                report = gateway.get("/reports/" + original["report"]["id"])
                assert report.json() == original["report"]
                assert gateway.get("/assignments/hw-3/reports").json()["passed"] == 1
    assert len(list(root.rglob("*.sqlite"))) == 3


def test_html_pages_escape_user_input(system):
    result = submit(system, student="<img onerror=alert(1)>").json()
    gateway = system["gateway"]
    page = gateway.get("/ui/submissions/" + result["submission"]["id"])
    assert page.status_code == 200
    assert "&lt;img onerror=alert(1)&gt;" in page.text
    assert "<img onerror" not in page.text
    assert "Проверка пройдена" in page.text
    assert gateway.get("/ui/assignments/hw-3").status_code == 200
    assert gateway.get("/ui/assignments/empty").status_code == 200
    assert gateway.get("/").status_code == 200


def test_html_shows_analysis_outage_and_retry(system):
    system["analyze_peer"].failure = "unavailable"
    result = submit(system).json()
    page = system["gateway"].get("/ui/submissions/" + result["error"]["submission_id"])
    assert "Повторить анализ" in page.text
    assert "Проверка не завершена" in page.text


def test_health_and_openapi(system):
    for service in ["gateway", "store", "analyze"]:
        client = system[service]
        assert client.get("/health").json() == {"status": "ok", "service": service}
        assert client.get("/docs").status_code == 200
        schema = client.get("/openapi.json").json()
        assert schema["paths"]
    schema = system["gateway"].get("/openapi.json").json()
    assert set(schema["paths"]) == {
        "/health",
        "/submissions",
        "/submissions/{submission_id}",
        "/submissions/{submission_id}/retry",
        "/reports/{report_id}",
        "/assignments/{assignment_id}/reports",
        "/artifacts/{artifact_id}/content",
    }
