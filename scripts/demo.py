import argparse
import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4

import httpx


def main():
    parser = argparse.ArgumentParser(description="Сквозная демонстрация ВышBuild")
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()
    examples = Path(__file__).resolve().parents[1] / "examples"
    assignment = "demo-" + uuid4().hex[:8]
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("project/main.py", (examples / "good.py").read_bytes())
    cases = [
        ("good.py", (examples / "good.py").read_bytes(), True),
        ("broken.py", (examples / "broken.txt").read_bytes(), False),
        ("empty.py", b"", False),
        ("project.zip", archive.getvalue(), True),
    ]
    ids = []
    with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
        for index, (filename, content, expected) in enumerate(cases):
            response = client.post(
                "/submissions",
                data={"student_id": f"student-{index}", "assignment_id": assignment},
                files={"file": (filename, content)},
            )
            response.raise_for_status()
            result = response.json()
            if result["report"]["success"] is not expected:
                raise RuntimeError(f"Неожиданный результат для {filename}")
            ids.append(result["submission"]["id"])
            print(filename, "->", result["report"]["status"])
            report = client.get("/reports/" + result["report"]["id"])
            report.raise_for_status()
            download = client.get("/artifacts/" + result["submission"]["artifact_id"] + "/content")
            download.raise_for_status()
            if download.content != content:
                raise RuntimeError("Содержимое сохраненного файла изменилось")
        summary = client.get(f"/assignments/{assignment}/reports")
        summary.raise_for_status()
        data = summary.json()
        if (data["total"], data["passed"], data["failed"], data["incomplete"]) != (4, 2, 2, 0):
            raise RuntimeError("Неверная сводка")
    Path("demo-result.json").write_text(
        json.dumps({"assignment_id": assignment, "submissions": ids}, indent=2), encoding="utf-8"
    )
    print("Сводка:", f"{args.url}/ui/assignments/{assignment}")
    print("Все проверки демонстрации пройдены")


if __name__ == "__main__":
    main()
