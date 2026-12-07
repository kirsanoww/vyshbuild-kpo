import ast
import io
import stat
import zipfile
import zlib
from pathlib import PurePosixPath

from vyshbuild.contracts import Check

MAX_ENTRIES = 100
MAX_UNPACKED = 10 * 1024 * 1024
MAX_SOURCE = 256 * 1024


def inspect(filename: str, content: bytes) -> list[Check]:
    checks = [
        Check(
            name="nonempty",
            passed=bool(content),
            detail="Файл не пустой" if content else "Получен пустой файл",
        )
    ]
    if not content:
        return checks
    extension = PurePosixPath(filename).suffix.lower()
    sources = {}
    if extension == ".py":
        sources[filename] = content
    elif extension == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > MAX_UNPACKED:
                    raise ValueError(
                        "Архив превышает лимит 100 записей или 10 МиБ после распаковки"
                    )
                names = set()
                for entry in entries:
                    name = entry.filename.replace("\\", "/")
                    path = PurePosixPath(name)
                    if (
                        path.is_absolute()
                        or ".." in path.parts
                        or ":" in name
                        or stat.S_ISLNK(entry.external_attr >> 16)
                    ):
                        raise ValueError(
                            "В архиве обнаружен небезопасный путь или символьная ссылка"
                        )
                    if name in names:
                        raise ValueError("В архиве повторяются имена файлов")
                    names.add(name)
                    if entry.flag_bits & 1:
                        raise ValueError("Зашифрованные архивы не поддерживаются")
                    if entry.file_size > max(1, entry.compress_size) * 200:
                        raise ValueError("Слишком высокий коэффициент сжатия")
                    if not entry.is_dir() and path.suffix.lower() == ".py":
                        if entry.file_size > MAX_SOURCE:
                            raise ValueError("Один Python-файл превышает лимит 256 КиБ")
                        sources[name] = archive.read(entry)
            checks.append(
                Check(name="archive", passed=True, detail="Архив читается, ограничения соблюдены")
            )
        except (
            zipfile.BadZipFile,
            ValueError,
            RuntimeError,
            NotImplementedError,
            OSError,
            EOFError,
            zlib.error,
        ) as error:
            checks.append(Check(name="archive", passed=False, detail=str(error)))
            return checks
    else:
        checks.append(Check(name="format", passed=False, detail="Поддерживаются только .py и .zip"))
        return checks
    checks.append(
        Check(name="python_sources", passed=bool(sources), detail=f"Python-файлов: {len(sources)}")
    )
    entrypoint = extension == ".py" or any(
        PurePosixPath(name).name in {"main.py", "__main__.py"} for name in sources
    )
    checks.append(
        Check(
            name="entrypoint",
            passed=entrypoint,
            detail="Точка входа найдена" if entrypoint else "В ZIP нужен main.py или __main__.py",
        )
    )
    for name, source in sources.items():
        try:
            if len(source) > MAX_SOURCE:
                raise ValueError("Python-файл превышает лимит 256 КиБ")
            if not source.strip():
                raise ValueError("Python-файл пустой")
            ast.parse(source.decode("utf-8-sig"), filename=name)
            check = Check(name="syntax", passed=True, detail=f"{name}: синтаксис корректен")
        except (SyntaxError, ValueError, UnicodeError, RecursionError) as error:
            check = Check(name="syntax", passed=False, detail=f"{name}: {error}")
        checks.append(check)
    return checks
