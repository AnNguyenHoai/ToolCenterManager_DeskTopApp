"""FEAT-023: the pages speak Vietnamese, hold no emoji, and take colors from the design system."""
import ast
import re
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "ui"
FILES = sorted(
    path for path in UI.rglob("*.py") if "design_system" not in path.relative_to(UI).parts
)

# Calls whose texts the user reads: widgets with a text, and setters of one.
WIDGETS = {
    "QLabel", "QPushButton", "QToolButton", "QCheckBox", "QRadioButton", "QGroupBox", "QAction",
    "QTableWidgetItem", "QListWidgetItem", "Button", "Badge", "ElidedLabel", "PageHead",
    "MoreButton", "NoticeStrip", "SectionHeader", "MetricCard", "AppDialog", "in_background",
    "SearchToolbar", "Segments",
}
SETTERS = {
    "setText", "setWindowTitle", "setTitle", "setToolTip", "setPlaceholderText", "setHeaderLabels",
    "setHorizontalHeaderLabels", "setInformativeText", "setDetailedText", "setAccessibleName",
    "setStatusTip", "setSpecialValueText", "setSuffix", "setPrefix", "setTabText", "setLabelText",
    "addTab", "addRow", "addAction", "addMenu", "addButton", "addItem", "addItems", "showMessage",
    "set_title", "set_note", "set_status", "add_beside_title",
    "warning", "information", "question", "critical", "about",
    "getSaveFileName", "getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getText",
    "notify_info", "notify_success", "notify_warning", "notify_error", "begin_operation",
    "show_error",
}
# Keywords that carry a name or a stored value, not a text.
NOT_SHOWN = {"objectName", "key", "item_id", "operation_id", "variant", "tone", "role", "size",
             "button"}

ENGLISH = re.compile(
    r"\b(?:Student|Class|Session|Teacher|Employee|Parent|User|Role|Workspace|Dashboard|Enroll\w*|"
    r"Withdraw\w*|Transfer|Outstanding|Prepaid|Income|Expense|Settlement|Active|Inactive|"
    r"Completed|Archived?|Scheduled|Cancell?ed|Postponed|Save|Delete|Cancel|Close|Refresh|Edit|"
    r"Add|Error|Failed|Success|Warning|Search|Filter|Loading|Waiting|Ready|Report|Settings?|"
    r"Backup|Recovery|Total|Amount|Payment|Date|Status|Notes?|Actions?|Details?|View|Open|"
    r"Export|Import|Create|Update|Remove|Restore|Confirm|Please|Publish\w*|Editing|Skip|Retry)\b",
    re.IGNORECASE,
)
# Vietnamese is told by its marks; these are the texts without any.
MARKS = re.compile(
    "[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]"
)
PLAIN = {
    # Names and units.
    "AnTechKids", "CenterManager", "Email", "CV: -", "CV: —", "CV:", "KB)", "VND", "0 VND", "HH:MM",
    # Vietnamese words that carry no mark.
    "Ghi danh", "Ghi danh *", "Ghi danh #", "· Ghi danh #", "Xem", "Sau", "Trang", "Trang 1/1",
    "trong", "sang", "em", "em ·", "sao", "/5 sao", "ca", "ca,", "0 ca", "Ra ca", "(thu", "Thu", "Chi",
}
FILE_NAME = re.compile(r"^[\w-]*\.(?:csv|zip|json|txt)$|^recovery-review-$")
SPARED = {
    # An observer that is never on the screen; older checks read it.
    "main_window.py": {
        "● No active editor", "⚠ WRITE authority unknown",
        "⏳ Waiting for clock-skew safety window", "✏️ You are editing", " is editing",
    },
    "remote_server_dialog.py": {"app.example.com"},  # the example of an address
    "sign_in_page.py": {'<a href="'},
}


