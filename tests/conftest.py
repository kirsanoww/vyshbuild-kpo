from contextlib import ExitStack

import httpx
import pytest
from fastapi.testclient import TestClient

from vyshbuild.analyze.app import create_app as analyze_app
from vyshbuild.gateway.app import create_app as gateway_app
from vyshbuild.store.app import create_app as store_app


class FaultClient:
    def __init__(self, client):
        self.client = client
        self.failure = None
        self.calls = []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path))
        if self.failure == "unavailable":
            raise httpx.ConnectError("Connection refused")
        if self.failure == "timeout":
            raise httpx.ReadTimeout("Read timed out")
        if self.failure == "invalid":
            return httpx.Response(200, json={"unexpected": True})
        if self.failure == "crash":
            return httpx.Response(500, json={"detail": "Failure"})
        if self.failure == "lost_response":
            self.client.request(method, path, **kwargs)
            raise httpx.ReadTimeout("Response lost after saving")
        return self.client.request(method, path, **kwargs)


@pytest.fixture
def system(tmp_path):
    with ExitStack() as stack:
        store = stack.enter_context(TestClient(store_app(tmp_path / "store")))
        store_peer = FaultClient(store)
        analyze = stack.enter_context(TestClient(analyze_app(tmp_path / "analyze", store_peer)))
        analyze_peer = FaultClient(analyze)
        gateway = stack.enter_context(
            TestClient(gateway_app(tmp_path / "gateway", store_peer, analyze_peer))
        )
        yield {
            "store": store,
            "analyze": analyze,
            "gateway": gateway,
            "store_peer": store_peer,
            "analyze_peer": analyze_peer,
            "directory": tmp_path,
        }


def submit(
    system, content=b"print('hello')\n", filename="main.py", assignment="hw-3", student="student-1"
):
    return system["gateway"].post(
        "/submissions",
        data={"student_id": student, "assignment_id": assignment},
        files={"file": (filename, content, "application/octet-stream")},
    )
