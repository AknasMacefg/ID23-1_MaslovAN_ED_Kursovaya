import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arrow import now
from fastapi import HTTPException, requests

from app.api.v1.data import request_access, store_upload
from app.api.v1.governance import router as governance_router
from app.main import handle_http_error
from app.models.data import AccessRequest, DataSet
from app.models.user import User, UserRole
from app.schemas.data import AccessRequestCreate, DataSetListResponse
from app.services.access_control import can_access_without_request
from app.services.access_metrics import calculate_access_metrics
from app.services.access_requests import access_expiration_after_approval
from app.services.file_uploads import MAX_UPLOAD_BYTES, UploadTooLargeError, write_upload_with_limit
from fastapi import HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from app.services.inventory import (
    metadata_for_bytes,
    metadata_for_file,
    redundancy_report,
    version_key,
)
from app.models.data import AccessRequest, DataSet, RequestStatus


class InventoryTests(unittest.TestCase):
    def test_metadata_for_bytes_returns_size_and_sha256(self) -> None:
        metadata = metadata_for_bytes("маршрут".encode("utf-8"))

        self.assertEqual(metadata["size_bytes"], len("маршрут".encode("utf-8")))
        self.assertEqual(
            metadata["checksum_sha256"],
            hashlib.sha256("маршрут".encode("utf-8")).hexdigest(),
        )

    def test_metadata_for_file_reads_original_bytes(self) -> None:
        content = b"shipment,route\n1,North\n"
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "routes.csv"
            path.write_bytes(content)

            metadata = metadata_for_file(path)

        self.assertEqual(metadata["size_bytes"], len(content))
        self.assertEqual(metadata["checksum_sha256"], hashlib.sha256(content).hexdigest())

    def test_redundancy_report_groups_duplicates_versions_and_inactive_data(self) -> None:
        now = datetime.now(timezone.utc)
        old_date = now - timedelta(days=120)
        rows = [
            DataSet(
                id=1,
                name="План v1",
                file_name="plan-v1.csv",
                data_type="csv",
                owner_id=1,
                created_at=old_date,
                size_bytes=100,
                checksum_sha256="a" * 64,
            ),
            DataSet(
                id=2,
                name="План копия",
                file_name="plan-copy.csv",
                data_type="csv",
                owner_id=1,
                created_at=old_date,
                size_bytes=100,
                checksum_sha256="a" * 64,
            ),
            DataSet(
                id=3,
                name="План v2",
                file_name="plan-v2.csv",
                data_type="csv",
                owner_id=1,
                created_at=old_date,
                size_bytes=120,
                checksum_sha256="b" * 64,
            ),
        ]

        report = redundancy_report(rows, inactive_days=90, now=now)

        self.assertEqual(len(report["duplicate_groups"]), 1)
        self.assertEqual(report["duplicate_bytes"], 100)
        self.assertEqual(len(report["version_groups"]), 1)
        self.assertEqual(len(report["inactive_candidates"]), 3)
        self.assertEqual(report["inactive_bytes"], 320)

    def test_version_key_removes_common_version_suffixes(self) -> None:
        self.assertEqual(version_key("schedule v2.xlsx"), "schedule")
        self.assertEqual(version_key("schedule (3).xlsx"), "schedule")


    
    def test_access_metrics_measure_decision_and_first_access_durations(self) -> None:
        now = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)
        requests = [
            SimpleNamespace(
                status=RequestStatus.APPROVED,
                created_at=now - timedelta(days=2),
                responded_at=now - timedelta(days=2) + timedelta(seconds=20),
                first_accessed_at=now - timedelta(days=2) + timedelta(seconds=80),
            ),
            SimpleNamespace(
                status=RequestStatus.APPROVED,
                created_at=now - timedelta(days=1),
                responded_at=now - timedelta(days=1) + timedelta(seconds=40),
                first_accessed_at=None,
            ),
        ]

        metrics = calculate_access_metrics(requests, days=3, now=now)

        self.assertEqual(metrics["access_requests_count"], 2)
        self.assertEqual(metrics["average_decision_seconds"], 30)
        self.assertEqual(metrics["maximum_decision_seconds"], 40)
        self.assertEqual(metrics["average_first_access_seconds"], 60)
        self.assertEqual(metrics["first_access_count"], 1)
        self.assertEqual(len(metrics["series"]), 3)

    def test_catalog_response_redacts_description_and_never_includes_content(self) -> None:
        data_set = DataSet(
            id=3,
            name="Маршруты",
            data_type="csv",
            description="Закрытое описание",
            content="секретное содержимое",
            owner_id=7,
            created_at=datetime.now(timezone.utc),
            size_bytes=10,
            classification="internal",
            is_archived=False,
        )

        response = DataSetListResponse.from_data_set(
            data_set,
            has_access=False,
            owner_display_name="owner",
        )

        self.assertIsNone(response.description)
        self.assertEqual(response.owner_display_name, "owner")
        self.assertNotIn("content", response.model_dump())
        self.assertFalse(response.has_access)

    def test_catalog_response_includes_description_only_for_users_with_access(self) -> None:
        data_set = DataSet(
            id=3,
            name="Маршруты",
            data_type="csv",
            description="Описание для владельца",
            content="секретное содержимое",
            owner_id=7,
            created_at=datetime.now(timezone.utc),
            size_bytes=10,
            classification="internal",
            is_archived=False,
        )

        response = DataSetListResponse.from_data_set(data_set, has_access=True)

        self.assertEqual(response.description, "Описание для владельца")
        self.assertNotIn("content", response.model_dump())
        self.assertTrue(response.has_access)

    def test_data_owner_only_has_implicit_access_to_owned_data(self) -> None:
        data_set = DataSet(id=3, owner_id=7)
        owner = User(id=7, role=UserRole.DATA_OWNER)
        other_owner = User(id=8, role=UserRole.DATA_OWNER)
        admin = User(id=9, role=UserRole.ADMIN)

        self.assertTrue(can_access_without_request(data_set, owner))
        self.assertFalse(can_access_without_request(data_set, other_owner))
        self.assertTrue(can_access_without_request(data_set, admin))

    def test_access_duration_starts_when_request_is_approved(self) -> None:
        created_at = datetime(2026, 11, 24, 9, tzinfo=timezone.utc)
        approved_at = datetime(2026, 11, 25, 16, tzinfo=timezone.utc)
        old_submission_based_expiry = created_at + timedelta(minutes=10)

        expiry = access_expiration_after_approval(
            requested_duration_minutes=10,
            created_at=created_at,
            legacy_access_until=old_submission_based_expiry,
            approved_at=approved_at,
        )

        self.assertEqual(expiry, approved_at + timedelta(minutes=10))
        self.assertGreater(expiry, approved_at)

    def test_upload_limit_is_one_gibibyte(self) -> None:
        self.assertEqual(MAX_UPLOAD_BYTES, 1024**3)