def _texts(node):
    """The literal parts of an argument: also in f-strings, lists, sums and choices."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            yield node.value
    elif isinstance(node, ast.JoinedStr):
        for part in node.values:
            if isinstance(part, ast.Constant):
                yield part.value
    elif isinstance(node, (ast.List, ast.Tuple)):
        for part in node.elts:
            yield from _texts(part)
    elif isinstance(node, ast.BinOp):
        yield from _texts(node.left)
        yield from _texts(node.right)
    elif isinstance(node, ast.IfExp):
        yield from _texts(node.body)
        yield from _texts(node.orelse)
    elif isinstance(node, ast.BoolOp):
        for part in node.values:
            yield from _texts(part)


def _shown(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value in ("label", "title", "header"):
                    for text in _texts(value):
                        yield node.lineno, text
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name not in WIDGETS and name not in SETTERS:
            continue
        if isinstance(node.func, ast.Attribute) and ast.unparse(node.func.value) in ("logger", "logging"):
            continue
        args = node.args
        if name in ("addItem", "addAction", "begin_operation"):  # then comes the stored value
            args = args[1:2] if name == "begin_operation" else args[:1]
        if name == "MetricCard":  # the name of its picture comes first
            args = args[1:]
        for argument in [*args, *(k.value for k in node.keywords if k.arg not in NOT_SHOWN)]:
            for text in _texts(argument):
                yield node.lineno, text


def _strings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {
        id(node.body[0].value) for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def _name(path):
    return path.relative_to(UI).as_posix()


def test_no_english_in_what_the_pages_show():
    found = [
        f"{_name(path)}:{line}: {text!r}"
        for path in FILES for line, text in _shown(path)
        if re.search("[A-Za-z]{2}", text) and text.strip() not in PLAIN
        and (ENGLISH.search(text) or not MARKS.search(text.lower()))
        and not FILE_NAME.match(text) and text not in SPARED.get(_name(path), ())
    ]
    assert not found, "\n".join(found)


def test_no_color_codes_outside_the_design_system():
    """A page names a role or a token; the color itself stands in one place."""
    code = re.compile(
        r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|\brgba?\(|\bhsla?\(|"
        r"(?:color|background|border)[\w-]*:[^;{}]*\b(?:red|green|blue|white|black|gr[ae]y|orange|yellow)\b"
    )
    found = [
        f"{_name(path)}:{line}: {match.group()}"
        for path in FILES for line, text in _strings(path) for match in code.finditer(text)
    ]
    colors = [
        f"{_name(path)}:{node.lineno}: {ast.unparse(node)}"
        for path in FILES for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "QColor"
        and any(isinstance(argument, ast.Constant) for argument in node.args)
        or isinstance(node, ast.Attribute) and ast.unparse(node).startswith("Qt.GlobalColor.")
        and node.attr != "transparent"
    ]
    assert not found + colors, "\n".join(found + colors)


def test_no_emoji_as_icons():
    """Pictures come from app_icon.py; the stars of an assessment are its scale."""
    emoji = re.compile("[\u2600-\u27bf\u23e9-\u23ff\u2b00-\u2bff\U0001f000-\U0001faff]")
    allowed = {"assessment/rating_widget.py": "★☆", "edit_words.py": "✏✓⚠"}
    found = [
        f"{_name(path)}:{line}: {text!r}"
        for path in FILES for line, text in _strings(path)
        if set(emoji.findall(text)) - set(allowed.get(_name(path), ""))
        and text not in SPARED.get(_name(path), ()) and text != "🔒 "
    ]
    assert not found, "\n".join(found)


@pytest.mark.parametrize("text, words", [
    ("● No active editor", "Chưa có ai sửa"),
    ("🔒 Minh is editing", "Minh đang sửa"),
    ("Editing paused - recovery required (WRITE authority is stale.)",
     "Đang tạm dừng sửa, cần khôi phục (quyền sửa đã hết hạn)"),
    ("Waiting (pos 2) - Minh", "Đang chờ (thứ 2) - Minh"),
    ("Waiting (pos 1) - verifying Git lock acquisition",
     "Đang chờ (thứ 1) - đang kiểm tra khóa trên Git"),
    ("Waiting for write lock (position 3).", "Đang chờ đến lượt sửa (thứ 3)."),
    ("Đã lưu", "Đã lưu"),
])
def test_the_edit_session_is_put_into_words(text, words):
    from centermanager.ui.edit_words import in_words

    assert in_words(text) == words
