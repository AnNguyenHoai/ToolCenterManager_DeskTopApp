from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE_PATH = ROOT / "src" / "centermanager" / "services" / "attendance_service.py"
UI_PATH = ROOT / "src" / "centermanager" / "ui" / "session" / "session_attendance_widget.py"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_att_03_canonical_sheet_service_requires_exact_roster_but_legacy_batch_stays_compatible():
    service = _source(SERVICE_PATH)
    save_source = service.split("def save_session_attendance", 1)[1].split(
        '@require_permission("attendance.create")\n    def batch_update_attendance', 1
    )[0]
    batch_source = service.split("def batch_update_attendance", 1)[1].split(
        "def _get_roster_for_session", 1
    )[0]
    assert "_get_roster_for_session" in save_source
    assert "payload_ids != roster_ids" in save_source
    assert "_save_session_attendance_atomic" in save_source
    assert "_get_roster_for_session" not in batch_source
    assert "_save_session_attendance_atomic" in batch_source


def test_att_03_preserves_existing_attendance_status_domain():
    service = _source(SERVICE_PATH)
    ui = _source(UI_PATH)
    assert "AttendanceStatus.PRESENT.value" in service
    assert "AttendanceStatus.choices()" in ui
    # The unmarked row of the sheet is not a persisted domain status: service validation remains authoritative.
    assert 'self._validate_status(str(raw.get("status", "")))' in service
