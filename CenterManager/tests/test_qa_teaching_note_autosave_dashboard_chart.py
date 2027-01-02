"""Finance Dashboard presentation."""
from types import SimpleNamespace

from centermanager.ui.shared.chart_card import format_compact_amount, ChartWidget
from centermanager.services.finance_dashboard_service import FinanceDashboardService


def test_dashboard_chart_compact_ticks_do_not_truncate_large_vnd_amounts(qapp):
    assert format_compact_amount(24_968_794) == "25.0M"
    assert format_compact_amount(10_700_000) == "10.7M"
    assert format_compact_amount(525_000) == "525.0K"
    assert format_compact_amount(0) == "0"
    chart = ChartWidget("bar")
    chart.setData([("Bank In", 24_968_794), ("Cash In", 10_700_000)], ["#1976d2"])
    assert "24,968,794 VND" in chart.toolTip()
    assert "10,700,000 VND" in chart.toolTip()


def test_dashboard_cash_and_bank_are_exactly_the_selected_period_receipts():
    comparison = FinanceDashboardService._build_cash_vs_bank(
        {"Bank": 24_968_794, "Cash": 10_700_000},
        {"Bank": 0, "Cash": 0},
    )
    assert sum(bucket["income"] for bucket in comparison.values()) == 35_668_794
    assert sum(bucket["expense"] for bucket in comparison.values()) == 0


def test_dashboard_zero_realized_expense_is_not_silently_treated_as_full_ledger():
    from centermanager.ui.finance_workspace.finance_dashboard_page import (
        FinanceDashboardPage,
    )
    observed = FinanceDashboardPage._dashboard_scope_text({
        "period_configured": True,
        "revenue_period": 35_668_794,
        "expense_period": 0,
    })
    assert "Paid/Completed" in observed
    assert "review Expense status and dates" in observed.lower() or "review expense status and dates" in observed.lower()
    assert "ALL Enrollment wallets" in observed
    no_period = FinanceDashboardPage._dashboard_scope_text({
        "period_configured": False, "revenue_period": 0, "expense_period": 0,
    })
    assert "No paid expense counted" not in no_period
