# -*- coding: utf-8 -*-
"""
StudentReportGenerator - builds a PDF report for a single student.
Vietnamese localization.
"""
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from PIL import Image as PictureFile
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Image, SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from centermanager.core.clock import get_clock
from centermanager.core.paths import get_paths
from centermanager.dto.student_report_dto import ReportStudent, StudentReportData
from centermanager.export.pdf import PDF_BUILD_LOCK, plain
from centermanager.services.student_report_data import StudentReportDataService

logger = logging.getLogger(__name__)

_UNKNOWN_TUITION = "Chưa xác định"
_ENROLLMENT_STATES = {"ACTIVE": "Đang học", "COMPLETED": "Đã xong", "WITHDRAWN": "Đã nghỉ"}


def register_vietnamese_font() -> str:
    """
    Tìm font hỗ trợ tiếng Việt trên hệ thống và đăng ký với ReportLab.
    Trả về tên font đã đăng ký, hoặc 'Helvetica' nếu không tìm thấy.
    """
    font_paths = []
    if sys.platform == 'win32':
        font_paths = [
            os.path.join(os.environ.get('WINDIR', 'C:/Windows'), 'Fonts', 'arial.ttf'),
            os.path.join(os.environ.get('WINDIR', 'C:/Windows'), 'Fonts', 'times.ttf'),
        ]
    elif sys.platform == 'darwin':
        font_paths = [
            '/Library/Fonts/Arial.ttf',
            '/System/Library/Fonts/Supplemental/Arial.ttf',
            '/Library/Fonts/Times New Roman.ttf',
        ]
    else:  # Linux
        font_paths = [
            '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
            '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf',
            '/usr/share/fonts/truetype/msttcorefonts/Arial.ttf',
        ]

    for path in font_paths:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont('VietnameseFont', path))
                return 'VietnameseFont'
            except Exception:
                continue
    # Fallback
    logger.warning("Không tìm thấy font hỗ trợ tiếng Việt, sử dụng Helvetica mặc định.")
    return 'Helvetica'


class StudentReportGenerator:
    """Collects the data of a report through local services and prints it."""

    def __init__(
        self,
        student_service,
        parent_service,
        attendance_service,
        session_service,
        student_note_service,
        outstanding_service,
        income_service,
    ) -> None:
        self._student_service = student_service
        self._data_service = StudentReportDataService(
            student_service,
            parent_service,
            attendance_service,
            session_service,
            student_note_service,
            outstanding_service,
            income_service,
        )

    def generate(self, student_id: int, output_path: Optional[Path] = None) -> Path:
        if output_path is None:
            report_dir = get_paths().student_profile_dir
            report_dir.mkdir(parents=True, exist_ok=True)
            student = self._student_service.get_student_with_relations(student_id)
            safe_name = student.full_name.replace(" ", "").replace("/", "_")
            filename = f"{student.student_code}_{safe_name}_{get_clock().now().strftime('%Y%m%d')}.pdf"
            output_path = report_dir / filename

        data = self._data_service.get_student_report_data(student_id)
        write_student_report(output_path, data, _local_photo(data.student))
        logger.info(f"Student report generated: {output_path}")
        return output_path


def _local_photo(student: ReportStudent) -> Optional[Path]:
    profile_image_path = getattr(student, 'profile_image_path', None)
    if not profile_image_path:
        return None
    image_path = Path(profile_image_path)
    if not image_path.is_absolute():
        image_path = get_paths().attachment_dir / image_path
    return image_path


def _is_readable_picture(image_path: Path) -> bool:
    # ReportLab reads the pixels only while it builds the document, where a damaged
    # picture would end the whole report.
    try:
        with PictureFile.open(image_path) as picture:
            picture.load()
        return True
    except Exception:
        logger.warning("Unable to embed student profile image: %s", image_path)
        return False


def write_student_report(
    output_path: Path, data: StudentReportData, image_path: Optional[Path] = None
) -> None:
    """Print the report. Reads nothing but its arguments, so any thread may call it."""
    with PDF_BUILD_LOCK:
        _build_pdf(output_path, data, image_path)


