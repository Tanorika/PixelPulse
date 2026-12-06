# PixelPulse Desktop

适用于 VRChat 的 Windows 蓝牙（BLE）心率桥接客户端，通过标准蓝牙心率协议采集心率并通过 OSC 发送至 VRChat。

## 主要特性

- **标准 BLE 心率采集**：支持广播标准 Heart Rate Service（`0x180D` / `0x2A37`）的手表、手环与心率带，支持 8/16 位 BPM、接触状态与 RR 间期解析。
- **断连 / 弱信号 30 秒保底（Fallback）**：监测到有效心率后若发生蓝牙闪断、短暂未贴合或手表上报中断，30 秒内保持上一次有效心率与 `Alive` 保活翻转，超时后再自动归零交由 Avatar 固定心率接管；手动暂停或重置会立即归零。
- **简洁桌面端与系统托盘**：基于 PySide6 的深色界面，支持设备扫描、高级 OSC 参数设置、单实例防多开，配置保存后下次启动自动连接并最小化至托盘运行。

## 目录结构

```text
├── bleclient.py             # PC 端入口（调试模式）
├── bleclient.pyw            # PC 端入口（Windows 无控制台）
├── pixelpulse/              # 核心源码（BLE 扫描连接、OSC 发送、配置存储与界面）
├── tests/                   # Python 单元测试
├── tools/                   # Windows EXE 打包与启动验证脚本
├── PixelPulse.spec          # PyInstaller 打包配置
├── requirements.txt         # 运行依赖
└── requirements-build.txt   # 打包依赖
```

## 快速开始（源码运行）

需要 **Python 3.10+**（Windows 10 / 11）：

```powershell
python -m pip install -r requirements.txt
python bleclient.py
```

无蓝牙设备的界面预览模式：

```powershell
python bleclient.py --preview
```

运行单元测试：

```powershell
python -m unittest discover -s tests -v
```

## 打包 Windows EXE

```powershell
python -m pip install -r requirements-build.txt
python tools/build_windows.py
```

构建产物将生成于 `dist/PixelPulse/PixelPulse.exe` 与 `release/PixelPulse-Windows-v1.0.0.zip`。

## OSC 发送协议

默认发送至 `127.0.0.1:9000`（可在界面「高级设置」中修改地址、端口与参数前缀）：

- `/avatar/parameters/<Prefix>/Live`（`int`，当前心率 `1–255`，无有效输入时发送 `0`）
- `/avatar/parameters/<Prefix>/Alive`（`bool`，有效心率期间每秒翻转一次）

请在 VRChat 轮盘中开启 **Options → OSC → Enabled**。
