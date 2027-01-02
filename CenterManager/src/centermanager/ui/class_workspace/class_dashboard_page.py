# -*- coding: utf-8 -*-
"""
ClassDashboardPage - Dashboard for Class Workspace.
"""
import logging
from functools import partial
from typing import Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QScrollArea, QFrame,
    QLabel, QSizePolicy
)

from centermanager.core.data_areas import DataArea
from centermanager.services.class_service import ClassService
from centermanager.services.session_service import SessionService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.ui.page_loading import Read
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import StatisticGrid, SectionHeader, EmptyState, ActivityCard
from centermanager.ui.shared.record_list import RecordList
from centermanager.ui.shared.row_actions import RowAction
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import can
from centermanager.ui.words import event_title

logger = logging.getLogger(__name__)


class ClassDashboardPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS})

    def __init__(
        self,
        class_service: ClassService,
        session_service: SessionService,
        timeline_service: ClassTimelineService,  # <-- thêm
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._session_service = session_service
        self._timeline_service = timeline_service
        # The shell loads the page when it navigates here.
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, SPACING['sm'], 0)
        container_layout.setSpacing(SPACING['xl'])

        # Stats grid
        self.stats_grid = StatisticGrid()
        container_layout.addWidget(self.stats_grid)

        # Upcoming sessions
        upcoming_section = QWidget()
        upcoming_layout = QVBoxLayout(upcoming_section)
        upcoming_layout.setContentsMargins(0, 0, 0, 0)
        upcoming_layout.setSpacing(SPACING['sm'])
        upcoming_header = SectionHeader("Buổi học sắp tới")
        upcoming_layout.addWidget(upcoming_header)
        self.upcoming_label = QLabel("Đang tải…")
        upcoming_layout.addWidget(self.upcoming_label)
        container_layout.addWidget(upcoming_section)

        # Recent Activities
        recent_section = QWidget()
        recent_layout = QVBoxLayout(recent_section)
        recent_layout.setContentsMargins(0, 0, 0, 0)
        recent_layout.setSpacing(SPACING['sm'])
        recent_header = SectionHeader("Hoạt động gần đây")
        recent_layout.addWidget(recent_header)

        self.recent_list = RecordList()
        self.recent_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.recent_list.setMaximumHeight(340)
        recent_layout.addWidget(self.recent_list)
        container_layout.addWidget(recent_section)

        container_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)

    def page_reads(self):
        classes, = yield [Read(self._class_service, "list_classes")]
        if classes is not None:
            ids = [class_obj.id for class_obj in classes]
            yield [
                Read(self._session_service, "get_sessions_for_classes", ids),
                Read(self._timeline_service, "get_timelines_for_classes", ids, limit=5),
            ]

    def refresh(self) -> None:
        try:
            classes = self._class_service.list_classes()
            total = len(classes)
            active = sum(1 for c in classes if c.is_active)
            total_students = sum(
                1
                for class_obj in classes
                for enrollment in (class_obj.enrollments or [])
                if class_obj.is_active
                and enrollment.status == "ACTIVE"
                and enrollment.reconciled_into_enrollment_id is None
            )
            upcoming_sessions = 0
            from datetime import timedelta
            from centermanager.core.clock import get_clock
            today = get_clock().today()
            week_later = today + timedelta(days=7)
            can_view_sessions = can("SessionService.get_sessions_for_classes")
            sessions_by_class = (
                self._session_service.get_sessions_for_classes([c.id for c in classes])
                if can_view_sessions else {}
            )
            for sessions in sessions_by_class.values():
                upcoming_sessions += sum(1 for s in sessions if today <= s.scheduled_date <= week_later and s.status == "Scheduled")

            self.stats_grid.set_metrics([
                {"icon": "class", "label": "Tổng số lớp", "value": str(total), "tone": "primary"},
                {"icon": "check", "label": "Lớp đang học", "value": str(active), "tone": "success"},
                {"icon": "student", "label": "Học sinh đang học", "value": str(total_students), "tone": "info"},
                {"icon": "calendar", "label": "Buổi học trong 7 ngày", "value": str(upcoming_sessions) if can_view_sessions else "—", "tone": "warning"},
            ])

            self.upcoming_label.setText(
                f"{upcoming_sessions} buổi đã lên lịch trong 7 ngày tới."
                if can_view_sessions else "Tài khoản của bạn không có quyền xem buổi học"
            )

            # Recent activities from class timeline
            self._refresh_recent_activities(classes)

        except Exception as e:
            logger.exception("Failed to refresh class dashboard")
            self.stats_grid.set_metrics([
                {"icon": "class", "label": "Tổng số lớp", "value": "0", "tone": "primary"},
                {"icon": "check", "label": "Lớp đang học", "value": "0", "tone": "success"},
                {"icon": "student", "label": "Học sinh đang học", "value": "0", "tone": "info"},
                {"icon": "calendar", "label": "Buổi học trong 7 ngày", "value": "0", "tone": "warning"},
            ])
            self.upcoming_label.setText("Chưa tải được dữ liệu.")

    def _refresh_recent_activities(self, classes) -> None:
        self.recent_list.clear()
        try:
            # Lấy tất cả các lớp và lấy timeline events từ mỗi lớp (giới hạn 5 events mỗi lớp)
            events_by_class = self._timeline_service.get_timelines_for_classes(
                [cls.id for cls in classes], limit=5
            )
            all_events = []
            for cls in classes:
                for ev in events_by_class[cls.id]:
                    all_events.append({
                        'id': ev.id,
                        'class_id': cls.id,
                        'time': ev.created_at,
                        'title': ev.title,
                        'description': ev.description or '',
                        'class_name': cls.name,
                        'event_type': ev.event_type
                    })
            # Sắp xếp theo thời gian giảm dần và lấy 10 mới nhất
            all_events.sort(key=lambda x: x['time'], reverse=True)
            recent = all_events[:10]

            if recent:
                for ev in recent:
                    icon_map = {
                        "ClassCreated": "class",
                        "ClassUpdated": "class",
                        "ClassArchived": "archive",
                        "ClassRestored": "class",
                        "TeacherAssigned": "teacher",
                        "TeacherReplaced": "teacher",
                        "TeacherRemoved": "teacher",
                        "StudentEnrolled": "student",
                        "StudentRemoved": "student",
                        "ScheduleUpdated": "calendar",
                    }
                    icon = icon_map.get(ev['event_type'], "reports")
                    subtitle = f"Lớp {ev['class_name']}"
                    card = ActivityCard(
                        icon=icon,
                        title=event_title(ev['title']),
                        subtitle=subtitle,
                        time=ev['time']
                    )
                    self.recent_list.add_row(
                        card, ev['id'], partial(self._class_actions, ev['class_id'])
                    )
            else:
                empty = EmptyState(
                    title="Chưa có hoạt động nào",
                    description="Thay đổi của các lớp sẽ hiện ở đây."
                )
                self.recent_list.add_row(empty)
        except Exception as e:
            logger.exception("Failed to load recent activities")
            self.recent_list.add_text("Chưa tải được hoạt động")

    def _class_actions(self, class_id: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        return records.class_action(class_id, main=True) if records is not None else []
