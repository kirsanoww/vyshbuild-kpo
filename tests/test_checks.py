import io
import stat
import zipfile

import pytest

from vyshbuild.analyze.checks import MAX_ENTRIES, MAX_SOURCE, inspect


def archive(entries, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as package:
        for name, value in entries:
            package.writestr(name, value)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "filename,content,passed",
    [
        ("main.py", b"print('hello')", True),
        ("work.py", b"raise RuntimeError('must not run')", True),
        ("main.py", b"", False),
        ("main.py", b"   ", False),
        ("main.py", b"def broken(", False),
        ("main.py", b"\xff", False),
        ("main.py", b"\x00", False),
        ("main.py", b"x" * (MAX_SOURCE + 1), False),
        ("readme.txt", b"text", False),
        ("work.zip", b"invalid zip", False),
        ("work.zip", archive([]), False),
        ("work.zip", archive([("README.md", "text")]), False),
        ("work.zip", archive([("helper.py", "x = 1")]), False),
        ("work.zip", archive([("project/main.py", "print(1)")]), True),
        ("work.zip", archive([("app/__main__.py", "print(1)")]), True),
        ("work.zip", archive([("main.py", "print(1)"), ("other.py", "def broken(")]), False),
        ("work.zip", archive([("../main.py", "print(1)")]), False),
        ("work.zip", archive([("/main.py", "print(1)")]), False),
        ("work.zip", archive([("C:/main.py", "print(1)")]), False),
        ("work.zip", archive([("main.py", "x" * (MAX_SOURCE + 1))]), False),
        ("work.zip", archive([("main.py", "x" * 100000)], zipfile.ZIP_DEFLATED), False),
        ("work.zip", archive([(f"{i}.py", "x=1") for i in range(MAX_ENTRIES + 1)]), False),
    ],
)
def test_heuristic(filename, content, passed):
    checks = inspect(filename, content)
    assert checks
    assert all(check.passed for check in checks) is passed


def test_archive_rejects_symlink():
    info = zipfile.ZipInfo("main.py")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    assert not all(check.passed for check in inspect("a.zip", archive([(info, "/etc/passwd")])))


def test_archive_rejects_duplicate_names():
    with pytest.warns(UserWarning):
        content = archive([("main.py", "print(1)"), ("main.py", "print(2)")])
    assert not all(check.passed for check in inspect("a.zip", content))


def test_uploaded_program_is_never_executed(tmp_path):
    target = tmp_path / "executed.txt"
    content = f"from pathlib import Path\nPath({str(target)!r}).write_text('executed')".encode()
    assert all(check.passed for check in inspect("main.py", content))
    assert not target.exists()
