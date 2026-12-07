import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

import httpx
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from vyshbuild.contracts import Label, Report, Submission, SubmissionResult, Summary
from vyshbuild.database import Database
from vyshbuild.gateway.workflow import Workflow
from vyshbuild.http import MAX_UPLOAD, ServiceError, call, client, configure_errors


def create_app(
    data_dir: Path | None = None,
    store_client: httpx.Client | None = None,
    analyze_client: httpx.Client | None = None,
) -> FastAPI:
    directory = data_dir or Path(os.getenv("DATA_DIR", "data/gateway"))
    store = store_client or client(os.getenv("STORE_URL", "http://localhost:8001"))
    analyze = analyze_client or client(os.getenv("ANALYZE_URL", "http://localhost:8002"))
    workflow = Workflow(Database(directory / "submissions.sqlite"), store, analyze)
    templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

    @asynccontextmanager
    async def lifespan(app):
        yield
        if store_client is None:
            store.close()
        if analyze_client is None:
            analyze.close()

    app = FastAPI(
        title="ВышBuild Gateway",
        version="1.0.0",
        lifespan=lifespan,
        description="Прием домашних работ и синхронная эвристическая проверка Python",
    )
    configure_errors(app)

    @app.get("/health", tags=["Диагностика"])
    def health():
        return {"status": "ok", "service": "gateway"}

    @app.post(
        "/submissions",
        response_model=SubmissionResult,
        status_code=201,
        tags=["Сдачи"],
        responses={
            413: {"description": "Файл слишком большой"},
            502: {"description": "Ошибка внутреннего сервиса"},
            503: {"description": "Сервис недоступен"},
            504: {"description": "Таймаут сервиса"},
        },
    )
    def submit(
        student_id: Annotated[Label, Form()],
        assignment_id: Annotated[Label, Form()],
        file: Annotated[UploadFile, File()],
    ):
        content = file.file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise ServiceError(413, "file_too_large", "Максимальный размер файла - 5 МиБ")
        return workflow.submit(student_id, assignment_id, file.filename or "upload", content)

    @app.get("/submissions/{submission_id}", response_model=Submission, tags=["Сдачи"])
    def submission(submission_id: UUID):
        return workflow.get(submission_id)

    @app.post("/submissions/{submission_id}/retry", response_model=SubmissionResult, tags=["Сдачи"])
    def retry(submission_id: UUID):
        return workflow.retry(submission_id)

    @app.get("/reports/{report_id}", response_model=Report, tags=["Отчеты"])
    def report(report_id: UUID):
        return workflow.get_report(report_id)

    @app.get("/assignments/{assignment_id}/reports", response_model=Summary, tags=["Отчеты"])
    def summary(assignment_id: Label):
        return workflow.summary(assignment_id)

    @app.get(
        "/artifacts/{artifact_id}/content",
        tags=["Файлы"],
        responses={200: {"content": {"application/octet-stream": {}}}},
        response_class=Response,
    )
    def download(artifact_id: UUID):
        upstream = call(store, "store", "GET", f"/artifacts/{artifact_id}/content")
        return Response(
            upstream.content,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{artifact_id}"'},
        )

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index(request: Request):
        return templates.TemplateResponse(request=request, name="index.html")

    @app.get(
        "/ui/submissions/{submission_id}", response_class=HTMLResponse, include_in_schema=False
    )
    def submission_page(request: Request, submission_id: UUID):
        item = workflow.get(submission_id)
        result = workflow.get_report(item.report_id) if item.report_id else None
        return templates.TemplateResponse(
            request=request,
            name="submission.html",
            context={
                "item": item,
                "report": result,
                "assignment_path": quote(item.assignment_id, safe=""),
            },
        )

    @app.get(
        "/ui/assignments/{assignment_id}", response_class=HTMLResponse, include_in_schema=False
    )
    def assignment_page(request: Request, assignment_id: Label):
        return templates.TemplateResponse(
            request=request,
            name="assignment.html",
            context={"summary": workflow.summary(assignment_id)},
        )

    return app
