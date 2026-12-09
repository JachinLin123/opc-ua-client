# OPC UA 实时订阅客户端

一个基于 Python、PySide6 和 asyncua 的 Windows 桌面 OPC UA 客户端。适合快速浏览服务器节点，并订阅变量节点查看实时数值。

## 功能

- 连接 `opc.tcp://` OPC UA 服务器
- 节点树逐层展开浏览
- 按名称关键字搜索，或使用完整 NodeId 精确定位
- 右键变量节点加入订阅列表
- 实时显示名称、NodeId、数据类型、数值、质量和更新时间
- 取消单个订阅、清空订阅、复制数值和 NodeId
- 独立通信线程，浏览和搜索时界面保持响应
- 运行日志与连接异常提示

## 直接使用 exe

Windows 64 位用户可以在本仓库的 **Releases** 页面下载 `OPCUAClient.exe`，双击运行，无需安装 Python。

1. 输入服务器地址，例如 `opc.tcp://192.168.1.10:4840`。
2. 点击“连接”。
3. 在左侧展开节点树，或输入名称／NodeId 搜索。
4. 右键变量节点，选择“加入订阅列表”。
5. 在右侧查看实时值；选中订阅行后按 `Delete` 可取消订阅。

“发布周期”用于新建订阅，实际周期可能受服务器能力限制。数值通常在变化时更新，而不是无条件定时刷新。

## 从源码运行

建议使用 Python 3.12：

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

## 打包 exe

```bat
build_exe.bat
```

打包结果位于 `dist\OPCUAClient.exe`。

## 运行集成测试

测试会启动本地模拟 OPC UA 服务器，自动验证连接、节点浏览、名称与 NodeId 搜索、实时订阅、取消订阅和断开连接：

```bat
set QT_QPA_PLATFORM=offscreen
.venv\Scripts\python.exe -m tests.test_integration
```

检查打包后的程序能否独立启动：

```bat
dist\OPCUAClient.exe --smoke-test
```

## 项目结构

```text
main.py                 界面与交互
opcua_worker.py         OPC UA 连接、浏览、搜索和订阅
assets/app.ico          应用图标
tests/test_integration.py  本地模拟服务器端到端测试
OPCUAClient.spec        PyInstaller 配置
build_exe.bat           Windows 一键打包脚本
requirements.txt        Python 依赖
```

## 当前限制

- 当前使用匿名连接，尚未提供用户名／密码和证书安全策略配置。
- 名称搜索最多扫描 5000 个节点、返回前 200 个结果；大型服务器建议使用更精确的关键字或完整 NodeId。
- 本工具只浏览和订阅数据，不写入服务器节点值。
