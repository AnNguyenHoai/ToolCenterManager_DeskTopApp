from pathlib import Path

from scripts.ci.list_non_ui_tests import list_non_ui_tests


def test_non_ui_selector_excludes_qt_markers_and_keeps_plain_tests(tmp_path: Path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    # Split marker strings so this selector test is not itself classified as a UI test.
    (tests_dir / "test_zeta.py").write_text("def test_zeta(): pass\n", encoding="utf-8")
    (tests_dir / "test_alpha.py").write_text("def test_alpha(): pass\n", encoding="utf-8")
    qt_marker = "PySide" + "6"
    (tests_dir / "test_qt.py").write_text(f"import {qt_marker}\n", encoding="utf-8")
    (tests_dir / ("test_qt" + "bot.py")).write_text(f"def test_widget({ 'qt' + 'bot' }): pass\n", encoding="utf-8")
    (tests_dir / "test_ui.py").write_text("from centermanager." + "ui import page\n", encoding="utf-8")
    (tests_dir / ("test_qa" + "pp.py")).write_text("def test_app(): " + "qa" + "pp\n", encoding="utf-8")
    (tests_dir / "helper.py").write_text("not a pytest file\n", encoding="utf-8")

    selected = list_non_ui_tests(tests_dir)

    assert selected == [
        (tests_dir / "test_alpha.py").as_posix(),
        (tests_dir / "test_zeta.py").as_posix(),
    ]
