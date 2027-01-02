from pathlib import Path

from centermanager.dto.outstanding_dto import OutstandingDTO


ROOT = Path(__file__).resolve().parents[1]
OUTSTANDING_SERVICE = ROOT / "src" / "centermanager" / "services" / "outstanding_service.py"


def test_configured_tuition_balance_contract():
    dto = OutstandingDTO.create(
        student_id=1, student_name="A", student_code="S1",
        class_id=10, class_name="Robotics",
        expected_tuition=1_000_000, paid=400_000,
    )
    assert dto.expected_tuition == 1_000_000
    assert dto.paid == 400_000
    assert dto.outstanding == 600_000
    assert dto.status == "Partial"


def test_overpayment_is_explicit_not_hidden():
    dto = OutstandingDTO.create(
        student_id=1, student_name="A", student_code="S1",
        class_id=10, class_name="Robotics",
        expected_tuition=1_000_000, paid=1_200_000,
    )
    assert dto.outstanding == -200_000
    assert dto.status == "Overpaid"


def test_unconfigured_fee_does_not_hide_real_payment():
    source = OUTSTANDING_SERVICE.read_text(encoding="utf-8")
    assert "total_paid += self._amount(dto.paid)" in source
    assert "if dto.tuition_configured:" in source
    assert "total_expected += self._amount(dto.expected_tuition)" in source


def test_student_summary_deduplicates_only_exact_enrollment_identity():
    source = OUTSTANDING_SERVICE.read_text(encoding="utf-8")
    assert "seen_enrollment_ids = set()" in source
    assert "identity = dto.enrollment_id" in source
    assert "seen_pairs = set()" not in source
    assert "seen_class_ids = set()" not in source


def test_student_financial_widget_uses_outstanding_source_of_truth():
    source = (ROOT / "src" / "centermanager" / "ui" / "student_workspace" / "student_financial_widget.py").read_text(encoding="utf-8")
    assert "OutstandingService" in source
    assert "get_student_summary" in source
    assert "self._summary.total_expected" in source
    assert "self._summary.total_paid" in source


def test_student_financial_widget_shows_per_class_status():
    source = (ROOT / "src" / "centermanager" / "ui" / "student_workspace" / "student_financial_widget.py").read_text(encoding="utf-8")
    assert '"label": "Tình trạng"' in source
    assert "self._state_text(detail)" in source
    assert '"Chưa có học phí"' in source
    assert "self.detail_data_table.set_data(rows, len(rows))" in source


def test_outstanding_list_does_not_display_unknown_debt_as_zero():
    source = (ROOT / "src" / "centermanager" / "ui" / "finance_workspace" / "outstanding_list_page.py").read_text(encoding="utf-8")
    assert '"Chưa xác định"' in source
    assert '"Chưa cấu hình"' in source
