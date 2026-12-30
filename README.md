<p align="center">
  <img src="voice-assistant/app/static/avatar.png" width="96" height="96" alt="小小领航员原角色图标">
</p>

<h1 align="center">小小领航员 · LittleNavigator</h1>

<p align="center">
  <strong>iRacing 中文语音工程师。按住说话键问「油还够跑几圈」，松开后听回答。</strong>
</p>

<p align="center">
  <a href="https://github.com/xxushengcchen/LittleNavigator/releases/tag/v2.1.1"><strong>下载 Windows 版 v2.1.1</strong></a>
  · <a href="docs/guide/user-guide.md"><strong>从零开始看图设置</strong></a>
  · <a href="docs/guide/user-guide.md#12-按症状排错">遇到问题</a>
  · <a href="docs/README.md">全部文档</a>
</p>

小小领航员读取 iRacing 的实时比赛数据，帮你在驾驶时查油量、问圈速、听车距变化，也能按明确口令调整下一次进站服务。中文识别和两套播报声音都随安装包提供。**油量、圈速、前后车等常用问答可以离线使用，无需 API Key。** AI 工程师可按需接入，语音改车需要单独开启。

适用于 **Windows 10 2004 及以上或 Windows 11 x64**。安装版无需 Python。已有旧版可直接看[升级与备份](docs/guide/user-guide.md#13-退出更新和卸载)。

![v2.0.0 比赛控制台，AI 工程师关闭时本地回答剩余油量，右边显示下次进站的轮位勾选。图中为模拟数据](website/assets/guide/dashboard.png)

**[v2.1.1 支持在软件内反馈问题](docs/releases/v2.1.1.md)。** 先在本机查看描述、软件版本和日志摘要，核对后再决定是否发送。发送开关默认关闭。[查看反馈步骤与隐私说明](docs/guide/v2.1.1-feedback.md)

问答默认本地优先，在「AI 工程师」可改为「全部问答优先走 LLM」。[查看设置和回退说明](docs/guide/v2.1.0-settings.md)

## 第一次用，先听到声音

1. 在 [v2.1.1 发布页](https://github.com/xxushengcchen/LittleNavigator/releases/tag/v2.1.1) 展开 **Assets**，下载 [Windows 安装程序](https://github.com/xxushengcchen/LittleNavigator/releases/download/v2.1.1/LittleNavigator-2.1.1-Setup-x64.exe)（约 620 MiB）和 [SHA256SUMS.txt](https://github.com/xxushengcchen/LittleNavigator/releases/download/v2.1.1/SHA256SUMS.txt)。`Source code` 是给开发者用的源码。
2. 在下载文件夹的地址栏输入 `powershell`，回车。运行下方两行。此版安装包未签名，请核对来源，确认两行校验值的 64 个十六进制字符完全一致后再双击安装。详见[图文指南第一节](docs/guide/user-guide.md#01-下载和校验)。

   ```powershell
   (Get-FileHash -LiteralPath '.\LittleNavigator-2.1.1-Setup-x64.exe' -Algorithm SHA256).Hash
   Get-Content -LiteralPath '.\SHA256SUMS.txt'
   ```

3. 打开 **语音播报**，选择比赛用的耳机，调低主音量。选 **本地离线 ZipVoice**，用同一句「黄旗警告」分别试听 **Estara** 和 **Vesperis**，选好再点 **保存语音合成设置**。
4. 打开 **语音输入**，选麦克风。点 **试录转写 2 秒** 后说「只换左侧轮胎」，确认文字正确，点 **用这段文字预检**。默认关闭进站控制，看到「当前无法执行」符合预期。试录和预检都不会改车。

默认启动会在本机试录约 0.3 秒检查设备，再尝试开启按键监听。希望第一次运行就不访问麦克风，可以按[手动启动说明](docs/guide/user-guide.md#02-安装和首次启动)操作。

## 两款本地播报音色

| 音色 | 听感 | v2.0.0 旧名及配置 ID |
| --- | --- | --- |
| **Estara** | 清亮利落 | `naidou` |
| **Vesperis** | 柔和舒缓 | `naiwa` |

两款都能在本机播报中文，无需密钥。初次安装默认使用 Estara。从 v2.0.1 起，安装版仅显示英文音色名。升级后保留原有选择。[对比试听与切换方法](docs/guide/user-guide.md#03-先让耳机出声) · [查看新版音色选择框](website/assets/guide/voices.png)

## 选择你想用的功能

| 想做什么 | 需要准备 | 下一步 |
| --- | --- | --- |
| 暂时不开游戏，熟悉界面 | 本地安装版 | [使用模拟遥测](docs/guide/user-guide.md#14-进阶启动和数据位置) |
| 看油量、名次和下一次进站 | 进入 iRacing 驾驶位 | [核对游戏连接](docs/guide/user-guide.md#先确认读到的是自己的车) |
| 问「我还剩多少升油」 | 游戏有读数，保留本地播报 | [试用离线问答](docs/guide/v2.0.0-offline-qa.md) → [练习赛问第一句](docs/guide/user-guide.md#07-练习赛第一次问答) |
| 让模型补充分析或接手低分问题 | 启用 AI 工程师，配置问答模型 | [填写接口和密钥](docs/guide/api-setup.md) |
| 听就位、邻车趋势、半程和完赛提醒 | 本地播报就绪，符合事件触发条件 | [主动赛事无线电](docs/guide/user-guide.md#主动赛事无线电) |
| 用语音换胎、加油、快修或清洁挡风 | 实际游戏连接，单独授权进站控制，无需 AI | [逐项练习并核对四轮](docs/guide/user-guide.md#09-设置下一次进站) |
| 在游戏里直接看到识别结果和回答 | 在 AI 工程师页独立开启 Overlay | [悬浮窗设置](docs/guide/user-guide.md#10-调整游戏内悬浮窗) |

> **开赛前先在练习赛试一次。** 语音改车开启后，明确口令松键即可执行。文字试问里的「执行并播报（更改进站设置）」也会实际改动。回读不确定时先核对游戏黑框，避免重复下令。

## 上车之后

按住 **右 Ctrl** 或自己绑定的方向盘按钮，说完一句再松开。先问「我还剩多少升油」，再跑几个有效圈，试试「我上一圈多少」「前后车各差几秒」。`—` 表示缺少可靠读数。油耗和续航是估算值，重要决定请与游戏核对。

| 快捷键 | 操作 |
| --- | --- |
| `Ctrl + K` | 在软件里查找页面或进入试问 |
| `Ctrl + Alt + O` | 临时显示或隐藏已启用的悬浮窗 |
| `Ctrl + Alt + L` | 移动或缩放悬浮窗，再按一次退出布局模式 |

[赛前核对单](docs/guide/user-guide.md#赛前核对单) · [常用问法与能力边界](docs/guide/capabilities-and-limits.md) · [赛后复盘与日志](docs/guide/user-guide.md#11-赛后复盘和导出日志)

## 更新、隐私与反馈

- **更新** 从 v1.9.5 起，在左下角版本号旁或右上角「关于」中点击 **检查更新** 才会查询 GitHub。新版需手动下载、校验和安装。[本版改动](docs/releases/v2.1.1.md) · [历次更新](RELEASE_NOTES.md)
- **隐私** 本地 SenseVoice 识别和 ZipVoice 播报在电脑上运行。使用云端问答或云端语音时，相应服务会收到必要文本或比赛数据。模拟模式仍可能调用云服务。问答密钥由 Windows 按当前用户加密保存。界面填写的云端语音密钥仍只在本次运行中有效。
- **反馈** 在「工具 → 反馈问题」写下操作和现象，点「检查并预览」。核对全文、勾选本次发送开关并点「发送反馈」后，才会通过 Google 转交给开发者。网络服务可见请求 IP。不会附加日志原文、问答记录或录音。检查可能漏掉个人信息，请自行复核。也可先[按症状排查](docs/guide/user-guide.md#12-按症状排错)，或用脱敏信息[提交公开 Issue](https://github.com/xxushengcchen/LittleNavigator/issues)。漏洞请按[安全策略](SECURITY.md)私下报告。

## 开发与贡献

[开发指南](DEVELOPMENT.md) 包含运行源码、导入本地语音资源、测试和构建安装包的步骤。修改前请阅读[贡献指南](CONTRIBUTING.md)。

- [客户端源码导航](voice-assistant/README.md) 介绍桌面窗口、本地服务、语音和比赛数据的入口。
- [官网与离线指南](website/README.md) 说明如何预览、同步指南和部署静态文件。
- [文档目录](docs/README.md) 汇总玩家指南、版本记录和历史材料。

小小领航员是独立项目，与 iRacing 官方无关。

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
