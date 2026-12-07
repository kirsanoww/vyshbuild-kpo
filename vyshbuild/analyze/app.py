import hashlib
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from fastapi import FastAPI

from vyshbuild.analyze.checks import inspect
from vyshbuild.contracts import AnalysisRequest, Artifact, Label, Report, Reports
from vyshbuild.database import Database
from vyshbuild.http import MAX_UPLOAD, ServiceError, call, client, configure_errors, decode, now


def create_app(data_dir: Path | None = None, store_client: httpx.Client | None = None) -> FastAPI:
    directory = data_dir or Path(os.getenv("DATA_DIR", "data/analyze"))
    database = Database(directory / "reports.sqlite")
    store = store_client or client(os.getenv("STORE_URL", "http://localhost:8001"))

    @asynccontextmanager
    async def lifespan(app):
        yield
        if store_client is None:
            store.close()

    app = FastAPI(title="ВышBuild Analyze", version="1.0.0", lifespan=lifespan)
    configure_errors(app)

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "analyze"}

    @app.post("/reports", response_model=Report, status_code=201)
    def analyze(request: AnalysisRequest):
        report_id = uuid5(NAMESPACE_URL, f"vyshbuild:report:{request.submission_id}")
        existing = database.get(report_id)
        if existing:
            report = Report.model_validate(existing)
            if any(getattr(report, key) != value for key, value in request.model_dump().items()):
                raise ServiceError(
                    409, "submission_conflict", "Сдача уже связана с другим файлом или метаданными"
                )
            return report
        artifact = decode(
            call(store, "store", "GET", f"/artifacts/{request.artifact_id}"), Artifact, "store"
        )
        response = call(store, "store", "GET", f"/artifacts/{request.artifact_id}/content")
        content = response.content
        if (
            len(content) > MAX_UPLOAD
            or len(content) != artifact.size
            or hashlib.sha256(content).hexdigest() != artifact.sha256
        ):
            raise ServiceError(
                502, "artifact_integrity", "Данные файла не совпадают с метаданными Store"
            )
        checks = inspect(artifact.filename, content)
        success = all(check.passed for check in checks)
        report = Report(
            **request.model_dump(),
            id=report_id,
            status="passed" if success else "failed",
            success=success,
            checks=checks,
            created_at=now(),
        )
        database.save(
            report.id, report.model_dump(mode="json"), report.assignment_id, replace=False
        )
        saved = Report.model_validate(database.get(report.id))
        if any(getattr(saved, key) != value for key, value in request.model_dump().items()):
            raise ServiceError(
                409, "submission_conflict", "Сдача уже связана с другим файлом или метаданными"
            )
        return saved

    @app.get("/reports/{report_id}", response_model=Report)
    def report(report_id: UUID):
        data = database.get(report_id)
        if data is None:
            raise ServiceError(404, "report_not_found", "Отчет не найден")
        return Report.model_validate(data)

    @app.get("/reports", response_model=Reports)
    def reports(assignment_id: Label):
        return Reports(reports=[Report.model_validate(row) for row in database.list(assignment_id)])

    return app
