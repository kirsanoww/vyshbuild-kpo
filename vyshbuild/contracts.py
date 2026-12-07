from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^/\\?#\x00-\x1f]+$"
    ),
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Artifact(Contract):
    id: UUID
    filename: str
    size: int
    sha256: str
    created_at: datetime


class AnalysisRequest(Contract):
    submission_id: UUID
    artifact_id: UUID
    student_id: Label
    assignment_id: Label


class Check(Contract):
    name: str
    passed: bool
    detail: str


class Report(AnalysisRequest):
    id: UUID
    status: Literal["passed", "failed"]
    success: bool
    checks: list[Check]
    created_at: datetime
    algorithm: str = "python-structure-v1"


class Submission(Contract):
    id: UUID
    student_id: Label
    assignment_id: Label
    filename: str
    created_at: datetime
    status: Literal["received", "stored", "completed", "storage_failed", "analysis_failed"]
    artifact_id: UUID | None = None
    report_id: UUID | None = None
    error: str | None = None


class Reports(Contract):
    reports: list[Report]


class SubmissionResult(Contract):
    submission: Submission
    report: Report | None = None


class Summary(Contract):
    assignment_id: str
    total: int
    passed: int
    failed: int
    incomplete: int
    submissions: list[SubmissionResult]
