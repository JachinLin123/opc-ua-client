from __future__ import annotations

import multiprocessing
import sys
from datetime import datetime
from typing import Any

from PySide6.QtCore import QMetaObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QAction, QColor, QCloseEvent, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from opcua_worker import OpcUaWorker


INFO_ROLE = Qt.ItemDataRole.UserRole
LOADED_ROLE = Qt.ItemDataRole.UserRole + 1
LOADING_ROLE = Qt.ItemDataRole.UserRole + 2


APP_STYLE = """
QMainWindow, QWidget { background: #f4f6f9; color: #202938; font-size: 13px; }
QFrame#card { background: #ffffff; border: 1px solid #dfe5ed; border-radius: 8px; }
QLabel#panelTitle { font-size: 16px; font-weight: 600; color: #172033; }
QLabel#muted { color: #6c788a; }
QLineEdit, QSpinBox, QPlainTextEdit {
    background: #ffffff; border: 1px solid #cbd4e1; border-radius: 5px;
    padding: 6px 8px; selection-background-color: #2f6feb;
}
QLineEdit:focus, QSpinBox:focus { border: 1px solid #2f6feb; }
QLineEdit:disabled, QSpinBox:disabled { background: #eef1f5; color: #7d8795; }
QPushButton {
    background: #ffffff; border: 1px solid #cbd4e1; border-radius: 5px;
    padding: 7px 14px; min-height: 18px;
}
QPushButton:hover { background: #f0f5ff; border-color: #7aa5f8; }
QPushButton:disabled { color: #98a2b2; background: #eef1f5; border-color: #dce2ea; }
QPushButton#primary { background: #2563d9; color: white; border: 1px solid #2563d9; font-weight: 600; }
QPushButton#primary:hover { background: #1d53bd; }
QPushButton#primary:disabled { background: #91a9d3; border-color: #91a9d3; }
QTreeWidget, QTableWidget {
    background: #ffffff; alternate-background-color: #f7f9fc;
    border: 1px solid #dfe5ed; border-radius: 5px; outline: none;
    selection-background-color: #dce9ff; selection-color: #172033;
}
QTreeWidget::item, QTableWidget::item { padding: 4px; }
QHeaderView::section {
    background: #f0f3f7; color: #4d5a6c; border: none;
    border-right: 1px solid #dfe5ed; border-bottom: 1px solid #dfe5ed; padding: 7px;
}
QTabWidget::pane { border: none; }
QTabBar::tab { background: #e9edf3; padding: 7px 14px; margin-right: 2px; border-radius: 4px; }
QTabBar::tab:selected { background: #2563d9; color: white; }
QGroupBox { border: 1px solid #dfe5ed; border-radius: 6px; margin-top: 8px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #667386; }
QStatusBar { background: #e9edf3; }
QToolTip { background: #172033; color: white; border: none; padding: 5px; }
"""


