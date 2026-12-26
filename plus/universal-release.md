下载 **iShareScreen-Plus-1.0.15-macOS-Universal.zip** 并解压，将 App 拖入「应用程序」。需要 macOS 15 或更新版本，兼容 Intel 和 Apple 芯片。

### 这次更新

- 接收到远端声音时才打开本机播放设备。静音、共享麦克风或持续无声约 3 秒后关闭音频流，恢复声音时自动重新打开。
- 改进音频设备启动、停止及异常退出时的资源清理，减少长时间运行时音频会话残留。
- 保留帧率上限选择和全屏指针修复。

### 使用提示

启动后输入远端 Mac 的地址、账号和屏幕共享密码。重新连接时需再次输入密码。SSH 相关功能需要事先配置公钥登录。更新后如遇系统快捷键失效，请在本机「隐私与安全性 → 辅助功能」重新添加当前应用。

共享麦克风需在远端安装 Xcode 命令行工具及 [BlackHole 2ch](https://formulae.brew.sh/cask/blackhole-2ch)，并选它作为输入。使用 Siri 时，接收端会尝试通过非公开的 Core Audio 接口保持送音音量。系统更新后该方法可能失效，届时仍会尝试常规送音。详见[语音设置](https://github.com/MrszhuL/iShareScreen-Plus/blob/v1.0.15/README.md#远端会议和听写)。

安装包包含两种架构的运行环境和 VideoToolbox 前端，无需额外安装 Python 或编译程序。本版使用系统 HEVC 解码。通过 GitHub Actions 在两种架构上验证了签名、解压和运行环境加载。

此版本采用 ad hoc 签名，未经 Apple 公证。如果 macOS 首次提示无法验证开发者，请在确认下载来源后按 [Apple 的说明](https://support.apple.com/zh-cn/102445)在「隐私与安全性」中允许打开。可用随附的 SHA-256 核对下载完整性。

许可证为 AGPL-3.0-or-later。可从本发行版下方下载对应源代码。应用包内保留运行环境的版权及许可证。
