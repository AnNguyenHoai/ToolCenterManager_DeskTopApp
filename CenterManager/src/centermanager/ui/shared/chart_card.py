# src/centermanager/ui/shared/chart_card.py
# -*- coding: utf-8 -*-
from decimal import Decimal
from typing import Optional, List, Tuple
from PySide6.QtCore import Qt, QRectF
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget
from PySide6.QtGui import QPainter, QColor, QPen, QBrush, QFont, QFontMetrics

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import COLORS, SPACING, TYPOGRAPHY
from centermanager.ui.words import money_text

# One after the other for the bars and the pieces of a chart.
CHART_COLORS = (
    "action_primary", "brand_orange_500", "state_success", "brand_blue_300", "state_danger",
    "gray_500", "brand_orange_300", "gray_300",
)


def _font(strong: bool = False) -> QFont:
    font = QFont(QApplication.font())
    font.setPixelSize(TYPOGRAPHY["caption"])
    font.setWeight(QFont.Weight.DemiBold if strong else QFont.Weight.Normal)
    return font


class ChartCard(QFrame):
    """A card that displays a bar chart or pie chart with improved styling."""
    def __init__(
        self,
        title: str,
        chart_type: str = "bar",  # "bar" or "pie"
        parent: Optional[QWidget] = None,
        *,
        money: bool = False,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._chart_type = chart_type
        self._data: List[Tuple[str, float]] = []
        self._colors = [COLORS[name] for name in CHART_COLORS]
        set_role(self, "card")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(220)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*[SPACING['lg']] * 4)
        layout.setSpacing(SPACING['xs'])

        title_label = set_role(QLabel(title), "strong")
        title_label.setWordWrap(True)
        layout.addWidget(title_label)

        self.chart_widget = ChartWidget(self._chart_type, money=money)
        self.chart_widget.setData(self._data, self._colors)
        layout.addWidget(self.chart_widget)

    def set_data(self, data: List[Tuple[str, float]]) -> None:
        self._data = data
        self.chart_widget.setData(data, self._colors)
        self.chart_widget.update()


def format_compact_amount(value: float) -> str:
    """Short amounts that fit narrow chart axes: 1,2 tỷ, 3,4 tr, 500 N."""
    amount = float(value)
    sign = "-" if amount < 0 else ""
    absolute = abs(amount)
    if absolute >= 1_000_000_000:
        return f"{sign}{absolute / 1_000_000_000:.1f} tỷ".replace(".", ",")
    if absolute >= 1_000_000:
        return f"{sign}{absolute / 1_000_000:.1f} tr".replace(".", ",")
    if absolute >= 1_000:
        return f"{sign}{absolute / 1_000:.1f} N".replace(".", ",")
    return f"{amount:,.0f}"


