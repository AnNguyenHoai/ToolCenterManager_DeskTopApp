"""The rules of the page loader, without a server: when it reads, waits and gives way."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QTabWidget, QWidget

import centermanager.ui.page_loading as page_loading
from centermanager.client.read_ahead import Answer, prepared_answer
from centermanager.core.data_areas import DataArea
from centermanager.events.event_bus import EventBus
from centermanager.events.server_events import ServerDataChanged
from centermanager.ui.page_loading import PageLoader, Read, load_page, refresh_page, together


class _Service:
    """A service whose answers come when the test lets them."""

    def __init__(self, backend) -> None:
        self._backend = backend

    def find(self, key):
        found = prepared_answer("Service", "find", (key,), {}, is_write=lambda: False)
        if found is None:
            self._backend.direct.append(key)
            return f"direct {key}"
        if found.error is not None:
            raise found.error
        return found.value


class _Backend:
    def __init__(self) -> None:
        self.auth = SimpleNamespace(writes_sent=0, failures=0)
        self.polling = True
        self.fetched: list[list] = []
        self.direct: list = []
        self.may_answer = threading.Event()
        self.may_answer.set()
        self.error = None

    def read_ahead(self):
        return self

    def fetch(self, calls):
        self.fetched.append([call.args["$tuple"][0] for call in calls])
        assert self.may_answer.wait(5)
        return [
            Answer(call, f"read {call.args['$tuple'][0]}", error=self.error) for call in calls
        ]

    def report(self, answers) -> None:
        pass

    def hears_of_changes(self) -> bool:
        return self.polling


class _Page(QWidget):
    SHOWN_AREAS = frozenset({DataArea.STUDENTS})

    def __init__(self, service, parent) -> None:
        super().__init__(parent)
        self.label, self.edit = QLabel(self), QLineEdit(self)
        self.service, self.key, self.filled = service, "list", 0
        self.writable: list[bool] = []

    def page_reads(self):
        yield [Read(self.service, "find", self.key)]

    def refresh(self) -> None:
        self.filled += 1
        self.label.setText(self.service.find(self.key))

    def set_write_enabled(self, enabled) -> None:
        self.writable.append(enabled)


class _Window(QWidget):
    def __init__(self, backend, bus) -> None:
        super().__init__()
        self.resize(600, 400)
        service = _Service(backend)
        self.page, self.other = _Page(service, self), _Page(service, self)
        self.front = self.page
        self.page_loader = PageLoader(self, backend, bus)

    def visible_page(self):
        return self.front

    def _update_write_buttons(self) -> None:
        self.front.set_write_enabled(True)


@pytest.fixture
def setting(qapp):
    backend, bus = _Backend(), EventBus()
    window = _Window(backend, bus)
    window.show()
    yield SimpleNamespace(
        backend=backend, bus=bus, window=window, page=window.page, loader=window.page_loader
    )
    backend.may_answer.set()
    window.page_loader.stop()
    window.close()
    window.deleteLater()
    qapp.processEvents()


def _until(condition) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        QApplication.processEvents()
        time.sleep(0.001)


def _loaded(it) -> None:
    _until(lambda: not it.loader.is_loading())


def _open(it, **kwargs) -> int:
    """Open the page; how often it was read for that."""
    before = len(it.backend.fetched)
    load_page(it.page, **kwargs)
    _loaded(it)
    return len(it.backend.fetched) - before


def _announce(it, area) -> None:
    it.bus.publish(ServerDataChanged(areas=frozenset({area})))


def test_the_page_fills_itself_from_what_was_read(setting) -> None:
    assert _open(setting) == 1
    assert setting.page.label.text() == "read list" and setting.backend.direct == []
    assert setting.page.writable == [False, True], "no writing until it is there"


def test_a_page_is_read_again_only_when_something_may_have_changed(setting, monkeypatch) -> None:
    it = setting
    assert _open(it) == 1
    assert _open(it) == 0 and it.page.filled == 1

    def after(change) -> int:
        change()
        again = _open(it)
        assert _open(it) == 0, "and then it is known again"
        return again

    assert after(lambda: _announce(it, DataArea.FINANCE)) == 0, "not on this page"
    assert after(lambda: _announce(it, DataArea.STUDENTS)) == 1
    assert after(lambda: setattr(it.backend.auth, "writes_sent", 1)) == 1
    assert after(lambda: setattr(it.backend.auth, "failures", 1)) == 1

    it.backend.polling = False
    assert _open(it) == 1 and _open(it) == 1, "nobody would tell about a change"
    it.backend.polling = True
    assert _open(it) == 0

    clock = page_loading.time.monotonic
    monkeypatch.setattr(page_loading.time, "monotonic", lambda: clock() + 299)
    assert _open(it) == 0
    monkeypatch.setattr(page_loading.time, "monotonic", lambda: clock() + 301)
    assert _open(it) == 1

    tomorrow = SimpleNamespace(today=lambda: "tomorrow")
    monkeypatch.setattr(page_loading, "get_clock", lambda: tomorrow)
    assert _open(it) == 1

    before = len(it.backend.fetched)
    refresh_page(it.page)
    _loaded(it)
    assert len(it.backend.fetched) == before + 1, "the button asks in any case"


def test_a_change_while_reading_makes_the_page_doubtful(setting) -> None:
    it = setting
    it.backend.may_answer.clear()
    load_page(it.page)
    _until(lambda: it.backend.fetched)
    _announce(it, DataArea.STUDENTS)
    it.backend.may_answer.set()
    _loaded(it)
    assert _open(it) == 1


def test_something_saved_while_reading_reads_once_more(setting) -> None:
    it = setting
    it.backend.may_answer.clear()
    load_page(it.page)
    _until(lambda: it.backend.fetched)
    it.backend.auth.writes_sent += 1
    it.backend.may_answer.set()
    _loaded(it)
    assert len(it.backend.fetched) == 2 and it.page.filled == 1


def test_a_page_that_failed_is_read_again(setting) -> None:
    it = setting
    it.backend.error = RuntimeError("no")
    it.page.refresh = lambda: None
    assert _open(it) == 1 and _open(it) == 1


def test_another_page_replaces_the_one_that_is_loading(setting) -> None:
    it = setting
    it.backend.may_answer.clear()
    load_page(it.page)
    _until(lambda: it.backend.fetched)
    called = []
    it.loader.after_loading(lambda: called.append("first"))
    it.window.front = it.window.other
    it.window.other.key = "other"
    load_page(it.window.other)
    it.loader.after_loading(lambda: called.append("second"))
    it.backend.may_answer.set()
    _loaded(it)
    assert (it.page.filled, it.window.other.filled) == (0, 1) and called == ["second"]


def _covers(page) -> list[QWidget]:
    return [
        item for item in page.findChildren(QWidget, "PageLoadingCover") if item.isVisible()
    ]


def test_another_subject_is_covered_until_its_data_is_there(setting) -> None:
    it = setting
    assert _open(it, subject=1) == 1
    it.backend.may_answer.clear()
    load_page(it.page, subject=2)
    cover, = _covers(it.page)
    assert cover.geometry() == it.page.rect()
    it.page.resize(300, 200)
    assert cover.geometry() == it.page.rect()
    # Left before it came, and then back to the first one: that is still what it shows.
    load_page(it.page, subject=1)
    assert _covers(it.page) == []
    it.backend.may_answer.set()
    _loaded(it)
    assert _covers(it.page) == [] and it.page.filled == 1


def _page_with_tabs(it) -> tuple[QTabWidget, list[QLabel]]:
    tabs = QTabWidget(it.page)
    shown = [QLabel("old", tabs), QLabel("old", tabs)]
    for label in shown:
        tabs.addTab(label, "tab")
    tabs.show()
    return tabs, shown


def test_a_tab_that_was_left_while_loading_is_filled_with_its_page(setting) -> None:
    it = setting
    tabs, (first, second) = _page_with_tabs(it)
    assert _open(it, subject=1) == 1
    it.backend.may_answer.clear()
    tabs.setCurrentWidget(second)
    load_page(it.page, lambda: second.setText("of 1"), subject=1, part=second)
    it.window.front = it.window.other  # Left before it has come, and back.
    load_page(it.window.other)
    it.window.front = it.page
    load_page(it.page, lambda: second.setText("of 2"), subject=2)
    assert len(_covers(it.page)) == 2
    it.backend.may_answer.set()
    _loaded(it)
    _until(lambda: _covers(it.page) == [])
    assert second.text() == "of 2"


def test_a_tab_that_its_page_did_not_fill_stays_covered(setting) -> None:
    it = setting
    tabs, (first, second) = _page_with_tabs(it)
    it.backend.may_answer.clear()
    tabs.setCurrentWidget(second)
    load_page(it.page, lambda: second.setText("of 1"), subject=1, part=second)
    tabs.setCurrentWidget(first)
    load_page(it.page, lambda: first.setText("of 2"), subject=2)
    it.backend.may_answer.set()
    _loaded(it)
    _until(lambda: _covers(it.page) == [])
    assert first.text() == "of 2"
    QTest.qWait(20)
    cover, = second.findChildren(QWidget, "PageLoadingCover")
    assert not cover.isHidden(), "the tab behind still shows something else"
    it.backend.may_answer.clear()
    tabs.setCurrentWidget(second)
    load_page(it.page, lambda: second.setText("of 2"), subject=2, part=second)
    assert second.text() == "old" and len(_covers(second)) == 1
    it.backend.may_answer.set()
    _loaded(it)
    _until(lambda: _covers(it.page) == [])
    assert second.text() == "of 2"


def test_an_open_dialog_keeps_the_rows_it_speaks_of(setting) -> None:
    it = setting
    dialog = QDialog(it.window)
    dialog.setModal(True)
    dialog.show()
    try:
        load_page(it.page)
        _until(lambda: it.backend.fetched)
        QTest.qWait(150)
        assert it.page.filled == 0 and it.loader.is_loading()
    finally:
        dialog.close()
    _loaded(it)
    assert it.page.filled == 1


def test_a_refresh_nobody_asked_for_gives_way(setting) -> None:
    it = setting
    _open(it)
    it.page.writable.clear()
    given_up = []
    with it.loader.quietly(may_fill=lambda: False, given_up=lambda: given_up.append(1)):
        refresh_page(it.page)
    _loaded(it)
    assert it.page.filled == 1 and given_up == [1]
    with it.loader.quietly(may_fill=lambda: True, given_up=lambda: given_up.append(2)):
        refresh_page(it.page)
    assert it.page.writable == [], "the user goes on working"
    _loaded(it)
    assert it.page.filled == 2 and given_up == [1]


def test_a_wrong_declaration_only_costs_time(setting) -> None:
    it = setting

    def broken():
        raise ValueError("wrong")
        yield

    it.page.page_reads = broken
    load_page(it.page)
    _loaded(it)
    assert it.page.label.text() == "direct list"


def test_after_stop_nothing_is_filled(setting) -> None:
    it = setting
    it.backend.may_answer.clear()
    load_page(it.page)
    _until(lambda: it.backend.fetched)
    it.loader.stop()
    it.backend.may_answer.set()
    QTest.qWait(50)
    assert it.page.filled == 0


def test_together_puts_the_reads_of_the_caller_into_the_first_round() -> None:
    got = []

    def rounds():
        got.append((yield ["a"]))
        got.append((yield ["b"]))

    both = together(["period"], rounds())
    assert next(both) == ["period", "a"]
    assert both.send(["P", "A"]) == ["b"]
    with pytest.raises(StopIteration):
        both.send(["B"])
    assert got == [["A"], ["B"]]
    assert list(together(["period"], iter(()))) == [["period"]]
    assert list(together([], iter(()))) == []
