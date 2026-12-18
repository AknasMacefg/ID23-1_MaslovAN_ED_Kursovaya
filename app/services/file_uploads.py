from pathlib import Path

from fastapi import UploadFile

MAX_UPLOAD_BYTES = 1024**3
UPLOAD_CHUNK_BYTES = 1024 * 1024

OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class UploadTooLargeError(Exception):
    pass


class InvalidUploadContentError(Exception):
    pass


def validate_upload_content(
    path: Path,
    suffix: str,
) -> None:

    with path.open("rb") as source:
        header = source.read(16)

    # DOCX и XLSX — ZIP-контейнеры.
    if suffix in {".docx", ".xlsx"}:
        if not header.startswith(b"PK\x03\x04"):
            raise InvalidUploadContentError(
                "Файл не соответствует формату Office Open XML"
            )

    # Старые форматы DOC и XLS — OLE Compound File.
    elif suffix in {".doc", ".xls"}:
        if header[:8] != OLE_SIGNATURE:
            raise InvalidUploadContentError(
                "Файл не соответствует формату Office"
            )

    # Проверяем, что текстовые форматы не являются
    # очевидными бинарными файлами.
    elif suffix in {".csv", ".json", ".txt"}:
        if b"\x00" in header:
            raise InvalidUploadContentError(
                "В текстовом файле обнаружены бинарные данные"
            )


def resolve_upload_path(
    file_path: str,
    upload_dir: Path,
) -> Path:

    root = upload_dir.resolve()
    stored_path = Path(file_path)

    # Абсолютные пути запрещены.
    if stored_path.is_absolute():
        raise ValueError("Абсолютный путь к файлу запрещён")

    # Получаем физический путь с учётом символических ссылок.
    candidate = (
        upload_dir.parent.resolve() / stored_path
    ).resolve()

    # Проверяем, что файл физически находится внутри uploads.
    if not candidate.is_relative_to(root) or candidate == root:
        raise ValueError("Выход за пределы каталога загрузок")

    return candidate


async def write_upload_with_limit(
    upload: UploadFile,
    target: Path,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> int:

    total_bytes = 0
    completed = False

    try:
        with target.open("wb") as saved_file:

            while chunk := await upload.read(UPLOAD_CHUNK_BYTES):

                if total_bytes + len(chunk) > max_bytes:
                    raise UploadTooLargeError

                saved_file.write(chunk)
                total_bytes += len(chunk)

        completed = True
        return total_bytes

    finally:

        if not completed and target.exists():
            target.unlink()