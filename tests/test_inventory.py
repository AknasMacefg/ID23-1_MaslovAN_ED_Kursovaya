import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from app.models.data import DataSet
from app.services.access_metrics import calculate_access_metrics
from app.services.inventory import (
    metadata_for_bytes,
    metadata_for_file,
    redundancy_report,
    version_key,
)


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
                created_at=now - timedelta(days=2),
                responded_at=now - timedelta(days=2) + timedelta(seconds=20),
                first_accessed_at=now - timedelta(days=2) + timedelta(seconds=80),
            ),
            SimpleNamespace(
                created_at=now - timedelta(days=1),
                responded_at=now - timedelta(days=1) + timedelta(seconds=40),
                first_accessed_at=None,
            ),
        ]

        metrics = calculate_access_metrics(requests, days=3, now=now)

        self.assertEqual(metrics["access_requests_count"], 2)
        self.assertEqual(metrics["average_decision_seconds"], 30)
        self.assertEqual(metrics["maximum_decision_seconds"], 40)
        self.assertEqual(metrics["average_first_access_seconds"], 80)
        self.assertEqual(metrics["first_access_count"], 1)
        self.assertEqual(len(metrics["series"]), 3)


if __name__ == "__main__":
    unittest.main()
