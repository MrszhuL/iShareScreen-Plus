# iShareScreen Plus

用于连接自己有权访问的 Mac 的 macOS 屏幕共享客户端。基于 [iShareScreen](https://github.com/Chapoly1305/iShareScreen)，增加原生连接面板和 Mac 到 Mac 的输入与文件功能。

- 使用 VideoToolbox 解码 HEVC，连接面板显示是否启用了硬件解码。
- 在连接面板或「Mac mini → 帧率上限」选择 15、24、30、45、60、90 或 120 FPS。默认 60 FPS，切换后立即生效并自动保存。实际帧率只统计提交的新画面，静止时可降到 0 FPS。提高上限不会插帧。
- 启动时目标码率为 20 Mbps，远端锁屏时最高为 20 Mbps。解锁后逐步回升到 50 Mbps，网络允许时最高可达 65 Mbps，拥堵时最低为 18 Mbps。分辨率保持不变。
- 本机唤醒或远端解锁后若画面停住，会尝试请求新的关键帧。也可在「Mac mini」菜单中选择「刷新远程画面」或「重新连接…」。
- 开启 SSH 双路传输后，最初约 25 秒两路共同传输视频，随后一路专传视频，另一路传输键鼠、控制和同步数据。
- 支持快捷键转发、双向剪贴板、部分输入源同步、SFTP 文件传输，以及可调速的触控板滚动。
- 开启输入法同步并解锁远端后，简体拼音会保留本机键盘产生的中文标点。例如 Shift + / 可输入「？」，切换英文后可输入「?」。标点通过按键发送，不占用剪贴板。
- 默认播放远端系统声音。在「Mac mini」菜单可静音。麦克风每次连接都默认关闭，只通过本机远程窗口右上角的按钮开启。
- 鼠标离开远程画面后停止转发。触控板多指横滑切换桌面由本机处理。
- 连接期间显示一个 Dock 图标。「Mac mini」菜单提供连接面板与断开入口。

## 远端会议和听写

在远端 Mac 安装 [BlackHole 2ch](https://formulae.brew.sh/cask/blackhole-2ch)，在会议软件或听写设置里将输入设备选为 BlackHole 2ch。解锁远端后，点本机远程窗口右上角的「麦克风 关」，按 macOS 提示授权。全屏时把指针移到屏幕最上沿即可看到标题栏。

共享麦克风时会暂停播放远端声音，避免听到自己的回声。这期间也听不到通话对方的声音。关闭共享约 0.35 秒后恢复原先的播放或静音状态，不补播暂停期间的声音。

Plus 优先通过只含 BlackHole 2ch 的临时私有音频设备送音。远端听写快捷键若是连按两次 Control，请先打开麦克风，点入远端文本框，在已授权键盘接管的远程窗口中连按两次 Control。也可点本机「Mac mini」菜单中的「触发远端听写」。两台 Mac 的快捷键设置保持不变。

为了避免 Siri 聆听时把送音进程静音，远端接收器会尝试在共享期间对 BlackHole 2ch 使用 Core Audio 的非公开接口 `AudioDeviceDuck`。请求系数为 0.99999，关闭时释放。该接口若不可用，仍会尝试常规送音。它不改动默认设备或系统音量滑块。

「发送中」表示正在等待远端确认。「有声音」和「音量低」表示 BlackHole 已处理音频，后者也包括静音。将鼠标停在按钮上可以查看提示。切换窗口期间共享仍会继续。再次点击按钮、断开、锁屏或本机休眠会停止共享，重连后需手动开启。声音通过已有 SSH 连接传输，接收端只向 BlackHole 2ch 输出，不会更改默认设备。

## 下载现成应用

前往 [GitHub Releases](https://github.com/MrszhuL/iShareScreen-Plus/releases/latest)，下载 macOS Universal ZIP 并解压。它同时支持 Intel 和 Apple 芯片，适用 macOS 15 或更新版本。如果系统首次拦截打开，可核对下载来源及校验值后，按 [Apple 的说明](https://support.apple.com/zh-cn/102445)在「隐私与安全性」中允许打开。

## 构建 macOS 应用

构建需要 macOS 15 或更新版本、Xcode Command Line Tools、Homebrew 和 Python 3.14。Apple 芯片的自建版本需使用原生 Homebrew。本发布在 Intel Mac 上验证。

```sh
brew install python@3.14
git clone https://github.com/MrszhuL/iShareScreen-Plus.git
cd iShareScreen-Plus
./build-app.sh
open "build/iShareScreen Plus.app"
```

脚本安装声明的 Python 依赖，编译原生窗口与显示组件，生成并验证本地签名的 `.app`，最后运行无需远端的自检。应用构建完成后可以从 Finder 移到「应用程序」。本仓库也提供本地构建所需源码。

## 连到你的 Mac

1. 在远端 Mac 的「系统设置 → 通用 → 共享」开启屏幕共享，允许你的账号访问。连接端和远端应处于彼此可达的网络。支持主机名和 IPv4 地址。
2. 使用默认的 SSH 可靠传输，或需要剪贴板、输入法及文件功能时，在远端开启「远程登录」，安装系统命令行工具。事先配置 SSH 公钥登录，通过可信渠道核对主机指纹，并用 `ssh -o BatchMode=yes 用户@地址 true` 验证连接。程序使用系统 SSH 配置及已知主机记录。
3. 在应用输入地址和 macOS 短用户名，然后输入屏幕共享密码。应用仅保存地址、用户名与本地偏好。
4. 转发系统快捷键需要在本机「隐私与安全性 → 辅助功能」中允许这份应用。重新构建并签名后可能需要重新授权。

公开版支持 HEVC 画面和远端系统声音。兼容性和实际帧率取决于两台 Mac、系统版本和网络。重新连接需要再次输入屏幕共享密码。文件接收目录为接收端的 `~/Downloads/iShareScreen`。

## 源码与许可

- Swift 窗口和 macOS 集成在 [plus](plus)。
- 屏幕共享与解码在 [src/isharescreen](src/isharescreen)。
- 上游基线为 `ca052dc80ad0ed612fb9e9e5e832ea50f5f8b6e5`，保留[上游项目说明](README.upstream.md)及版权声明。
- 本项目使用 [GNU AGPL-3.0-or-later](LICENSE)。脚本构建时安装的第三方依赖按各自许可证使用。