class ChartWidget(QWidget):
    def __init__(self, chart_type: str = "bar", parent: Optional[QWidget] = None, *, money: bool = False) -> None:
        super().__init__(parent)
        self._chart_type = chart_type
        self._money = money
        self._data: List[Tuple[str, float]] = []
        self._colors: List[str] = []
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def setData(self, data: List[Tuple[str, float]], colors: List[str]) -> None:
        # Money arrives as Decimal; only the drawing is done in float.
        self._data = [(label, float(value)) for label, value in data]
        self._colors = colors
        self.setToolTip("\n".join(
            f"{label}: {money_text(Decimal(value)) if self._money else value}" for label, value in data
        ))
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        if self._chart_type == "bar":
            # Reserve enough room for short ticks and x-axis category labels.
            chart_rect = rect.adjusted(56, 25, -24, -35)
        else:
            chart_rect = rect.adjusted(30, 30, -30, -30)

        if not self._data:
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Chưa có dữ liệu")
            return

        if self._chart_type == "bar":
            self._draw_bar_chart(painter, chart_rect)
        elif self._chart_type == "pie":
            self._draw_pie_chart(painter, chart_rect)

    def _draw_bar_chart(self, painter: QPainter, rect: QRectF) -> None:
        if not self._data:
            return

        # Sort data by value descending for better visual
        sorted_data = sorted(self._data, key=lambda x: x[1], reverse=True)
        n = len(sorted_data)
        if n == 0:
            return

        max_val = max(v for _, v in sorted_data) * 1.2
        if max_val == 0:
            max_val = 1

        # Bar width with spacing
        bar_spacing = rect.width() / (n * 1.8)
        bar_width = bar_spacing * 0.7
        if bar_width < 10:
            bar_width = 10

        # Draw axes
        painter.setPen(QPen(QColor(COLORS['text_secondary']), 1))
        painter.drawLine(rect.x(), rect.y() + rect.height(), rect.x() + rect.width(), rect.y() + rect.height())
        painter.drawLine(rect.x(), rect.y(), rect.x(), rect.y() + rect.height())

        # Draw bars
        for i, (label, value) in enumerate(sorted_data):
            x = rect.x() + i * bar_spacing + (bar_spacing - bar_width) / 2
            height = (value / max_val) * rect.height()
            y = rect.y() + rect.height() - height
            color = QColor(self._colors[i % len(self._colors)])
            painter.fillRect(QRectF(x, y, bar_width, height), color)

            # Draw value on top of bar
            painter.setPen(QPen(QColor(COLORS['text_primary']), 1))
            painter.setFont(_font(strong=True))
            value_text = format_compact_amount(value)
            fm = QFontMetrics(painter.font())
            text_width = fm.horizontalAdvance(value_text)
            painter.drawText(QRectF(x + (bar_width - text_width) / 2, y - 18, text_width, 16),
                             Qt.AlignmentFlag.AlignCenter, value_text)

            # Draw label below x-axis
            painter.setPen(QPen(QColor(COLORS['text_secondary']), 1))
            painter.setFont(_font())
            fm = QFontMetrics(painter.font())
            label_str = str(label)
            label_text = fm.elidedText(label_str, Qt.TextElideMode.ElideRight, int(bar_spacing))
            label_width = fm.horizontalAdvance(label_text)
            painter.drawText(QRectF(x + (bar_width - label_width) / 2, rect.y() + rect.height() + 4, label_width, 16),
                             Qt.AlignmentFlag.AlignCenter, label_text)

        # Draw y-axis labels
        painter.setPen(QPen(QColor(COLORS['text_secondary']), 1))
        painter.setFont(_font())
        for tick in range(5):
            y_val = max_val * tick / 4
            y_pos = rect.y() + rect.height() - (y_val / max_val) * rect.height()
            painter.drawText(
                QRectF(rect.x() - 53, y_pos - 8, 47, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                format_compact_amount(y_val),
            )
            painter.drawLine(rect.x() - 4, y_pos, rect.x(), y_pos)

    def _draw_pie_chart(self, painter: QPainter, rect: QRectF) -> None:
        total = sum(v for _, v in self._data)
        if total <= 0:
            painter.setPen(QPen(QColor(COLORS['text_secondary']), 1))
            painter.setFont(_font())
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Chưa có dữ liệu")
            return

        start_angle = 0
        legend_rect = QRectF(rect.x() + rect.width() * 0.65, rect.y(),
                             rect.width() * 0.3, rect.height())

        # Draw pie
        pie_rect = QRectF(rect.x(), rect.y(),
                          min(rect.width() * 0.6, rect.height()),
                          min(rect.width() * 0.6, rect.height()))
        # Sửa lỗi: tính lại center bằng setX
        center = rect.center()
        center.setX(center.x() - rect.width() * 0.1)
        pie_rect.moveCenter(center)

        for i, (label, value) in enumerate(self._data):
            angle = (value / total) * 360 * 16  # 1/16 degree
            color = QColor(self._colors[i % len(self._colors)])
            painter.setBrush(QBrush(color))
            painter.setPen(QPen(Qt.PenStyle.NoPen))
            painter.drawPie(pie_rect, int(start_angle), int(angle))
            start_angle += angle

        # Draw legend
        legend_y = legend_rect.y()
        for i, (label, value) in enumerate(self._data):
            color = QColor(self._colors[i % len(self._colors)])
            painter.setBrush(QBrush(color))
            painter.setPen(QPen(Qt.PenStyle.NoPen))
            painter.drawRect(QRectF(legend_rect.x(), legend_y, 12, 12))

            painter.setPen(QPen(QColor(COLORS['text_secondary']), 1))
            painter.setFont(_font())
            percent = (value / total) * 100
            label_str = str(label)
            legend_text = f"{label_str} ({percent:.1f}%)"
            painter.drawText(QRectF(legend_rect.x() + 16, legend_y - 2, legend_rect.width() - 16, 16),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, legend_text)
            legend_y += 20

        # Draw total value in center
        painter.setPen(QPen(QColor(COLORS['text_primary']), 1))
        painter.setFont(_font(strong=True))
        painter.drawText(pie_rect, Qt.AlignmentFlag.AlignCenter, f"Tổng\n{format_compact_amount(total)}")
