import hashlib
import os
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse

from vyshbuild.contracts import Artifact
from vyshbuild.database import Database
from vyshbuild.http import MAX_UPLOAD, ServiceError, configure_errors, now


def create_app(data_dir: Path | None = None) -> FastAPI:
    directory = data_dir or Path(os.getenv("DATA_DIR", "data/store"))
    files = directory / "artifacts"
    files.mkdir(parents=True, exist_ok=True)
    database = Database(directory / "store.sqlite")
    app = FastAPI(title="ВышBuild Store", version="1.0.0")
    configure_errors(app)

    def find(artifact_id: UUID) -> Artifact:
        data = database.get(artifact_id)
        if data is None:
            raise ServiceError(404, "artifact_not_found", "Файл не найден")
        return Artifact.model_validate(data)

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "store"}

    @app.post("/artifacts", response_model=Artifact, status_code=201)
    def upload(file: Annotated[UploadFile, File()]):
        content = file.file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise ServiceError(413, "file_too_large", "Максимальный размер файла - 5 МиБ")
        filename = (file.filename or "upload").replace("\\", "/").split("/")[-1]
        if not filename or len(filename) > 200 or any(ord(char) < 32 for char in filename):
            raise ServiceError(422, "invalid_filename", "Некорректное имя файла")
        artifact = Artifact(
            id=uuid4(),
            filename=filename,
            size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            created_at=now(),
        )
        target = files / str(artifact.id)
        try:
            with target.open("xb") as stream:
                stream.write(content)
            database.save(artifact.id, artifact.model_dump(mode="json"))
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return artifact

    @app.get("/artifacts/{artifact_id}", response_model=Artifact)
    def metadata(artifact_id: UUID):
        return find(artifact_id)

    @app.get(
        "/artifacts/{artifact_id}/content",
        response_class=FileResponse,
        responses={200: {"content": {"application/octet-stream": {}}}},
    )
    def download(artifact_id: UUID):
        artifact = find(artifact_id)
        target = files / str(artifact_id)
        if not target.is_file():
            raise ServiceError(404, "artifact_missing", "Сохраненный файл отсутствует")
        return FileResponse(
            target, filename=artifact.filename, media_type="application/octet-stream"
        )

    return app
