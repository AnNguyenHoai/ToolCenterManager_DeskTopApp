# -*- coding: utf-8 -*-
"""StudentDashboardPage - Dashboard focuses on 'What requires my attention today?'"""
import logging
from functools import partial
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QFrame,
    QLabel, QSizePolicy
)

from centermanager.core.data_areas import DataArea
from centermanager.services.student_dashboard_service import StudentDashboardService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Button, ButtonVariant
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.page_loading import Read
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import (
    StatisticGrid, ActivityCard, WarningBanner,
    EmptyState, SectionHeader
)
from centermanager.ui.shared.record_list import RecordList
from centermanager.ui.shared.row_actions import RowAction
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import restrict
from centermanager.ui.student_workspace.student_list_page import (
    STUDENT_EXPORT_METHOD, STUDENT_IMPORT_METHOD,
)

from centermanager.ui.words import event_sentence, event_title

logger = logging.getLogger(__name__)


class StudentDashboardPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.STUDENTS, DataArea.CLASSES, DataArea.SESSIONS})

    add_student_clicked = Signal()
    import_students_clicked = Signal()
    export_students_clicked = Signal()
    student_selected = Signal(int)

    def __init__(
        self,
        dashboard_service: StudentDashboardService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = dashboard_service
        # The shell loads the page when it navigates here.
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.head_bar = HeadBar()
        self.import_btn = self.head_bar.add(Button("Nhập từ Excel", variant=ButtonVariant.SECONDARY))
        self.import_btn.clicked.connect(self.import_students_clicked.emit)
        self.export_btn = self.head_bar.add(Button("Xuất danh sách", variant=ButtonVariant.SECONDARY))
        self.export_btn.setToolTip("Xuất mọi em đang học ra Excel")
        self.export_btn.clicked.connect(self.export_students_clicked.emit)
        self.add_btn = self.head_bar.add(Button("Thêm học sinh"))
        self.add_btn.clicked.connect(self.add_student_clicked.emit)
        self.set_write_enabled(True)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        self._sections = QVBoxLayout(container)
        self._sections.setContentsMargins(0, 0, SPACING['sm'], 0)
        self._sections.setSpacing(SPACING['xl'])

        self.stats_grid = StatisticGrid()
        self._sections.addWidget(self.stats_grid)
        self.today_container_layout = self._add_section("Hôm nay")
        self.attention_container_layout = self._add_section("Cần bổ sung hồ sơ")
        self.events_container_layout = self._add_section("Sắp tới")

        self.recent_list = RecordList()
        self.recent_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.recent_list.setMaximumHeight(340)
        self._add_section("Hoạt động gần đây").addWidget(self.recent_list)
        self.insights_grid = StatisticGrid()
        self._add_section("Số liệu chung").addWidget(self.insights_grid)

        self._sections.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)

    def _add_section(self, title: str) -> QVBoxLayout:
        """A heading with a layout below it for what the section shows."""
        section = QWidget()
        rows = QVBoxLayout(section)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(SPACING['sm'])
        rows.addWidget(SectionHeader(title))
        content = QVBoxLayout()
        content.setSpacing(SPACING['xs'])
        rows.addLayout(content)
        self._sections.addWidget(section)
        return content

    def set_write_enabled(self, _enabled: bool) -> None:
        """Without edit mode these buttons stay enabled and explain what is missing."""
        self.add_btn.setEnabled(True)
        restrict(self.add_btn, "StudentService.create_student")
        restrict(self.import_btn, STUDENT_IMPORT_METHOD)
        restrict(self.export_btn, STUDENT_EXPORT_METHOD)

    def page_reads(self):
        yield [
            Read(self._service, "get_stats"),
            Read(self._service, "get_today_summary"),
            Read(self._service, "get_quick_insights"),
            Read(self._service, "get_students_requiring_attention", limit=10),
            Read(self._service, "get_upcoming_events"),
            Read(self._service, "list_recent_class_activities", limit=10),
        ]

    def refresh(self) -> None:
        try:
            self._refresh_kpis()
            self._refresh_today_summary()
            self._refresh_insights()
            self._refresh_attention()
            self._refresh_events()
            self._refresh_recent_activities()
        except Exception as e:
            logger.exception("Error refreshing dashboard")

    def _refresh_kpis(self) -> None:
        try:
            stats = self._service.get_stats()
            self.stats_grid.set_metrics([
                {"icon": "student", "label": "Tổng số học sinh", "value": str(stats.total), "tone": "primary"},
                {"icon": "check", "label": "Đang học", "value": str(stats.active), "tone": "success"},
                {"icon": "archive", "label": "Đã lưu trữ", "value": str(stats.archived), "tone": "warning"},
                {"icon": "star", "label": "Mới trong tháng", "value": str(stats.new_this_month), "tone": "info"},
            ])
        except Exception as e:
            logger.exception("Failed to get dashboard stats")

    def _refresh_today_summary(self) -> None:
        self._clear_layout(self.today_container_layout)
        try:
            summary = self._service.get_today_summary()
            birthdays = summary.today_birthdays
            for name, value in (
                ("Buổi học hôm nay", str(summary.today_classes)),
                ("Đánh giá ghi hôm nay", str(summary.today_assessments)),
                ("Sinh nhật hôm nay", ", ".join(birthdays) if birthdays else "Không có"),
                ("Buổi học trong 7 ngày tới", str(summary.upcoming_sessions)),
                ("Hồ sơ cần bổ sung", str(summary.pending_tasks)),
            ):
                line = QWidget()
                row = QHBoxLayout(line)
                row.setContentsMargins(0, 2, 0, 2)
                name_label = set_role(QLabel(name), "quiet")
                name_label.setMinimumWidth(200)
                row.addWidget(name_label)
                row.addWidget(set_role(QLabel(value), "strong"), 1)
                self.today_container_layout.addWidget(line)
        except Exception as e:
            logger.exception("Failed to load today summary")

    def _refresh_insights(self) -> None:
        try:
            insights = self._service.get_quick_insights()
            self.insights_grid.set_metrics([
                {"icon": "reports", "label": "Điểm đánh giá trung bình", "value": f"{insights.avg_assessment_score}/5", "tone": "info"},
                {"icon": "student", "label": "Tuổi trung bình", "value": str(insights.avg_age), "tone": "neutral"},
                {"icon": "student", "label": "Đã có phụ huynh", "value": f"{insights.parent_coverage_rate}%", "tone": "primary"},
            ], columns=3)
        except Exception as e:
            logger.exception("Failed to load insights")

    def _refresh_attention(self) -> None:
        self._clear_layout(self.attention_container_layout)
        try:
            attention = self._service.get_students_requiring_attention(limit=10)
            if attention:
                for item in attention:
                    banner = WarningBanner(
                        message=f"{item.full_name} ({item.student_code}): {event_sentence(item.reason)}",
                        icon="warning",
                        severity="warning",
                        action_text="Mở hồ sơ",
                        action_data=item.student_id
                    )
                    banner.clicked.connect(lambda sid: self.student_selected.emit(sid))
                    self.attention_container_layout.addWidget(banner)
            else:
                empty = set_role(QLabel("Mọi hồ sơ đều đã đủ phụ huynh và đánh giá."), "quiet")
                self.attention_container_layout.addWidget(empty)
        except Exception as e:
            logger.exception("Failed to load attention students")

    def _refresh_events(self) -> None:
        self._clear_layout(self.events_container_layout)
        try:
            events = self._service.get_upcoming_events()
            for ev in events[:10]:
                who = f"{ev.student_name} ({ev.student_code}): " if ev.student_name else ""
                self.events_container_layout.addWidget(
                    QLabel(f"{ev.date:%d/%m/%Y}   {who}{event_sentence(ev.details)}")
                )
            if not events:
                self.events_container_layout.addWidget(
                    set_role(QLabel("Chưa có buổi học hay sinh nhật nào sắp tới."), "quiet")
                )
        except Exception as e:
            logger.exception("Failed to load upcoming events")

    def _refresh_recent_activities(self) -> None:
        self.recent_list.clear()
        try:
            activities = self._service.list_recent_class_activities(limit=10)
            if activities:
                for act in activities:
                    card = ActivityCard(
                        icon="reports",
                        title=event_title(act["title"]),
                        subtitle=f"Lớp {act['class_name']}",
                        time=act["time"]
                    )
                    self.recent_list.add_row(
                        card, act["id"], partial(self._class_actions, act["class_id"])
                    )
            else:
                empty = EmptyState(
                    title="Chưa có hoạt động nào",
                    description="Thay đổi của các lớp sẽ hiện ở đây."
                )
                self.recent_list.add_row(empty)
        except Exception as e:
            logger.exception("Failed to load recent activities")

    def _class_actions(self, class_id: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        return records.class_action(class_id, main=True) if records is not None else []

    def _clear_layout(self, layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            if child.widget():
                child.widget().hide()  # It is only deleted by the next round of events.
                child.widget().deleteLater()