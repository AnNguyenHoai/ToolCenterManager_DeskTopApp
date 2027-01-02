# -*- coding: utf-8 -*-
"""Regression contracts for Class Overview and Settlement UX hardening."""
from decimal import Decimal
from pathlib import Path

import pytest

from centermanager.ui.words import money_text, parse_money


ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "centermanager"


def _source(relative: str) -> str:
    return (SRC / relative).read_text(encoding="utf-8")


def test_class_overview_reads_only_active_unreconciled_enrollments():
    repository = _source("repositories/class_repository.py")
    service = _source("services/class_service.py")

    assert "def list_active_with_students" in repository
    assert 'Class.status == "ACTIVE"' in repository
    assert 'enrollment.status == "ACTIVE"' in repository
    assert "enrollment.reconciled_into_enrollment_id.is_(None)" in repository
    assert "selectinload(Class.enrollments).selectinload(Enrollment.student)" in repository
    assert "def get_active_class_overview" in service
    assert '"active_student_count": len(students)' in service


def test_class_workspace_exposes_overview_and_refreshes_it_on_domain_changes():
    shell = _source("ui/class_workspace/class_workspace_shell.py")

    assert "ClassOverviewPage" in shell
    assert '{"id": "overview", "label": "Sĩ số và buổi học"}' in shell
    assert "self.overview_page.class_selected.connect(self._on_class_selected)" in shell
    assert 'elif page_id == "overview":' in shell
    assert 'self.header.set_context("Lớp học", "Sĩ số và buổi học")' in shell
    assert "self.overview_page.refresh()" in shell


def test_class_dashboard_student_kpi_uses_active_unreconciled_enrollments():
    dashboard = _source("ui/class_workspace/class_dashboard_page.py")

    assert "if class_obj.is_active" in dashboard
    assert 'enrollment.status == "ACTIVE"' in dashboard
    assert "enrollment.reconciled_into_enrollment_id is None" in dashboard
    assert "sum(c.student_count for c in classes)" not in dashboard


def test_settlement_uses_numeric_money_editor_and_vnd_formatting():
    page = _source("ui/finance_workspace/financial_settlement_page.py")

    assert "class MoneyLineEdit(QLineEdit)" in page
    assert "QRegularExpressionValidator" in page
    assert "parse_money(self.text())" in page
    assert parse_money("1.200.000") == parse_money("1,200,000 đ") == Decimal("1200000")
    assert parse_money("1.200.000,5") == parse_money("1,200,000.50") == Decimal("1200000.5")
    assert parse_money(" đ") is None
    for wrong in ("1.20.000", "1.2.3", "-", "0.001"):
        with pytest.raises(ValueError):
            parse_money(wrong)
    for amount in ("0", "-45250000", "1200000.5", "987654321098"):
        assert parse_money(money_text(Decimal(amount), exact=True)) == Decimal(amount)
    assert "self.opening_cash = self._money_input(optional=False)" in page
    assert "self.actual_cash = self._money_input(optional=True)" in page
    assert "QDoubleSpinBox" not in page


def test_settlement_layout_has_readable_financial_hierarchy():
    page = _source("ui/finance_workspace/financial_settlement_page.py")

    assert 'self.head_bar.add(set_role(QPushButton("Chốt sổ"), "primary"))' in page
    assert 'group = set_role(QFrame(self), "card")' in page
    assert "setMinimumWidth(820)" not in page, "it must fit 1366 x 768 at 125 % (FEAT-023)"
    assert 'self.comment_edit.setMinimumHeight(72)' in page
    assert 'self._row_label("Cuối kỳ dự kiến", strong=True)' in page
    assert 'self._row_label("Cuối kỳ thực tế", strong=True)' in page
    assert 'self._row_label("Chênh lệch", strong=True)' in page
    assert 'role = "done" if Decimal(str(value)) == 0 else "error"' in page


def test_settlement_business_precision_contract_remains_decimal_backed():
    service = _source("services/financial_settlement_service.py")
    model = _source("models/financial_settlement.py")

    assert '_MONEY_QUANTUM = Decimal("0.01")' in service
    assert "Numeric(14, 2)" in model
    assert "def _calculate(" in service
