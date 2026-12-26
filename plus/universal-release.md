下载 **iShareScreen-Plus-1.0.11-macOS-Universal.zip** 并解压，将 App 拖入「应用程序」。需要 macOS 15 或更新版本，兼容 Intel 和 Apple 芯片。

### 这次更新

- 修复简体拼音下的中文标点和 Shift 组合输入。按 Shift + /，中文标点模式输入「？」，英文模式输入「?」。
- 修复全屏顶部白线，改进锁屏、解锁和唤醒后的画面恢复。播放时按网络状态调整码率，保持画面分辨率。
- 支持播放远端系统声音。解锁后，可在窗口右上角开启麦克风共享。共享时暂停播放远端声音以避免回声，关麦后恢复。每次连接默认关麦。
- 支持在远端文本框连按两次 Control 触发听写，也可用「Mac mini → 触发远端听写」。远端听写快捷键需设为双击 Control。

### 使用提示

启动后输入远端 Mac 的地址、账号和屏幕共享密码。重新连接时需再次输入密码。SSH 相关功能需要事先配置公钥登录。更新后如遇系统快捷键失效，请在本机「隐私与安全性 → 辅助功能」重新添加当前应用。

共享麦克风需在远端安装 Xcode 命令行工具及 [BlackHole 2ch](https://formulae.brew.sh/cask/blackhole-2ch)，并选它作为输入。使用 Siri 时，接收端会尝试通过非公开的 Core Audio 接口保持送音音量。系统更新后该方法可能失效，届时仍会尝试常规送音。详见[语音设置](https://github.com/MrszhuL/iShareScreen-Plus/blob/v1.0.11/README.md#远端会议和听写)。

安装包包含两种架构的运行环境和 VideoToolbox 前端，无需额外安装 Python 或编译程序。本版使用系统 HEVC 解码。通过 GitHub Actions 在两种架构上验证了签名、解压和运行环境加载。

此版本采用 ad hoc 签名，未经 Apple 公证。如果 macOS 首次提示无法验证开发者，请在确认下载来源后按 [Apple 的说明](https://support.apple.com/zh-cn/102445)在「隐私与安全性」中允许打开。可用随附的 SHA-256 核对下载完整性。

许可证为 AGPL-3.0-or-later。可从本发行版下方下载对应源代码。应用包内保留运行环境的版权及许可证。
