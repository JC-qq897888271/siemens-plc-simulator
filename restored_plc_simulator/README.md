# Siemens S7 PLC Simulator

一个基于 `PyQt5 + python-snap7` 的西门子 S7 调试小工具，包含两套工作模式：

- `模拟 PLC`：本地内存模型 + 可选 snap7 虚拟 PLC 服务
- `I/O 监控`：连接真实 PLC，按地址只读监控 DB / M / I / Q

这个项目当前更偏桌面应用，而不是通用 Python 库，所以仓库结构和说明也按“可直接运行、可继续开发”来整理。

## 功能概览

### 模拟 PLC

- 支持 `DB / M / I / Q` 地址读写
- 支持 `BOOL / BYTE / WORD / DWORD / INT / DINT / REAL / STRING`
- 可启动 snap7 虚拟 PLC 服务，供外部软件联调
- 监控块支持拖动、缩放、备注、避免互相覆盖
- `BOOL` 值可直接点击取反
- 其他值可在监控块内直接编辑
- 支持保存 / 加载模拟内存和监控布局

### I/O 监控

- 通过 `python-snap7` 连接真实 PLC
- 支持按地址轮询读取
- 轮询周期可配置
- 支持监控表格 + 可视化卡片
- 数据变化日志带时间戳

## 运行环境

- Windows
- Python 3.9+
- 已安装 `PyQt5`
- 若需虚拟 PLC 或真实 PLC 通讯，需要安装 `python-snap7`

## 安装依赖

```powershell
pip install -r requirements.txt
```

## 启动方式

### 方式 1：直接运行

```powershell
A:\python\python.exe .\restored_plc_simulator\main.py
```

### 方式 2：模块方式运行

```powershell
python -m restored_plc_simulator
```

## 项目结构

```text
西门子PLC模拟/
├─ .gitignore
├─ pyproject.toml
├─ requirements.txt
└─ restored_plc_simulator/
   ├─ __init__.py
   ├─ __main__.py
   ├─ main.py
   ├─ plc_simulator_app.py
   └─ 启动模拟PLC.bat
```

## 开发说明

- 当前核心逻辑还在 `plc_simulator_app.py` 中，后续可以继续拆分为：
  - `memory / snap7 / transport`
  - `widgets / dialogs`
  - `simulator / monitor workspace`
- 运行产物如 `sim_memory.json`、`sim_state.json`、`__pycache__` 已加入 `.gitignore`
- 如果准备公开发布，建议在仓库根目录补上：
  - `LICENSE`
  - 截图
  - 更新日志
  - issue / PR 模板

## 当前已知说明

- 模拟 PLC 模式里的 IP 输入当前主要用于显示和保存配置，底层虚拟服务仍以端口监听为主
- `127.0.0.0/8` 都属于回环地址，因此 `127.0.0.111` 这类地址在本机仍可能连到自己

## 许可证

当前仓库还没有最终许可证。公开上传前，建议先明确是 `MIT`、`Apache-2.0` 还是其他许可证。