class UploadLimitTests(unittest.IsolatedAsyncioTestCase):
    class ChunkedUpload:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = iter(chunks)
            self.filename = "upload.txt"

        async def read(self, _: int) -> bytes:
            return next(self.chunks, b"")

    async def test_accepts_file_at_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "upload.txt"
            size = await write_upload_with_limit(
                self.ChunkedUpload([b"abc", b"de"]),
                target,
                max_bytes=5,
            )

            self.assertEqual(size, 5)
            self.assertEqual(target.read_bytes(), b"abcde")

    async def test_removes_partial_file_when_limit_is_exceeded(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "upload.txt"

            with self.assertRaises(UploadTooLargeError):
                await write_upload_with_limit(
                    self.ChunkedUpload([b"abc", b"def"]),
                    target,
                    max_bytes=5,
                )

            self.assertFalse(target.exists())

    async def test_store_upload_returns_413_for_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            upload_dir = Path(temp_dir)
            with patch("app.api.v1.data.UPLOAD_DIR", upload_dir):
                with patch(
                    "app.api.v1.data.write_upload_with_limit",
                    side_effect=UploadTooLargeError,
                ):
                    with self.assertRaises(HTTPException) as raised:
                        await store_upload(
                            self.ChunkedUpload([b"abc"]),
                            data_type="text",
                        )

            self.assertEqual(raised.exception.status_code, 413)
            self.assertEqual(list(upload_dir.iterdir()), [])


class RequestAndAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_statistics_role_gate_rejects_non_admin_and_non_auditor(self) -> None:
        route = next(
            route for route in governance_router.routes
            if getattr(route, "path", None) == "/statistics"
        )
        role_gate = next(
            dependency.call
            for dependency in route.dependant.dependencies
            if dependency.name == "_"
        )

        with self.assertRaises(HTTPException) as raised:
            await role_gate(current_user=User(id=3, role=UserRole.DATA_OWNER))

        self.assertEqual(raised.exception.status_code, 403)
        self.assertIsNotNone(await role_gate(current_user=User(id=1, role=UserRole.ADMIN)))
        self.assertIsNotNone(await role_gate(current_user=User(id=2, role=UserRole.AUDITOR)))

    async def test_existing_pending_request_blocks_duplicate_submission(self) -> None:
        data_set = DataSet(id=8, name="Маршруты", owner_id=1)
        fake_db = SimpleNamespace(
            get=AsyncMock(return_value=data_set),
            scalar=AsyncMock(
                return_value=AccessRequest(id=9, data_id=8, user_id=2, reason="Уже подана")
            ),
        )

        with self.assertRaises(HTTPException) as raised:
            await request_access(
                8,
                AccessRequestCreate(reason="Повтор", requested_duration_minutes=10),
                fake_db,
                User(id=2, role=UserRole.USER),
            )

        self.assertEqual(raised.exception.status_code, 409)

    async def test_browser_http_errors_return_localized_error_pages(self) -> None:
        def make_request(path: str, accept: str) -> Request:
            return Request({
                "type": "http",
                "method": "GET",
                "path": path,
                "headers": [(b"accept", accept.encode("ascii"))],
                "query_string": b"",
                "server": ("test", 80),
                "client": ("test", 1),
                "scheme": "http",
                "root_path": "",
            })

        not_found = await handle_http_error(
            make_request("/missing", "text/html"),
            StarletteHTTPException(status_code=404),
        )
        forbidden = await handle_http_error(
            make_request("/api/v1/statistics", "text/html"),
            StarletteHTTPException(status_code=403),
        )
        api_error = await handle_http_error(
            make_request("/api/v1/statistics", "application/json"),
            StarletteHTTPException(status_code=403, detail="Недостаточно прав"),
        )

        self.assertEqual(not_found.status_code, 404)
        self.assertEqual(Path(not_found.path).name, "404.html")
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(Path(forbidden.path).name, "403.html")
        self.assertEqual(api_error.status_code, 403)
        self.assertEqual(api_error.body.decode("utf-8"), '{"detail":"Недостаточно прав"}')


if __name__ == "__main__":
    unittest.main()
