# RemoteKeys 遥控助手

把 Beauty-R1 这类廉价的抖音蓝牙遥控器变成电脑上的快捷键控制器。

这类遥控器按键时会模拟一段鼠标拖动，直接连电脑只会让光标乱跳。RemoteKeys 接管遥控器，识别出按下的是哪个键，再执行你设定的动作。

## 功能

- 可视化改键：在遥控器示意图上点选按键，按下实体键时实时高亮
- 每个键可分别设置单击、双击；支持持续按压或连续触发的键还可以设置长按
- 动作类型：快捷键、媒体控制、鼠标滚轮、打开应用、两个动作交替执行、切换方案
- 多套方案，支持复制、导入和导出，修改即时生效
- 校准向导：跟着提示按一遍，即可适配其他批次或型号的遥控器
- 托盘常驻、开机自启、断线自动重连
- 诊断页可查看和录制原始事件，导出的诊断信息不含蓝牙地址

## 支持情况

| 系统 | 状态 | 接管方式 |
| --- | --- | --- |
| Linux（X11 / Wayland） | 可用 | evdev 独占 + uinput |
| Windows 10 / 11 | 测试版 | Interception 驱动，或实验性免驱动模式 |
| macOS 12+ | 测试版 | IOHID 独占 + CGEvent |

内置规则来自 Beauty-R1（`0e05:0a00`）的实测数据。这款遥控器的四个方向键支持固件自带的长按，其他按键只支持单击和双击。

程序默认只接管已知的遥控器。其他设备需要你在“设备”页手动添加并完成校准。

## 安装

从 Releases 下载对应系统的压缩包。安装包没有商业签名，首次运行时系统可能提示风险。

### Linux

```sh
sudo sh install-udev.sh   # 源码运行时位于 packaging/linux/
./RemoteKeys
```

这条 udev 规则只向当前登录用户开放 Beauty-R1 和 `/dev/uinput`。使用其他遥控器时，请按规则文件中的示例补充它的厂商和产品 ID。

### Windows

1. 从 [Interception](https://github.com/oblitum/Interception/releases) 下载驱动，以管理员身份运行 `install-interception.exe /install` 并重启。
2. 在 RemoteKeys 的“设置”页选择 `library/x64/interception.dll`，然后重启程序。

Interception 是第三方驱动，按其自身许可使用，本项目不附带它。部分游戏的反作弊系统会拒绝这类驱动。

不想安装驱动时，可以在设置中开启免驱动模式。该模式只能尽量屏蔽遥控器的原始输入，可能漏出个别点击。

### macOS

首次打开若被拦截，请到“系统设置 → 隐私与安全性”中选择“仍要打开”。然后授予 RemoteKeys“输入监控”和“辅助功能”权限，并重启程序。

## 使用

1. 在系统蓝牙设置中配对遥控器。
2. 打开 RemoteKeys，在“按键”页勾选测试模式，逐个按键确认识别正确。
3. 如果识别不到或识别错误，到“设备”页点击“校准此遥控器”。

## 从源码运行

需要 Python 3.10 或更高版本。

```sh
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m remote_keys
```

常用参数：

- `--demo`：用模拟设备预览界面
- `--headless`：不显示界面，在终端中运行
- `--hidden`：启动时隐藏到托盘
- `--replay 文件.jsonl`：解析录制的事件

测试与打包：

```sh
pytest
pyinstaller packaging/remote-keys.spec
```

推送 `v*` 标签后，GitHub Actions 会构建三个平台的安装包并发布。

## 配置位置

- Linux：`~/.config/remote-keys/config.json`
- Windows：`%APPDATA%\RemoteKeys\config.json`
- macOS：`~/Library/Application Support/RemoteKeys/config.json`

## 项目结构

```
remote_keys/core/      事件、手势解码、校准、触发判定、动作和配置
remote_keys/backends/  各平台的输入接管与按键输出
remote_keys/ui/        Qt 界面
remote_keys/data/      内置设备定义和默认方案
```

## 许可

MIT
