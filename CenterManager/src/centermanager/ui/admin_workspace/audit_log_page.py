from typing import Optional
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox
from centermanager.ui.design_system import SearchBar, SecondaryButton
from centermanager.ui.edit_access import server_mode
from centermanager.ui.page_loading import Read, load_rows, refresh_page
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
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
        bar=QHBoxLayout(); self.search_bar=SearchBar('Search audit trail...'); self.search_bar.text_changed.connect(self._on_search)
        self.module_filter=QComboBox(); self.module_filter.addItems(['All modules','admin','system']); self.module_filter.currentTextChanged.connect(self._on_filter)
        self.result_filter=QComboBox(); self.result_filter.addItems(['All results','success','failed']); self.result_filter.currentTextChanged.connect(self._on_filter)
        self.refresh_btn=SecondaryButton('🔄 Refresh'); self.refresh_btn.clicked.connect(lambda: refresh_page(self))
        for w in (self.search_bar,self.module_filter,self.result_filter,self.refresh_btn): bar.addWidget(w)
        l.addLayout(bar)
        # A server sends one page at a time, newest first; ordering that page alone would mislead.
        sortable=not server_mode()
        self.data_table=DataTable([
            *({'key':key,'label':label,'sortable':sortable} for key,label in (('time','Time'),('actor','Actor'),('action','Action'),('module','Module'),('target','Target'),('result','Result'))),
            {'key':'details','label':'Details','sortable':False},
        ],page_size=50,sort_local_data=True)
        offer_row_actions(self.data_table,self._row_actions); l.addWidget(self.data_table)
    def _row_actions(self,row):
        log=self.data_table.row_data(row)['_log']
        return [RowAction('Xem chi tiết',lambda: AuditLogDetailDialog(log,self).exec(),main=True)]
    def _page_request(self, page, size):
        module=self.module_filter.currentText(); result=self.result_filter.currentText()
        return dict(
            search_text=self.search_bar.text().strip() or None,
            module=None if module=='All modules' else module,
            result=None if result=='All results' else result,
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
        return {'_id':x.id,'_log':x,'_sort':{'time':x.created_at,'target':x.target_name or x.target_id},'time':x.created_at.strftime('%Y-%m-%d %H:%M:%S'),'actor':x.actor_name or 'System','action':x.action,'module':x.module,'target':x.target_name or x.target_id or '-','result':x.result,'details':x.details or '-'}
    def _apply(self):
        q=self.search_bar.text().strip().lower(); mod=self.module_filter.currentText(); res=self.result_filter.currentText(); rows=[]
        for x in self._logs:
            if mod!='All modules' and x.module!=mod: continue
            if res!='All results' and x.result!=res: continue
            hay=' '.join(str(v or '') for v in [x.actor_name,x.action,x.module,x.target_name,x.details,x.target_id]).lower()
            if q and q not in hay: continue
            rows.append(self._row(x))
        self.data_table.set_data(rows,len(rows))
