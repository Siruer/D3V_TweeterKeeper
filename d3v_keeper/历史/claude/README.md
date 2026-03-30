# TweeterKeeper - D3V 高音单元保活程序

## 原理
D3V功放在音量过小时高音单元会停止工作，播放 20KHz 超声波信号可让高音单元持续激活，同时人耳几乎无法察觉。

## 功能
- ✅ 持续循环播放 `20khz.wav`，无缝衔接
- ✅ 系统托盘运行，右键菜单操作
- ✅ 音量可调（1% / 3% / 5% / 10% / 15% / 20% / 30% / 50%）
- ✅ 一键静音（暂停信号，不退出程序）
- ✅ 开机自启动开关
- ✅ **完全静默模式** — 隐藏托盘图标，零界面后台运行
- ✅ 热键 `Ctrl+Alt+Shift+T` 从静默模式唤回托盘
- ✅ 记忆上次状态（音量、静默模式等）
- ✅ 防重复启动（同一时间只能运行一个实例）

## 使用方法

### 直接运行（需要 Python 环境）
```
pip install pystray pillow
python tweeter_keeper.py
```

### 打包成独立 EXE（推荐）
```
pip install pyinstaller pystray pillow
build.bat
```
打包完成后在 `dist/` 目录得到 `TweeterKeeper.exe`。

> **注意**：如果使用打包版，`20khz.wav` 已内嵌在 exe 中，无需另外携带。  
> 如果用 Python 直接运行，`20khz.wav` 需与 py 文件在同一目录。  
> 若文件不存在，程序会自动生成一个合成的 20KHz 音频作为替代。

## 文件说明
```
TweeterKeeper.exe   主程序
20khz.wav           20KHz 信号音频（可替换为实际录制文件）
```

## 配置文件位置
`%APPDATA%\TweeterKeeper\config.json`

## 资源占用
| 指标 | 数值 |
|------|------|
| 内存 | ~4-6 MB |
| CPU | <0.1% |
| 磁盘 | ~15 MB（含Python运行时） |

## 静默模式说明
点击托盘菜单中的 **"完全静默运行"** 后：
- 托盘图标消失
- 程序仍在后台继续播放
- 使用 **Ctrl+Alt+Shift+T** 唤回托盘图标
- 此状态会被记忆，下次开机仍为静默模式
- 如需彻底退出，可在任务管理器中结束 `TweeterKeeper.exe` 进程
