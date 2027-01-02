from typing import Optional
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox
from centermanager.ui.design_system import SearchBar
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.edit_access import server_mode
from centermanager.ui.page_loading import Read, load_rows, refresh_page
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.admin_workspace.admin_words import MODULES, RESULTS, action_text
from centermanager.ui.admin_workspace.audit_log_detail_dialog import AuditLogDetailDialog

class AuditLogPage(QWidget):
    """The audit trail: the latest 500 records locally, every record page by page on a server."""

    SHOWN_AREAS = frozenset()  # Every action anywhere writes a line; "Refresh" reads it.

    def __init__(self, audit_service, notification_service=None, parent: Optional[QWidget]=None):
        super().__init__(parent); self._service=audit_service; self._logs=[]; self._page=1
        # One call for a typed word instead of one for each letter.
        self._search_debounce=QTimer(self); self._search_debounce.setSingleShot(True); self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._show_page)
        self._setup_ui()
        if server_mode(): self.data_table.page_requested.connect(self._show_page)
        else: self.refresh()
    def _setup_ui(self):
        l=QVBoxLayout(self); l.setContentsMargins(0,0,0,0)
        self.head_bar=HeadBar(); self.refresh_action=self.head_bar.more.add("Tải lại", lambda: refresh_page(self))
        bar=QHBoxLayout(); bar.setContentsMargins(0,0,0,SPACING["sm"]); self.search_bar=SearchBar("Tìm theo người làm, đối tượng, chi tiết"); self.search_bar.text_changed.connect(self._on_search)
        self.module_filter=QComboBox(); self.module_filter.addItem("Mọi phần", None)
        for value,text in MODULES.items(): self.module_filter.addItem(text, value)
        self.module_filter.currentTextChanged.connect(self._on_filter)
        self.result_filter=QComboBox(); self.result_filter.addItem("Mọi kết quả", None)
        for value,text in RESULTS.items(): self.result_filter.addItem(text, value)
        self.result_filter.currentTextChanged.connect(self._on_filter)
        bar.addWidget(self.search_bar,1)
        for w in (self.module_filter,self.result_filter): bar.addWidget(w)
        bar.addStretch(); l.addLayout(bar)
        # A server sends one page at a time, newest first; ordering that page alone would mislead.
        sortable=not server_mode()
        self.data_table=DataTable([
            *({'key':key,'label':label,'sortable':sortable} for key,label in (('time',"Thời gian"),('actor',"Người làm"),('action',"Việc"),('module',"Phần"),('target',"Đối tượng"),('result',"Kết quả"))),
            {'key':'details','label':"Chi tiết",'sortable':False},
        ],page_size=50,sort_local_data=True)
        offer_row_actions(self.data_table,self._row_actions); l.addWidget(self.data_table)
    def _row_actions(self,row):
        log=self.data_table.row_data(row)['_log']
        return [RowAction('Xem chi tiết',lambda: AuditLogDetailDialog(log,self).exec(),main=True)]
    def _page_request(self, page, size):
        module=self.module_filter.currentData(); result=self.result_filter.currentData()
        return dict(
            search_text=self.search_bar.text().strip() or None,
            module=module,
            result=result,
            page=page, per_page=size,
        )
    def page_reads(self):
        yield [Read(
            self._service, "search_logs_page",
            **self._page_request(self._page, self.data_table.page_size),
        )]
    def refresh(self):
        if server_mode(): self._load_page()
        else: self._logs=self._service.list_logs(limit=500); self._apply()
    def _on_search(self, _text):
        if server_mode(): self._search_debounce.start()
        else: self._apply()
    def _on_filter(self, _text):
        if server_mode(): self._show_page()
        else: self._apply()
    def _show_page(self, page=1, _page_size=None):
        self._search_debounce.stop(); self._page=page
        load_rows(self, self._load_page, self.data_table)
    def _load_page(self):
        """Read one page of the records that match the filters; the server searches."""
        page,size=self._page,self.data_table.page_size
        try:
            logs,total=self._service.search_logs_page(**self._page_request(page, size))
        except Exception as exc:
            if not shown_by_main_window(exc): raise
            show_not_loaded(self.data_table); return
        self.data_table.set_server_data([self._row(x) for x in logs], total, page, size)
    @staticmethod
    def _row(x):
        return {'_id':x.id,'_log':x,'_sort':{'time':x.created_at,'target':x.target_name or x.target_id},'time':x.created_at.strftime('%d/%m/%Y %H:%M:%S'),'actor':x.actor_name or "Hệ thống",'action':action_text(x.action),'module':MODULES.get(x.module,x.module),'target':x.target_name or x.target_id or '—','result':RESULTS.get(x.result,x.result),'details':x.details or '—'}
    def _apply(self):
        q=self.search_bar.text().strip().lower(); mod=self.module_filter.currentData(); res=self.result_filter.currentData(); rows=[]
        for x in self._logs:
            if mod is not None and x.module!=mod: continue
            if res is not None and x.result!=res: continue
            hay=' '.join(str(v or '') for v in [x.actor_name,x.action,x.module,x.target_name,x.details,x.target_id]).lower()
            if q and q not in hay: continue
            rows.append(self._row(x))
        self.data_table.set_data(rows,len(rows))
