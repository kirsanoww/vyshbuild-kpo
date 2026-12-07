from threading import RLock
from uuid import UUID, uuid4

from vyshbuild.contracts import (
    AnalysisRequest,
    Artifact,
    Report,
    Reports,
    Submission,
    SubmissionResult,
    Summary,
)
from vyshbuild.database import Database
from vyshbuild.http import ServiceError, call, decode, now


class Workflow:
    def __init__(self, database: Database, store, analyze):
        self.database = database
        self.store = store
        self.analyze = analyze
        self._retry_lock = RLock()

    def get(self, submission_id: UUID) -> Submission:
        data = self.database.get(submission_id)
        if data is None:
            raise ServiceError(404, "submission_not_found", "Сдача не найдена")
        return Submission.model_validate(data)

    def save(self, submission: Submission, **updates) -> Submission:
        current = submission.model_copy(update=updates)
        self.database.save(current.id, current.model_dump(mode="json"), current.assignment_id)
        return current

    def failure(self, submission: Submission, status: str, error: ServiceError):
        self.save(submission, status=status, error=error.detail["message"])
        error.detail.update(
            submission_id=str(submission.id),
            artifact_id=str(submission.artifact_id) if submission.artifact_id else None,
        )
        raise error

    def submit(
        self, student_id: str, assignment_id: str, filename: str, content: bytes
    ) -> SubmissionResult:
        submission = Submission(
            id=uuid4(),
            student_id=student_id,
            assignment_id=assignment_id,
            filename=filename,
            created_at=now(),
            status="received",
        )
        submission = self.save(submission)
        try:
            response = call(
                self.store,
                "store",
                "POST",
                "/artifacts",
                files={"file": (filename, content, "application/octet-stream")},
            )
            artifact = decode(response, Artifact, "store")
        except ServiceError as error:
            self.failure(submission, "storage_failed", error)
        submission = self.save(submission, artifact_id=artifact.id, status="stored")
        return self.run_analysis(submission)

    def run_analysis(self, submission: Submission) -> SubmissionResult:
        request = AnalysisRequest(
            submission_id=submission.id,
            artifact_id=submission.artifact_id,
            student_id=submission.student_id,
            assignment_id=submission.assignment_id,
        )
        try:
            response = call(
                self.analyze, "analyze", "POST", "/reports", json=request.model_dump(mode="json")
            )
            report = decode(response, Report, "analyze")
            if any(getattr(report, key) != value for key, value in request.model_dump().items()):
                raise ServiceError(
                    502, "report_mismatch", "Сервис Analyze вернул отчет другой сдачи"
                )
        except ServiceError as error:
            self.failure(submission, "analysis_failed", error)
        submission = self.save(submission, status="completed", report_id=report.id, error=None)
        return SubmissionResult(submission=submission, report=report)

    def get_report(self, report_id: UUID) -> Report:
        return decode(
            call(self.analyze, "analyze", "GET", f"/reports/{report_id}"), Report, "analyze"
        )

    def retry(self, submission_id: UUID) -> SubmissionResult:
        with self._retry_lock:
            submission = self.get(submission_id)
            if submission.report_id is not None:
                return SubmissionResult(
                    submission=submission, report=self.get_report(submission.report_id)
                )
            if submission.artifact_id is None:
                raise ServiceError(
                    409, "artifact_required", "Файл не сохранен, загрузите работу заново"
                )
            return self.run_analysis(submission)

    def summary(self, assignment_id: str) -> Summary:
        submissions = [Submission.model_validate(row) for row in self.database.list(assignment_id)]
        reports = {}
        if submissions:
            response = call(
                self.analyze, "analyze", "GET", "/reports", params={"assignment_id": assignment_id}
            )
            reports = {r.submission_id: r for r in decode(response, Reports, "analyze").reports}
        rows = [SubmissionResult(submission=s, report=reports.get(s.id)) for s in submissions]
        passed = sum(row.report is not None and row.report.success for row in rows)
        failed = sum(row.report is not None and not row.report.success for row in rows)
        return Summary(
            assignment_id=assignment_id,
            total=len(rows),
            passed=passed,
            failed=failed,
            incomplete=len(rows) - passed - failed,
            submissions=rows,
        )
