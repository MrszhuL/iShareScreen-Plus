下载 **iShareScreen-Plus-1.0.1-macOS-Universal.zip** 并解压，将 App 拖入「应用程序」。需要 macOS 15 或更新版本，兼容 Intel 和 Apple 芯片。启动后输入远端 Mac 的地址、账号和屏幕共享密码。SSH 相关功能需要事先配置公钥登录。

安装包包含两种架构的运行环境和 VideoToolbox 前端，无需额外安装 Python 或编译程序。本版使用系统 HEVC 解码。通过 GitHub Actions 在两种架构上验证了签名、解压和运行环境加载。

此版本采用 ad hoc 签名，未经 Apple 公证。如果 macOS 首次提示无法验证开发者，请在确认下载来源后按 [Apple 的说明](https://support.apple.com/zh-cn/102445)在「隐私与安全性」中允许打开。可用随附的 SHA-256 核对下载完整性。

许可证为 AGPL-3.0-or-later。可从本发行版下方下载对应源代码。应用包内保留运行环境的版权及许可证。
