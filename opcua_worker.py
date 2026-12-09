from __future__ import annotations

import json
import math
import re
import threading
from collections import deque
from datetime import date, datetime
from typing import Any

from asyncua import ua
from asyncua.sync import Client
from PySide6.QtCore import QObject, Signal, Slot


_NODE_ID_PATTERN = re.compile(r"^(?:ns=\d+;)?[isgb]=.+", re.IGNORECASE)


def format_value(value: Any, max_items: int = 30) -> str:
    """Convert OPC UA values to compact, readable text for the table."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return format(value, ".12g")
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        suffix = " …" if len(raw) > 64 else ""
        return raw[:64].hex(" ") + suffix
    if isinstance(value, (list, tuple)):
        parts = [format_value(item, max_items) for item in value[:max_items]]
        suffix = f", … 共 {len(value)} 项" if len(value) > max_items else ""
        return "[" + ", ".join(parts) + suffix + "]"
    if isinstance(value, dict):
        try:
            return json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


class SubscriptionHandler:
    """Runs in asyncua's callback thread; Qt signals safely cross to the GUI."""

    def __init__(self, worker: "OpcUaWorker") -> None:
        self.worker = worker

    def datachange_notification(self, node: Any, value: Any, data: Any) -> None:
        try:
            data_value = data.monitored_item.Value
            status = data_value.StatusCode_
            status_name = getattr(status, "name", str(status))
            is_good = bool(status.is_good()) if hasattr(status, "is_good") else True
            timestamp = data_value.SourceTimestamp or data_value.ServerTimestamp or datetime.now()
            time_text = timestamp.astimezone().strftime("%H:%M:%S.%f")[:-3]
            self.worker.value_changed.emit(
                node.nodeid.to_string(),
                format_value(value),
                status_name,
                time_text,
                is_good,
            )
        except Exception as exc:  # A malformed value must not stop other callbacks.
            self.worker.log_message.emit(f"处理订阅数据失败：{exc}")

    def event_notification(self, event: Any) -> None:
        self.worker.log_message.emit(f"收到事件通知：{format_value(event)}")

    def status_change_notification(self, status: Any) -> None:
        self.worker.log_message.emit(f"订阅状态变化：{status}")


