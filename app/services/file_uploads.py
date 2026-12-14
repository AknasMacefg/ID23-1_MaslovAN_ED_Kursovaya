from pathlib import Path

from fastapi import UploadFile

MAX_UPLOAD_BYTES = 1024**3
UPLOAD_CHUNK_BYTES = 1024 * 1024


class UploadTooLargeError(Exception):
    pass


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
