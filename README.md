# Siemens S7 PLC Simulator

> Lightweight desktop simulator and monitor for Siemens S7 workflows.  
> 一个面向西门子 S7 调试、联调与离线验证的轻量桌面工具。

## Overview / 项目简介

**Siemens S7 PLC Simulator** is a PyQt-based desktop application for local PLC simulation, Snap7-based virtual S7 communication, and real PLC address monitoring in one interface.  
**Siemens S7 PLC Simulator** 是一个基于 PyQt5 的桌面工具，把本地 PLC 内存模拟、Snap7 虚拟 S7 服务、真实 PLC 地址监控整合在同一个界面里，适合上位机联调、离线验证和现场排查。

## Screenshots / 界面预览

### Simulator Workspace / 模拟页面

![Simulator Workspace](./docs/images/simulator-page.png)

### Monitor Workspace / 监控页面

![Monitor Workspace](./docs/images/monitor-page.png)

## Highlights / 核心能力

- **PLC Simulator / 模拟 PLC**: simulate DB / M / I / Q memory areas with editable values and visual monitor cards.  
  支持 DB / M / I / Q 地址模拟，支持直接改值、监控表格和监控块展示。
- **Virtual S7 Service / 虚拟 S7 服务**: expose the simulated memory through `python-snap7` for external client integration.  
  可通过 `python-snap7` 启动虚拟 PLC 服务，给外部上位机或测试程序联调。
- **I/O Monitor / I/O 监控**: connect to a real PLC and monitor address values with polling and change logs.  
  可连接真实 PLC，按轮询周期读取地址值，并记录变化日志。
- **Interactive Monitor Cards / 可视监控块**: drag, resize, annotate, and keep cards from overlapping each other.  
  监控块支持拖动、缩放、备注，并避免相互重叠。

## Quick Start / 快速开始

```powershell
pip install -r requirements.txt
python -m restored_plc_simulator
```

You can also run it directly:  
也可以直接运行：

```powershell
A:\python\python.exe .\restored_plc_simulator\main.py
```

## Repository Layout / 项目结构

```text
.
├─ README.md
├─ docs/
│  └─ images/
├─ pyproject.toml
├─ requirements.txt
└─ restored_plc_simulator/
   ├─ README.md
   ├─ main.py
   ├─ plc_simulator_app.py
   ├─ __init__.py
   └─ __main__.py
```

## Notes / 说明

- Detailed implementation notes are available in [restored_plc_simulator/README.md](./restored_plc_simulator/README.md).  
  详细实现说明见 [restored_plc_simulator/README.md](./restored_plc_simulator/README.md)。
- Runtime files such as `sim_memory.json` and `sim_state.json` are already ignored.  
  运行态文件如 `sim_memory.json`、`sim_state.json` 已加入 `.gitignore`。
- Before publishing publicly, adding a `LICENSE` file is strongly recommended.  
  正式公开前，建议补充 `LICENSE` 文件。