class OpcUaWorker(QObject):
    """Owns one synchronous OPC UA client inside a dedicated QThread."""

    connection_changed = Signal(bool, str)
    children_loaded = Signal(str, list)
    browse_failed = Signal(str, str)
    search_progress = Signal(str)
    search_finished = Signal(list, str)
    subscription_added = Signal(dict)
    subscription_failed = Signal(str, str)
    subscription_removed = Signal(str)
    value_changed = Signal(str, str, str, str, bool)
    operation_error = Signal(str, str)
    log_message = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.client: Client | None = None
        self.server_url = ""
        self.subscription: Any = None
        self.handles: dict[str, Any] = {}
        self.publishing_interval = 500
        self._search_cancel = threading.Event()
        self._closing = False

    @property
    def is_connected(self) -> bool:
        return self.client is not None

    @Slot(int)
    def set_publishing_interval(self, milliseconds: int) -> None:
        self.publishing_interval = max(100, min(60000, int(milliseconds)))

    def cancel_search(self) -> None:
        # Deliberately callable directly from the GUI thread: only sets an Event.
        self._search_cancel.set()

    @Slot(str)
    def connect_server(self, url: str) -> None:
        self._closing = False
        self._close_client()
        self.server_url = url
        try:
            self.log_message.emit(f"正在连接 {url} …")
            self.client = Client(url, timeout=8, sync_wrapper_timeout=30)
            self.client.connect()
            objects_node = self.client.get_objects_node()
            self.connection_changed.emit(True, url)
            self.log_message.emit("连接成功，可以展开或搜索节点。")
            self.children_loaded.emit(objects_node.nodeid.to_string(), [])
        except Exception as exc:
            self._close_client()
            self.connection_changed.emit(False, "")
            self.operation_error.emit("连接失败", self._friendly_error(exc))

    @Slot()
    def disconnect_server(self) -> None:
        had_connection = self.client is not None
        self._search_cancel.set()
        self._close_client()
        if had_connection:
            self.log_message.emit("已断开连接。")
        self.connection_changed.emit(False, "")

    @Slot()
    def shutdown(self) -> None:
        self._closing = True
        self._search_cancel.set()
        self._close_client()

    @Slot(str)
    def browse_children(self, node_id: str) -> None:
        if not self._require_connection():
            self.browse_failed.emit(node_id, "尚未连接服务器")
            return
        try:
            node = self.client.get_node(node_id)
            children = [self._node_info(child) for child in node.get_children()]
            children.sort(key=lambda item: (not item["is_variable"], item["name"].casefold()))
            self.children_loaded.emit(node_id, children)
        except Exception as exc:
            message = self._friendly_error(exc)
            self.browse_failed.emit(node_id, message)
            self.log_message.emit(f"读取 {node_id} 的子节点失败：{message}")

    @Slot(str)
    def search_nodes(self, keyword: str) -> None:
        if not self._require_connection():
            self.search_finished.emit([], "尚未连接服务器")
            return
        self._search_cancel.clear()
        keyword = keyword.strip()
        results: list[dict[str, Any]] = []
        try:
            if _NODE_ID_PATTERN.match(keyword):
                node = self.client.get_node(keyword)
                results.append(self._node_info(node, include_data_type=True))
                self.search_finished.emit(results, "已按 NodeId 精确定位")
                return

            query = keyword.casefold()
            queue = deque([self.client.get_objects_node()])
            visited: set[str] = set()
            scanned = 0
            max_scanned = 5000
            max_results = 200
            cancelled = False

            while queue and scanned < max_scanned and len(results) < max_results:
                if self._search_cancel.is_set():
                    cancelled = True
                    break
                parent = queue.popleft()
                try:
                    children = parent.get_children()
                except Exception:
                    continue
                for node in children:
                    if self._search_cancel.is_set():
                        cancelled = True
                        break
                    node_id = node.nodeid.to_string()
                    if node_id in visited:
                        continue
                    visited.add(node_id)
                    scanned += 1
                    try:
                        info = self._node_info(node)
                    except Exception:
                        continue
                    haystack = f"{info['name']}\n{info['browse_name']}\n{node_id}".casefold()
                    if query in haystack:
                        if info["is_variable"]:
                            try:
                                info["data_type"] = node.read_data_type().to_string()
                            except Exception:
                                info["data_type"] = ""
                        results.append(info)
                    queue.append(node)
                    if scanned % 25 == 0:
                        self.search_progress.emit(f"已扫描 {scanned} 个节点，找到 {len(results)} 个匹配项…")
                    if scanned >= max_scanned or len(results) >= max_results:
                        break

            if cancelled:
                message = f"搜索已停止，保留 {len(results)} 个匹配项"
            elif len(results) >= max_results:
                message = f"仅显示前 {max_results} 个结果，请缩小搜索范围"
            elif scanned >= max_scanned:
                message = f"已扫描 {scanned} 个节点并停止，请缩小搜索范围"
            else:
                message = f"搜索完成，共 {len(results)} 个匹配项"
            self.search_finished.emit(results, message)
        except Exception as exc:
            message = self._friendly_error(exc)
            self.search_finished.emit([], f"搜索失败：{message}")
            self.operation_error.emit("搜索失败", message)

    @Slot(dict)
    def subscribe_node(self, node_info: dict[str, Any]) -> None:
        node_id = str(node_info.get("node_id", ""))
        if not node_id:
            return
        if node_id in self.handles:
            self.subscription_added.emit({**node_info, "already_exists": True})
            return
        if not self._require_connection():
            self.subscription_failed.emit(node_id, "尚未连接服务器")
            return
        try:
            node = self.client.get_node(node_id)
            info = self._node_info(node, include_data_type=True)
            if self.subscription is None:
                handler = SubscriptionHandler(self)
                self.subscription = self.client.create_subscription(self.publishing_interval, handler)
                self.log_message.emit(f"订阅已创建，发布周期 {self.publishing_interval} ms。")
            self.handles[node_id] = self.subscription.subscribe_data_change(node)
            self.subscription_added.emit(info)
            self.log_message.emit(f"已订阅 {info['name']}（{node_id}）。")
        except Exception as exc:
            message = self._friendly_error(exc)
            self.subscription_failed.emit(node_id, message)
            self.log_message.emit(f"订阅 {node_id} 失败：{message}")

    @Slot(str)
    def unsubscribe_node(self, node_id: str) -> None:
        handle = self.handles.get(node_id)
        if handle is None:
            self.subscription_removed.emit(node_id)
            return
        try:
            if self.subscription is not None:
                self.subscription.unsubscribe(handle)
            self.log_message.emit(f"已取消订阅 {node_id}。")
        except Exception as exc:
            self.log_message.emit(f"取消订阅时服务器返回：{self._friendly_error(exc)}")
        finally:
            self.handles.pop(node_id, None)
            self.subscription_removed.emit(node_id)

    @Slot()
    def clear_subscriptions(self) -> None:
        for node_id in list(self.handles):
            self.unsubscribe_node(node_id)
        if self.subscription is not None:
            try:
                self.subscription.delete()
            except Exception:
                pass
            self.subscription = None

    def _node_info(self, node: Any, include_data_type: bool = False) -> dict[str, Any]:
        display_name = node.read_display_name().Text or ""
        browse_name = node.read_browse_name().Name or ""
        node_class = node.read_node_class().name
        node_id = node.nodeid.to_string()
        info = {
            "node_id": node_id,
            "name": display_name or browse_name or node_id,
            "browse_name": browse_name,
            "node_class": node_class,
            "is_variable": node_class == ua.NodeClass.Variable.name,
            "data_type": "",
        }
        if include_data_type and info["is_variable"]:
            try:
                info["data_type"] = node.read_data_type().to_string()
            except Exception:
                info["data_type"] = ""
        return info

    def _require_connection(self) -> bool:
        if self.client is not None:
            return True
        self.operation_error.emit("未连接", "请先连接 OPC UA 服务器。")
        return False

    def _close_client(self) -> None:
        if self.subscription is not None:
            try:
                self.subscription.delete()
            except Exception:
                pass
            self.subscription = None
        self.handles.clear()
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception as exc:
                if not self._closing:
                    self.log_message.emit(f"断开连接时忽略错误：{self._friendly_error(exc)}")
            self.client = None

    @staticmethod
    def _friendly_error(exc: Exception) -> str:
        text = str(exc).strip() or exc.__class__.__name__
        return text[:1200]