def _build_pdf(output_path: Path, data: StudentReportData, image_path: Optional[Path]) -> None:
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        rightMargin=2 * cm,
        leftMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
    )

    font_name = register_vietnamese_font()
    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        "Title",
        parent=styles["Heading1"],
        fontSize=18,
        alignment=1,
        spaceAfter=12,
        fontName=font_name,
    )
    heading_style = ParagraphStyle(
        "Heading",
        parent=styles["Heading2"],
        fontSize=14,
        spaceAfter=8,
        spaceBefore=12,
        fontName=font_name,
    )
    subheading_style = ParagraphStyle(
        "Subheading",
        parent=styles["Heading3"],
        fontSize=12,
        spaceAfter=6,
        spaceBefore=8,
        fontName=font_name,
    )
    normal_style = styles["Normal"]
    normal_style.fontSize = 10
    normal_style.leading = 14
    normal_style.fontName = font_name

    story = []

    # ---- Header ----
    header_data = [
        [Paragraph("AN TECHKIDS", title_style)],
        [Paragraph("HỒ SƠ HỌC SINH", title_style)],
        [Paragraph(f"Ngày xuất: {get_clock().now().strftime('%d/%m/%Y %H:%M')}", normal_style)],
    ]
    header_table = Table(header_data, colWidths=[doc.width])
    header_table.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 0.5 * cm))

    # ---- Section 1: Thông tin học sinh ----
    story.append(Paragraph("THÔNG TIN HỌC SINH", heading_style))
    student = data.student
    parents = data.parents

    # Optional profile image. A missing/corrupt image must never prevent
    # the latest report from being generated.
    if image_path is not None and image_path.exists() and _is_readable_picture(image_path):
        story.append(Image(str(image_path), width=3.0 * cm, height=3.0 * cm))
        story.append(Spacer(1, 0.25 * cm))

    profile_items = [
        ("Mã học sinh", student.student_code),
        ("Họ và tên", student.full_name),
        ("Giới tính", student.gender or ""),
        ("Ngày sinh", student.date_of_birth.strftime("%d/%m/%Y") if student.date_of_birth else ""),
        ("Trạng thái", student.status or ""),
        ("Ngày nhập học", student.enrollment_date.strftime("%d/%m/%Y") if student.enrollment_date else ""),
    ]

    current_class = data.current_class
    if current_class:
        profile_items.append(("Lớp hiện tại", current_class.name))
        profile_items.append(("Giáo viên", current_class.teacher))
    else:
        profile_items.append(("Lớp hiện tại", ""))
        profile_items.append(("Giáo viên", ""))

    half = len(profile_items) // 2 + len(profile_items) % 2
    profile_table_data = []
    for i in range(half):
        left = profile_items[i] if i < len(profile_items) else ("", "")
        right = profile_items[i + half] if i + half < len(profile_items) else ("", "")
        profile_table_data.append([left[0], left[1], right[0], right[1]])

    profile_table = Table(profile_table_data, colWidths=[2.5 * cm, 4 * cm, 2.5 * cm, 4 * cm])
    profile_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font_name),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("LINEBELOW", (0, 0), (-1, 0), 1, colors.grey),
            ]
        )
    )
    story.append(profile_table)
    story.append(Spacer(1, 0.2 * cm))

    story.append(Paragraph("THÔNG TIN PHỤ HUYNH / NGƯỜI GIÁM HỘ", subheading_style))
    if parents:
        parent_rows = [["Họ tên", "Quan hệ", "Số điện thoại", "Email", "Liên hệ chính"]]
        for parent in parents:
            parent_rows.append([
                parent.name or "",
                parent.relationship,
                parent.phone or "",
                parent.email or "",
                "Có" if parent.is_primary_contact else "",
            ])
        parent_table = Table(parent_rows, colWidths=[3*cm, 2.5*cm, 3*cm, 3.5*cm, 2*cm])
        parent_table.setStyle(TableStyle([
            ("FONTNAME", (0,0), (-1,-1), font_name),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("BACKGROUND", (0,0), (-1,0), colors.lightgrey),
            ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
            ("VALIGN", (0,0), (-1,-1), "TOP"),
        ]))
        story.append(parent_table)
    else:
        story.append(Paragraph("Chưa có thông tin phụ huynh / người giám hộ.", normal_style))
    story.append(Spacer(1, 0.3 * cm))

    # ---- Section 2: Tình hình học tập ----
    story.append(Paragraph("TÌNH HÌNH HỌC TẬP", heading_style))
    academic_items = []
    if current_class:
        academic_items.append(("Lớp hiện tại", current_class.name))
    else:
        academic_items.append(("Lớp hiện tại", "Chưa có lớp"))
    academic_items.append(("Số buổi đã học", str(data.total_sessions)))
    academic_items.append(("Số buổi còn lại", "Chưa xác định"))
    academic_items.append(("Tỷ lệ chuyên cần", f"{data.attendance_rate:.1f}%"))

    if data.latest_attendances:
        latest = data.latest_attendances[0]
        academic_items.append(("Trạng thái gần nhất", latest.status))
        academic_items.append(("Buổi học gần nhất", latest.session_title))
    else:
        academic_items.append(("Trạng thái gần nhất", "Chưa có dữ liệu"))
        academic_items.append(("Buổi học gần nhất", ""))

    academic_items.append(("Tình trạng học tập", student.status or ""))

    academic_table_data = []
    for i in range(0, len(academic_items), 2):
        left = academic_items[i] if i < len(academic_items) else ("", "")
        right = academic_items[i + 1] if i + 1 < len(academic_items) else ("", "")
        academic_table_data.append([left[0], left[1], right[0], right[1]])

    academic_table = Table(academic_table_data, colWidths=[3 * cm, 4 * cm, 3 * cm, 4 * cm])
    academic_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font_name),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("LINEBELOW", (0, 0), (-1, 0), 1, colors.grey),
            ]
        )
    )
    story.append(academic_table)
    story.append(Spacer(1, 0.2 * cm))

    story.append(Paragraph("TỔNG QUAN GHI DANH", subheading_style))
    enrollment_rows = [["Lớp", "Khóa học", "Bắt đầu", "Kết thúc", "Trạng thái"]]
    for enrollment in data.active_enrollments + data.completed_enrollments + data.withdrawn_enrollments:
        enrollment_rows.append([
            enrollment.class_name,
            enrollment.course,
            enrollment.start_date.strftime("%d/%m/%Y") if enrollment.start_date else "",
            enrollment.end_date.strftime("%d/%m/%Y") if enrollment.end_date else "",
            enrollment.status or "",
        ])
    if len(enrollment_rows) > 1:
        enrollment_table = Table(enrollment_rows, colWidths=[3*cm, 3*cm, 2.2*cm, 2.2*cm, 2.4*cm])
        enrollment_table.setStyle(TableStyle([
            ("FONTNAME", (0,0), (-1,-1), font_name),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("BACKGROUND", (0,0), (-1,0), colors.lightgrey),
            ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
            ("VALIGN", (0,0), (-1,-1), "TOP"),
        ]))
        story.append(enrollment_table)
    else:
        story.append(Paragraph("Chưa có lịch sử ghi danh.", normal_style))

    latest_assessment = data.latest_assessment
    story.append(Paragraph("ĐÁNH GIÁ GẦN NHẤT", subheading_style))
    if latest_assessment:
        assessment_items = [
            ("Ngày", latest_assessment.assessment_date.strftime("%d/%m/%Y") if latest_assessment.assessment_date else ""),
            ("Loại", latest_assessment.assessment_type or ""),
            ("Điểm tổng", str(latest_assessment.overall_score) if latest_assessment.overall_score is not None else ""),
            ("Điểm mạnh", latest_assessment.strengths or ""),
            ("Cần cải thiện", latest_assessment.improvements or ""),
            ("Mục tiêu tiếp theo", latest_assessment.next_goal or ""),
            ("Nhận xét giáo viên", latest_assessment.teacher_comment or ""),
        ]
        for label, value in assessment_items:
            if value:
                story.append(Paragraph(f"<b>{label}:</b> {plain(value)}", normal_style))
    else:
        story.append(Paragraph("Chưa có đánh giá.", normal_style))
    story.append(Spacer(1, 0.3 * cm))

    # ---- Section 3: Thông tin học phí ----
    tuition = data.tuition
    if tuition is not None:
        story.append(Paragraph("THÔNG TIN HỌC PHÍ", heading_style))
        cell_style = ParagraphStyle("Cell", parent=normal_style, fontSize=7.5, leading=10)
        rows = [[
            Paragraph(title, cell_style) for title in (
                "Lớp", "Học phí phát sinh", "Tiền đã đóng", "Giảm giá", "Đã hoàn", "Chuyển lớp",
                "Còn nợ", "Trả trước",
            )
        ]]
        for line in tuition.lines:
            state = _ENROLLMENT_STATES.get(line.status, line.status or "")
            since = f" từ {line.start_date:%d/%m/%Y}" if line.start_date else ""
            rows.append([
                Paragraph(f"{plain(line.class_name)}<br/>({state}{since})", cell_style),
                *(
                    Paragraph(_UNKNOWN_TUITION if amount is None else f"{amount:,.0f}", cell_style)
                    for amount in (
                        line.accrued, line.money, line.discount, line.refunded, line.transferred,
                        line.owed, line.prepaid,
                    )
                ),
            ])
        if tuition.lines:
            tuition_table = Table(rows, colWidths=[3.4 * cm] + [1.94 * cm] * 7, repeatRows=1)
            tuition_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]))
            story.append(tuition_table)
            story.append(Paragraph(
                "Đơn vị: VND. Học phí phát sinh tính theo các buổi đã học và đã trừ giảm giá của "
                "hợp đồng. Còn nợ hoặc trả trước = học phí phát sinh − (tiền đã đóng + giảm giá "
                "− đã hoàn + chuyển lớp).",
                cell_style,
            ))
        else:
            story.append(Paragraph("Chưa có học phí.", normal_style))
        unknown = sum(1 for line in tuition.lines if line.accrued is None)
        if unknown:
            story.append(Paragraph(
                f"Có {unknown} ghi danh chưa xác định học phí, không nằm trong hai dòng tổng.",
                normal_style,
            ))
        story.append(Paragraph(f"Tổng còn nợ: {tuition.total_owed:,.0f} VND", normal_style))
        story.append(Paragraph(f"Tổng trả trước: {tuition.total_prepaid:,.0f} VND", normal_style))
        if tuition.last_payment_date:
            story.append(Paragraph(
                f"Đóng học phí gần nhất: {tuition.last_payment_date:%d/%m/%Y}"
                f" ({plain(tuition.last_payment_method or '')})",
                normal_style,
            ))
        story.append(Spacer(1, 0.3 * cm))

    # ---- Section 4: Điểm danh gần đây ----
    story.append(Paragraph("ĐIỂM DANH GẦN ĐÂY", heading_style))
    latest_attendances = data.latest_attendances
    if latest_attendances:
        att_table_data = [["Ngày", "Trạng thái", "Giáo viên", "Ghi chú"]]
        for att in latest_attendances:
            att_table_data.append([
                att.session_date.strftime("%d/%m/%Y") if att.session_date else "",
                att.status,
                att.teacher,
                att.note,
            ])
        att_table = Table(att_table_data, colWidths=[2.5 * cm, 2.5 * cm, 3 * cm, 4 * cm])
        att_table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), font_name),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 2),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ]
            )
        )
        story.append(att_table)
    else:
        story.append(Paragraph("Chưa có dữ liệu điểm danh", normal_style))
    story.append(Spacer(1, 0.3 * cm))

    # ---- Section 5: Nhận xét của giáo viên ----
    story.append(Paragraph("NHẬN XÉT CỦA GIÁO VIÊN", heading_style))
    latest_notes = data.latest_notes
    if latest_notes:
        for note in latest_notes:
            story.append(
                Paragraph(
                    f"<b>{plain(note.note_type)}</b> - {note.created_at.strftime('%d/%m/%Y')}",
                    subheading_style,
                )
            )
            story.append(Paragraph(plain(note.content), normal_style))
            story.append(Spacer(1, 0.2 * cm))
    else:
        story.append(Paragraph("Chưa có nhận xét nào.", normal_style))

    # ---- Footer ----
    story.append(Spacer(1, 1 * cm))
    story.append(Paragraph("Được tạo bởi CenterManager - Trang 1", normal_style))

    doc.build(story)
