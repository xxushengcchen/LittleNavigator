<p align="center">
  <img src="voice-assistant/app/static/avatar.png" width="96" height="96" alt="小小领航员原角色图标">
</p>

<h1 align="center">小小领航员 · LittleNavigator</h1>

<p align="center">
  <strong>在 iRacing 里按住说话键，问油量、圈速和前后车，松开后听中文回答。</strong>
</p>

<p align="center">
  <a href="https://github.com/xxushengcchen/LittleNavigator/releases/tag/v1.9.5">下载 v1.9.5</a>
  · <a href="docs/guide/user-guide.md">使用指南</a>
  · <a href="docs/releases/v1.9.5.md">更新日志</a>
  · <a href="https://github.com/xxushengcchen/LittleNavigator/issues">反馈问题</a>
</p>

Windows 10 2004+ / Windows 11 x64 · 本地 SenseVoice 语音识别 · 双模型离线 ZipVoice-Distill 播报 · [MITNC-1.0 源码许可](LICENSE)

![比赛控制台的模拟数据、GT3 进站轮位与左下角检查更新入口](docs/ui-preview/v1.9.5/dashboard.png)

## 安装与第一次通话

1. 在 [GitHub Releases](https://github.com/xxushengcchen/LittleNavigator/releases/tag/v1.9.5) 下载 `LittleNavigator-1.9.5-Setup-x64.exe` 和 `SHA256SUMS.txt`。安装包包含两套本地语音模型和 SenseVoice。使用安装版无需另装 Python。
2. 在下载目录运行下方 PowerShell 命令。SHA-256 与清单一致后再运行安装程序。安装包采用现有未签名发布方式。
3. 默认启动尝试监听，会在本机试录约 0.3 秒检查设备。打开「语音输入」，选麦克风并绑定键盘或方向盘按钮，确认监听状态。在「语音播报」选择模型、试听并保存。
4. 要问比赛遥测，在「AI 工程师」配置并启用模型服务。进入 iRacing，按住说话键说「还剩多少时间」，松开等待回答。

```powershell
Get-FileHash .\LittleNavigator-1.9.5-Setup-x64.exe -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

没有启动游戏时，可从安装目录运行 `.\小小领航员.exe --sim`。界面会标记模拟遥测。 [完整安装和设备设置](docs/guide/user-guide.md)

## 检查更新

从 v1.9.5 起，在左下角版本号旁或右上角「关于」中点击 **检查更新**，即可查询 GitHub 上的最新正式版。程序只在你点击后检查。发现新版时可打开对应的发布页，校验安装包后退出程序再安装。[更新与赛前检查](docs/guide/v1.9.5-update.md)

## 两款离线播报模型

在 **语音播报 → 本地离线 ZipVoice → 本地语音模型** 中选择。可以用同一句测试话术试听两个模型，再点击 **保存语音合成设置** 切换比赛播报。两款模型均在本机 CPU 上运行，无需 API Key，并支持 Team Radio 音效。

| 模型 | 来源与选择 |
| --- | --- |
| `naidou` | 原安装包的模型，升级后的默认项。原有模型目录和自定义参考音设置继续适用。 |
| `naiwa` | 桃园女声训练版。随包采用该模型的权重和配套参考音，适合先与 `naidou` 对照试听。 |

![语音播报页，当前播报为 naidou，已选 naiwa 供试听](docs/ui-preview/v1.9.0/local-voices.webp)

## 比赛里怎么用

| 场景 | 可以这样说 | 所需功能 |
| --- | --- | --- |
| 算续航 | 油还够吗？目前有多少油？ | AI 工程师与实时遥测 |
| 看比赛进度 | 还剩多少时间？比赛还剩几圈？ | AI 工程师与实时遥测 |
| 找速度损失 | 我上一圈哪一段慢？第二段用了多少秒？ | AI 工程师与官方分段数据 |
| 看位置和差距 | 我在同组第几？前车差多少秒？ | AI 工程师与实时遥测 |
| 调整进站服务 | 取消换胎。只换左侧轮胎。加十升油。 | 手动启用语音进站控制 |
| 接听赛事提醒 | 在比赛中接收主动提示 | 使用本地播报，关闭方法见[使用指南](docs/guide/user-guide.md) |

进站控制使用本地确定性口令并等待游戏状态读回。涉及多个服务时请分开说。加油只执行明确的 1–120 整数升，无法确定完赛油量时会明确说明。AI 工程师、语音进站控制和游戏内 Overlay 均需手动启用。 [能力与边界](docs/guide/capabilities-and-limits.md)

## 界面与快捷键

| 想做什么 | 位置或操作 |
| --- | --- |
| 查看当前回答、遥测与进站状态 | 比赛控制台 |
| 检索问答和排查延迟 | 问答记录、诊断统计 |
| 改麦克风、说话键或播报模型 | 语音输入、语音播报 |
| 接入 AI 服务、赛后复盘 | AI 工程师 |
| 启用或查看本地进站控制 | 进站控制 |
| 检查一句话会进入哪条处理路径 | 文字试问，先预检再执行 |
| 快速跳页或输入问题 | `Ctrl+K` |
| 显示或隐藏已启用的游戏内 Overlay | `Ctrl+Alt+O` |
| 调整 Overlay 位置和大小 | `Ctrl+Alt+L`，完成后再按一次退出 |

顶栏可切换日间、夜间和跟随系统。官网静态源码位于 [website/](website/README.md)，包含下载安装、使用指南和版本记录。

## 排错与隐私

| 现象 | 先检查 |
| --- | --- |
| 主界面没有真实遥测 | iRacing 是否已进入会话，软件当前是否以 `--sim` 启动 |
| 按键后没识别到问题 | 是否启用监听，Windows 麦克风权限、输入设备和 PTT 绑定是否正确 |
| 有文字但没有声音 | 主音量和输出设备，所选模型能否通过「合成并试听」，播报适配器是否为「关闭播报」 |
| 修改进站服务未成功 | 「进站控制」是否开启，回答是否有游戏读回，口令是否具体 |
| AI 模型请求失败 | [AI 配置指南](docs/guide/api-setup.md) 中的服务地址、模型名、密钥与网络检查 |

本地识别、本地播报和本地进站控制在你的 Windows 电脑上运行。启用 AI 或云端播报后，配置的服务商会收到处理该请求所需的输入。界面输入的 API Key 仅在当前进程中生效。安装版配置、日志与状态位于 `%LOCALAPPDATA%\LittleNavigator`，升级会保留它们。反馈问题时可以手动导出日志，分享前检查其中的路径和内容。

## 源码运行与贡献

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r voice-assistant/requirements-tested.txt
.\.venv\Scripts\python.exe scripts/import_runtime_assets.py --from "$env:LOCALAPPDATA\Programs\LittleNavigator"
Set-Location voice-assistant
..\.venv\Scripts\python.exe -m app.desktop --sim
```

[开发指南](DEVELOPMENT.md)包含本地模型准备、回归测试和 Windows 安装包构建步骤。提交改动前请阅读[贡献指南](CONTRIBUTING.md)。本项目与 iRacing 官方无关。

## 源码许可

当前仓库的自有源代码采用 [MIT + NO CLAUDE License（MITNC-1.0）](LICENSE)。第 2 条排除 Anthropic, PBC 及条款定义的其他主体。其他使用者可在遵守声明保留和再分发条件的前提下使用、修改、分发和商用。该许可对特定主体设限，属于源码可用许可。

本次换证从 v1.9.5 发布后的变更提交起生效。已发布的 v1.9.5 源码仍适用 MIT，详见[许可证变更说明](LICENSE-CHANGE.md)。官方安装包、素材和第三方组件分别适用[安装包许可](INSTALLER-EULA.md)、[素材许可](ASSETS-LICENSE.md)和[第三方说明](THIRD_PARTY_NOTICES.md)。

## 致谢

🤝 感谢 **@oo**、**MoonDrop**、**IFP Wargame** 的赞助支持，以及 **Drag-On XTT Racing** 车队的支持。

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/ifp-wargame-dark.png">
    <img src="assets/readme/ifp-wargame.png" width="130" align="middle" alt="IFP Wargame">
  </picture>
  &nbsp;
  <picture>
    <img src="assets/readme/drag-on-xtt.png" width="220" align="middle" alt="Drag-On XTT Racing">
  </picture>
</p>
<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/moondrop-dark.png">
    <img src="assets/readme/moondrop.png" width="140" align="middle" alt="MoonDrop 五款标识：水月雨横向字标">
  </picture>
  &nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/moondrop-racing-dark.png">
    <img src="assets/readme/moondrop-racing.png" width="150" align="middle" alt="MoonDrop 五款标识：Racing 字标">
  </picture>
  &nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/moondrop-signature-dark.png">
    <img src="assets/readme/moondrop-signature.png" width="160" align="middle" alt="MoonDrop 五款标识：手写签名">
  </picture>
  &nbsp;
  <picture>
    <img src="assets/readme/moondrop-headphones.png" width="150" align="middle" alt="MoonDrop 五款标识：粉色耳机人物标">
  </picture>
  &nbsp;
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/moondrop-symbol-dark.png">
    <img src="assets/readme/moondrop-symbol.png" width="88" align="middle" alt="MoonDrop 五款标识：黑色图形标">
  </picture>
</p>

---

作者与维护者：[@xxushengcchen](https://github.com/xxushengcchen)。源代码许可见 [LICENSE](LICENSE)。
