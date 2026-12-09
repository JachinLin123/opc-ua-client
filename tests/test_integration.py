from __future__ import annotations

import asyncio
import multiprocessing as mp
import os
import socket
import time
from pathlib import Path
from queue import Empty

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from asyncua import Server
from PySide6.QtWidgets import QApplication, QMessageBox

from main import INFO_ROLE, LOADED_ROLE, MainWindow


def run_demo_server(port: int, ready: mp.Queue) -> None:
    async def serve() -> None:
        server = Server()
        await server.init()
        server.set_endpoint(f"opc.tcp://127.0.0.1:{port}")
        namespace = await server.register_namespace("urn:opcua-client:integration-test")
        device = await server.nodes.objects.add_object(namespace, "DemoDevice")
        temperature = await device.add_variable(namespace, "Temperature", 20.0)
        pressure = await device.add_variable(namespace, "Pressure", 1.0)
        running = await device.add_variable(namespace, "Running", True)
        await server.start()
        ready.put(("ready", namespace))
        counter = 0
        try:
            while True:
                counter += 1
                await temperature.write_value(20.0 + (counter % 50) / 10.0)
                await pressure.write_value(1.0 + (counter % 20) / 100.0)
                await running.write_value(bool(counter % 2))
                await asyncio.sleep(0.1)
        finally:
            await server.stop()

    asyncio.run(serve())


def wait_until(app: QApplication, predicate, timeout: float = 15.0, description: str = "条件") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"等待{description}超时")


def run_integration_test() -> None:
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.interval_spin.setValue(100)
    errors: list[str] = []
    QMessageBox.critical = lambda *args: errors.append(str(args))  # type: ignore[method-assign]
    QMessageBox.warning = lambda *args: errors.append(str(args))  # type: ignore[method-assign]
    QMessageBox.information = lambda *args: errors.append(str(args))  # type: ignore[method-assign]

    try:
        window.url_edit.setText(f"opc.tcp://127.0.0.1:{TEST_PORT}")
        window.connect_button.click()
        wait_until(app, lambda: window.connected, description="连接服务器")
        assert not errors, errors

        wait_until(
            app,
            lambda: window.node_tree.topLevelItemCount() == 1
            and window.node_tree.topLevelItem(0).data(0, LOADED_ROLE) is True
            and window.node_tree.topLevelItem(0).childCount() > 0,
            description="加载 Objects 子节点",
        )
        root = window.node_tree.topLevelItem(0)
        device_items = [root.child(i) for i in range(root.childCount())]
        assert any(item.text(0) == "DemoDevice" for item in device_items), "节点树缺少 DemoDevice"
        print("PASS 连接服务器与节点树浏览")

        window.search_edit.setText("Temperature")
        window.search_button.click()
        wait_until(app, lambda: not window.searching, description="名称搜索")
        assert window.search_tree.topLevelItemCount() == 1
        result = window.search_tree.topLevelItem(0)
        assert result.text(0) == "Temperature"
        node_info = result.data(0, INFO_ROLE)
        assert node_info["is_variable"] is True
        print("PASS 按名称查找变量节点")

        window._add_tree_item(result)
        wait_until(app, lambda: window.subscription_table.rowCount() == 1, description="添加订阅")
        wait_until(
            app,
            lambda: window.subscription_table.item(0, 3).text() not in ("等待数据…", "", "—"),
            description="收到首个订阅值",
        )
        first_value = window.subscription_table.item(0, 3).text()
        wait_until(app, lambda: window.update_count >= 4, description="连续实时更新")
        assert window.subscription_table.item(0, 4).text() == "Good"
        print(f"PASS 实时订阅更新（首值 {first_value}，更新 {window.update_count} 次）")

        window.search_edit.setText(node_info["node_id"])
        window.search_button.click()
        wait_until(app, lambda: not window.searching, description="NodeId 精确搜索")
        assert window.search_tree.topLevelItemCount() == 1
        assert window.search_tree.topLevelItem(0).text(1) == node_info["node_id"]
        print("PASS 按完整 NodeId 精确定位")

        window.subscription_table.selectRow(0)
        window._remove_selected_subscriptions()
        wait_until(app, lambda: window.subscription_table.rowCount() == 0, description="取消订阅")
        print("PASS 取消订阅")

        window.connect_button.click()
        wait_until(app, lambda: not window.connected, description="断开连接")
        assert window.subscription_table.rowCount() == 0
        assert not errors, errors
        print("PASS 断开连接与界面清理")
    finally:
        window.close()
        app.processEvents()


if __name__ == "__main__":
    mp.freeze_support()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        TEST_PORT = sock.getsockname()[1]

    ready_queue: mp.Queue = mp.Queue()
    process = mp.Process(target=run_demo_server, args=(TEST_PORT, ready_queue))
    process.start()
    try:
        message = ready_queue.get(timeout=20)
        assert message[0] == "ready"
        run_integration_test()
        print("ALL INTEGRATION TESTS PASSED")
    except Empty:
        raise RuntimeError("模拟 OPC UA 服务器启动超时")
    finally:
        process.terminate()
        process.join(timeout=10)
        if process.is_alive():
            process.kill()