def create_app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#2563d9"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 13, 13)
    painter.setPen(QColor("#ffffff"))
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(13, 27, 10, 10)
    painter.drawEllipse(41, 13, 10, 10)
    painter.drawEllipse(41, 41, 10, 10)
    painter.drawLine(23, 30, 41, 19)
    painter.drawLine(23, 34, 41, 45)
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    connect_requested = Signal(str)
    disconnect_requested = Signal()
    browse_requested = Signal(str)
    search_requested = Signal(str)
    subscribe_requested = Signal(dict)
    unsubscribe_requested = Signal(str)
    clear_subscriptions_requested = Signal()
    interval_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("OPC UA 实时订阅客户端")
        self.setWindowIcon(create_app_icon())
        self.resize(1240, 780)
        self.setMinimumSize(980, 640)

        self.connected = False
        self.searching = False
        self.closing = False
        self.update_count = 0
        self.subscription_rows: dict[str, int] = {}
        self.pending_subscriptions: set[str] = set()
        self.tree_items: dict[str, QTreeWidgetItem] = {}

        self._build_ui()
        self._start_worker()
        self._update_buttons()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(14, 14, 14, 10)
        root_layout.setSpacing(10)

        connection_card = QFrame()
        connection_card.setObjectName("card")
        connection_layout = QHBoxLayout(connection_card)
        connection_layout.setContentsMargins(12, 10, 12, 10)
        connection_layout.addWidget(QLabel("服务器地址"))
        self.url_edit = QLineEdit("opc.tcp://127.0.0.1:4840")
        self.url_edit.setPlaceholderText("例如：opc.tcp://192.168.1.10:4840")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._on_connect_clicked)
        connection_layout.addWidget(self.url_edit, 1)
        connection_layout.addWidget(QLabel("发布周期"))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(100, 60000)
        self.interval_spin.setSingleStep(100)
        self.interval_spin.setValue(500)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setToolTip("新订阅的发布周期；服务器也可使用自己的最短周期")
        self.interval_spin.valueChanged.connect(self.interval_changed)
        connection_layout.addWidget(self.interval_spin)
        self.connect_button = QPushButton("连接")
        self.connect_button.setObjectName("primary")
        self.connect_button.setMinimumWidth(92)
        self.connect_button.clicked.connect(self._on_connect_clicked)
        connection_layout.addWidget(self.connect_button)
        self.connection_label = QLabel("● 未连接")
        self.connection_label.setStyleSheet("color: #7d8795; font-weight: 600;")
        connection_layout.addWidget(self.connection_label)
        root_layout.addWidget(connection_card)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        root_layout.addWidget(self.splitter, 1)
        self._build_browser_panel()
        self._build_subscription_panel()
        self.splitter.setSizes([560, 640])

        log_group = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_group)
        log_layout.setContentsMargins(8, 6, 8, 8)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(250)
        self.log_edit.setFixedHeight(88)
        self.log_edit.setPlaceholderText("连接、搜索和订阅信息会显示在这里")
        log_layout.addWidget(self.log_edit)
        root_layout.addWidget(log_group)

        self.status_label = QLabel("就绪")
        self.stats_label = QLabel("订阅 0 个 · 更新 0 次")
        self.statusBar().addWidget(self.status_label, 1)
        self.statusBar().addPermanentWidget(self.stats_label)

    def _build_browser_panel(self) -> None:
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        title_row = QHBoxLayout()
        title = QLabel("节点浏览")
        title.setObjectName("panelTitle")
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(QLabel("双击搜索结果可直接订阅"))
        layout.addLayout(title_row)

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("名称关键字，或完整 NodeId（如 ns=2;s=Temperature）")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self._on_search_clicked)
        search_row.addWidget(self.search_edit, 1)
        self.search_button = QPushButton("查找节点")
        self.search_button.clicked.connect(self._on_search_clicked)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        self.browser_tabs = QTabWidget()
        self.node_tree = self._create_tree()
        self.search_tree = self._create_tree()
        self.browser_tabs.addTab(self.node_tree, "节点树")
        self.browser_tabs.addTab(self.search_tree, "搜索结果")
        layout.addWidget(self.browser_tabs, 1)

        bottom_row = QHBoxLayout()
        self.add_button = QPushButton("加入订阅列表")
        self.add_button.setObjectName("primary")
        self.add_button.clicked.connect(self._add_selected_node)
        bottom_row.addWidget(self.add_button)
        bottom_row.addStretch()
        hint = QLabel("也可右键变量节点添加")
        hint.setObjectName("muted")
        bottom_row.addWidget(hint)
        layout.addLayout(bottom_row)
        self.splitter.addWidget(panel)

        self.node_tree.itemExpanded.connect(self._on_tree_item_expanded)
        self.node_tree.itemSelectionChanged.connect(self._update_buttons)
        self.search_tree.itemSelectionChanged.connect(self._update_buttons)
        self.search_tree.itemDoubleClicked.connect(lambda item, _: self._add_tree_item(item))
        self.browser_tabs.currentChanged.connect(lambda _: self._update_buttons())

    def _create_tree(self) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderLabels(["名称", "NodeId", "类型"])
        tree.setRootIsDecorated(True)
        tree.setAlternatingRowColors(True)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(lambda pos, widget=tree: self._show_node_menu(widget, pos))
        header = tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        return tree

    def _build_subscription_panel(self) -> None:
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        title_row = QHBoxLayout()
        title = QLabel("实时订阅")
        title.setObjectName("panelTitle")
        title_row.addWidget(title)
        self.subscription_count_label = QLabel("0 个节点")
        self.subscription_count_label.setObjectName("muted")
        title_row.addWidget(self.subscription_count_label)
        title_row.addStretch()
        self.remove_button = QPushButton("移除选中")
        self.remove_button.clicked.connect(self._remove_selected_subscriptions)
        title_row.addWidget(self.remove_button)
        self.clear_button = QPushButton("清空")
        self.clear_button.clicked.connect(self._clear_subscriptions)
        title_row.addWidget(self.clear_button)
        layout.addLayout(title_row)

        self.subscription_table = QTableWidget(0, 6)
        self.subscription_table.setHorizontalHeaderLabels(["名称", "NodeId", "数据类型", "实时值", "质量", "更新时间"])
        self.subscription_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.subscription_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.subscription_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.subscription_table.setAlternatingRowColors(True)
        self.subscription_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.subscription_table.customContextMenuRequested.connect(self._show_subscription_menu)
        self.subscription_table.itemSelectionChanged.connect(self._update_buttons)
        header = self.subscription_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.subscription_table.verticalHeader().setVisible(False)
        layout.addWidget(self.subscription_table, 1)
        tip = QLabel("数值仅在变化时更新；选中行后按 Delete 可取消订阅")
        tip.setObjectName("muted")
        layout.addWidget(tip)
        self.splitter.addWidget(panel)

    def _start_worker(self) -> None:
        self.worker_thread = QThread(self)
        self.worker = OpcUaWorker()
        self.worker.moveToThread(self.worker_thread)

        self.connect_requested.connect(self.worker.connect_server)
        self.disconnect_requested.connect(self.worker.disconnect_server)
        self.browse_requested.connect(self.worker.browse_children)
        self.search_requested.connect(self.worker.search_nodes)
        self.subscribe_requested.connect(self.worker.subscribe_node)
        self.unsubscribe_requested.connect(self.worker.unsubscribe_node)
        self.clear_subscriptions_requested.connect(self.worker.clear_subscriptions)
        self.interval_changed.connect(self.worker.set_publishing_interval)

        self.worker.connection_changed.connect(self._on_connection_changed)
        self.worker.children_loaded.connect(self._on_children_loaded)
        self.worker.browse_failed.connect(self._on_browse_failed)
        self.worker.search_progress.connect(self.status_label.setText)
        self.worker.search_finished.connect(self._on_search_finished)
        self.worker.subscription_added.connect(self._on_subscription_added)
        self.worker.subscription_failed.connect(self._on_subscription_failed)
        self.worker.subscription_removed.connect(self._remove_subscription_row)
        self.worker.value_changed.connect(self._on_value_changed)
        self.worker.operation_error.connect(self._on_operation_error)
        self.worker.log_message.connect(self._append_log)
        self.worker_thread.start()

    @Slot()
    def _on_connect_clicked(self) -> None:
        if not self.connected:
            url = self.url_edit.text().strip()
            if not url:
                QMessageBox.information(self, "缺少地址", "请填写 OPC UA 服务器地址。")
                return
            if not url.lower().startswith("opc.tcp://"):
                url = "opc.tcp://" + url
                self.url_edit.setText(url)
            self.connect_button.setEnabled(False)
            self.connect_button.setText("连接中…")
            self.connection_label.setText("● 正在连接")
            self.connection_label.setStyleSheet("color: #b26a00; font-weight: 600;")
            self.status_label.setText("正在连接服务器…")
            self._append_log(f"准备连接 {url}")
            self.connect_requested.emit(url)
        else:
            self.disconnect_requested.emit()

    @Slot(bool, str)
    def _on_connection_changed(self, connected: bool, url: str) -> None:
        self.connected = connected
        self.searching = False
        self.search_button.setText("查找节点")
        self.connect_button.setEnabled(True)
        self.connect_button.setText("断开连接" if connected else "连接")
        self.url_edit.setEnabled(not connected)
        self.interval_spin.setEnabled(not connected)
        if connected:
            self.connection_label.setText("● 已连接")
            self.connection_label.setStyleSheet("color: #16835b; font-weight: 600;")
            self.status_label.setText(f"已连接：{url}")
            self._reset_node_tree()
        else:
            self.connection_label.setText("● 未连接")
            self.connection_label.setStyleSheet("color: #7d8795; font-weight: 600;")
            self.status_label.setText("未连接")
            self.node_tree.clear()
            self.search_tree.clear()
            self.tree_items.clear()
            self.browser_tabs.setTabText(1, "搜索结果")
            self._clear_subscription_rows()
        self._update_buttons()

    def _reset_node_tree(self) -> None:
        self.node_tree.clear()
        self.search_tree.clear()
        self.tree_items.clear()
        info = {
            "node_id": "i=85",
            "name": "Objects",
            "browse_name": "Objects",
            "node_class": "Object",
            "is_variable": False,
            "data_type": "",
        }
        root = self._make_tree_item(info, placeholder=True)
        self.node_tree.addTopLevelItem(root)
        self.tree_items["i=85"] = root
        root.setExpanded(True)

    @Slot(str)
    def _on_tree_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._request_children(item)

    def _request_children(self, item: QTreeWidgetItem, force: bool = False) -> None:
        info = item.data(0, INFO_ROLE)
        if not info or not self.connected:
            return
        if not force and (item.data(0, LOADED_ROLE) or item.data(0, LOADING_ROLE)):
            return
        item.setData(0, LOADING_ROLE, True)
        if force:
            item.setData(0, LOADED_ROLE, False)
        self.status_label.setText(f"正在读取 {info['name']} 的子节点…")
        self.browse_requested.emit(info["node_id"])

    @Slot(str, list)
    def _on_children_loaded(self, node_id: str, children: list[dict[str, Any]]) -> None:
        parent = self.tree_items.get(node_id)
        if parent is None:
            return
        parent.takeChildren()
        for info in children:
            child = self._make_tree_item(info, placeholder=True)
            parent.addChild(child)
            self.tree_items[info["node_id"]] = child
        parent.setData(0, LOADED_ROLE, True)
        parent.setData(0, LOADING_ROLE, False)
        self.status_label.setText(f"已读取 {len(children)} 个子节点")

    @Slot(str, str)
    def _on_browse_failed(self, node_id: str, message: str) -> None:
        item = self.tree_items.get(node_id)
        if item is not None:
            item.takeChildren()
            item.addChild(QTreeWidgetItem(["加载失败，请右键重试", "", ""]))
            item.setData(0, LOADED_ROLE, False)
            item.setData(0, LOADING_ROLE, False)
        self.status_label.setText(f"读取节点失败：{message}")

    def _make_tree_item(self, info: dict[str, Any], placeholder: bool) -> QTreeWidgetItem:
        item = QTreeWidgetItem([info["name"], info["node_id"], info.get("node_class", "")])
        item.setData(0, INFO_ROLE, info)
        item.setData(0, LOADED_ROLE, False)
        item.setData(0, LOADING_ROLE, False)
        item.setToolTip(0, f"浏览名称：{info.get('browse_name', '')}\nNodeId：{info['node_id']}")
        item.setToolTip(1, info["node_id"])
        if info.get("is_variable"):
            item.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon))
            item.setForeground(2, QColor("#2563d9"))
        else:
            item.setIcon(0, self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon))
        if placeholder:
            item.addChild(QTreeWidgetItem(["正在加载…", "", ""]))
        return item

    @Slot()
    def _on_search_clicked(self) -> None:
        if self.searching:
            self.worker.cancel_search()
            self.status_label.setText("正在停止搜索…")
            self.search_button.setEnabled(False)
            return
        if not self.connected:
            QMessageBox.information(self, "未连接", "请先连接 OPC UA 服务器。")
            return
        keyword = self.search_edit.text().strip()
        if not keyword:
            QMessageBox.information(self, "缺少关键字", "请输入节点名称关键字或完整 NodeId。")
            return
        self.searching = True
        self.search_button.setText("停止")
        self.search_tree.clear()
        self.browser_tabs.setTabText(1, "搜索结果")
        self.browser_tabs.setCurrentWidget(self.search_tree)
        self.status_label.setText("正在搜索节点…")
        self.search_requested.emit(keyword)
        self._update_buttons()

    @Slot(list, str)
    def _on_search_finished(self, results: list[dict[str, Any]], message: str) -> None:
        self.searching = False
        self.search_button.setText("查找节点")
        self.search_button.setEnabled(True)
        self.search_tree.clear()
        for info in results:
            self.search_tree.addTopLevelItem(self._make_tree_item(info, placeholder=False))
        self.browser_tabs.setTabText(1, f"搜索结果 ({len(results)})")
        self.status_label.setText(message)
        self._append_log(message)
        self._update_buttons()

    def _show_node_menu(self, tree: QTreeWidget, position: Any) -> None:
        item = tree.itemAt(position)
        if item is None:
            return
        info = item.data(0, INFO_ROLE)
        if not info:
            return
        menu = QMenu(self)
        subscribe_action = QAction("加入订阅列表", self)
        subscribe_action.setEnabled(self.connected and bool(info.get("is_variable")))
        subscribe_action.triggered.connect(lambda: self._add_tree_item(item))
        menu.addAction(subscribe_action)
        copy_action = QAction("复制 NodeId", self)
        copy_action.triggered.connect(lambda: QApplication.clipboard().setText(info["node_id"]))
        menu.addAction(copy_action)
        if tree is self.node_tree:
            refresh_action = QAction("刷新子节点", self)
            refresh_action.setEnabled(self.connected)
            refresh_action.triggered.connect(lambda: self._request_children(item, force=True))
            menu.addAction(refresh_action)
        menu.exec(tree.viewport().mapToGlobal(position))

    def _current_tree(self) -> QTreeWidget:
        return self.node_tree if self.browser_tabs.currentWidget() is self.node_tree else self.search_tree

    def _add_selected_node(self) -> None:
        item = self._current_tree().currentItem()
        if item is None:
            QMessageBox.information(self, "未选择节点", "请先在左侧选择一个变量节点。")
            return
        self._add_tree_item(item)

    def _add_tree_item(self, item: QTreeWidgetItem) -> None:
        info = item.data(0, INFO_ROLE)
        if not info:
            return
        if not info.get("is_variable"):
            QMessageBox.information(self, "不能订阅", "请选择“变量（Variable）”类型的节点。")
            return
        node_id = info["node_id"]
        if node_id in self.subscription_rows:
            self._select_subscription(node_id)
            self.status_label.setText("该节点已在订阅列表中")
            return
        if node_id in self.pending_subscriptions:
            return
        self.pending_subscriptions.add(node_id)
        self.status_label.setText(f"正在订阅 {info['name']}…")
        self.subscribe_requested.emit(info)

    @Slot(dict)
    def _on_subscription_added(self, info: dict[str, Any]) -> None:
        node_id = info["node_id"]
        self.pending_subscriptions.discard(node_id)
        if info.get("already_exists") or node_id in self.subscription_rows:
            self._select_subscription(node_id)
            return
        row = self.subscription_table.rowCount()
        self.subscription_table.insertRow(row)
        values = [
            info["name"],
            node_id,
            info.get("data_type") or "—",
            "等待数据…",
            "—",
            "—",
        ]
        for column, text in enumerate(values):
            cell = QTableWidgetItem(text)
            cell.setToolTip(text)
            if column == 0:
                cell.setData(INFO_ROLE, info)
            self.subscription_table.setItem(row, column, cell)
        self.subscription_rows[node_id] = row
        self._select_subscription(node_id)
        self.status_label.setText(f"已订阅 {info['name']}，等待实时数据")
        self._update_subscription_stats()

    @Slot(str, str)
    def _on_subscription_failed(self, node_id: str, message: str) -> None:
        self.pending_subscriptions.discard(node_id)
        self.status_label.setText("添加订阅失败")
        QMessageBox.warning(self, "添加订阅失败", f"{node_id}\n\n{message}")

    @Slot(str, str, str, str, bool)
    def _on_value_changed(self, node_id: str, value: str, quality: str, timestamp: str, is_good: bool) -> None:
        row = self.subscription_rows.get(node_id)
        if row is None:
            return
        updates = {3: value, 4: quality, 5: timestamp}
        for column, text in updates.items():
            item = self.subscription_table.item(row, column)
            if item is not None:
                item.setText(text)
                item.setToolTip(text)
        quality_item = self.subscription_table.item(row, 4)
        if quality_item is not None:
            quality_item.setForeground(QColor("#16835b") if is_good else QColor("#c43d3d"))
        value_item = self.subscription_table.item(row, 3)
        if value_item is not None:
            value_item.setForeground(QColor("#202938") if is_good else QColor("#c43d3d"))
        self.update_count += 1
        self._update_subscription_stats()

    def _remove_selected_subscriptions(self) -> None:
        rows = sorted({index.row() for index in self.subscription_table.selectionModel().selectedRows()})
        for row in rows:
            item = self.subscription_table.item(row, 1)
            if item is not None:
                self.unsubscribe_requested.emit(item.text())

    def _clear_subscriptions(self) -> None:
        if self.subscription_table.rowCount():
            self.clear_subscriptions_requested.emit()

    @Slot(str)
    def _remove_subscription_row(self, node_id: str) -> None:
        row = self.subscription_rows.pop(node_id, None)
        if row is not None:
            self.subscription_table.removeRow(row)
        self.subscription_rows = {
            key: (value - 1 if row is not None and value > row else value)
            for key, value in self.subscription_rows.items()
        }
        self._update_subscription_stats()

    def _clear_subscription_rows(self) -> None:
        self.subscription_table.setRowCount(0)
        self.subscription_rows.clear()
        self.pending_subscriptions.clear()
        self._update_subscription_stats()

    def _select_subscription(self, node_id: str) -> None:
        row = self.subscription_rows.get(node_id)
        if row is not None:
            self.subscription_table.selectRow(row)
            self.subscription_table.scrollToItem(self.subscription_table.item(row, 0))

    def _show_subscription_menu(self, position: Any) -> None:
        item = self.subscription_table.itemAt(position)
        if item is None:
            return
        row = item.row()
        node_id = self.subscription_table.item(row, 1).text()
        menu = QMenu(self)
        remove_action = QAction("取消订阅", self)
        remove_action.triggered.connect(lambda: self.unsubscribe_requested.emit(node_id))
        menu.addAction(remove_action)
        copy_value_action = QAction("复制当前值", self)
        copy_value_action.triggered.connect(
            lambda: QApplication.clipboard().setText(self.subscription_table.item(row, 3).text())
        )
        menu.addAction(copy_value_action)
        copy_id_action = QAction("复制 NodeId", self)
        copy_id_action.triggered.connect(lambda: QApplication.clipboard().setText(node_id))
        menu.addAction(copy_id_action)
        menu.exec(self.subscription_table.viewport().mapToGlobal(position))

    def _on_operation_error(self, title: str, message: str) -> None:
        self._append_log(f"{title}：{message}")
        if title == "连接失败":
            self.status_label.setText("连接失败")
            QMessageBox.critical(
                self,
                title,
                f"{message}\n\n请检查地址、端口、服务器是否启动，以及防火墙设置。",
            )
        elif title == "搜索失败":
            QMessageBox.warning(self, title, message)

    def _append_log(self, message: str) -> None:
        time_text = datetime.now().strftime("%H:%M:%S")
        self.log_edit.appendPlainText(f"[{time_text}] {message}")

    def _update_subscription_stats(self) -> None:
        count = self.subscription_table.rowCount()
        self.subscription_count_label.setText(f"{count} 个节点")
        self.stats_label.setText(f"订阅 {count} 个 · 更新 {self.update_count} 次")
        self._update_buttons()

    def _update_buttons(self) -> None:
        if not hasattr(self, "add_button"):
            return
        item = self._current_tree().currentItem()
        info = item.data(0, INFO_ROLE) if item is not None else None
        self.add_button.setEnabled(self.connected and bool(info and info.get("is_variable")))
        has_rows = self.subscription_table.rowCount() > 0
        self.remove_button.setEnabled(has_rows and bool(self.subscription_table.selectionModel().selectedRows()))
        self.clear_button.setEnabled(has_rows)
        if not self.searching:
            self.search_button.setEnabled(self.connected)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key.Key_Delete and self.subscription_table.hasFocus():
            self._remove_selected_subscriptions()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.closing:
            event.accept()
            return
        self.closing = True
        self.worker.cancel_search()
        try:
            QMetaObject.invokeMethod(
                self.worker,
                "shutdown",
                Qt.ConnectionType.BlockingQueuedConnection,
            )
        except RuntimeError:
            pass
        self.worker_thread.quit()
        if not self.worker_thread.wait(5000):
            self.worker_thread.terminate()
            self.worker_thread.wait(1000)
        event.accept()


def main() -> int:
    multiprocessing.freeze_support()
    app = QApplication(sys.argv)
    app.setApplicationName("OPC UA 实时订阅客户端")
    app.setOrganizationName("LocalTools")
    app.setWindowIcon(create_app_icon())
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    if "--smoke-test" in sys.argv:
        from PySide6.QtCore import QTimer

        QTimer.singleShot(800, window.close)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
