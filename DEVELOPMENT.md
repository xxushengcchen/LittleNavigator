# 开发指南

## 环境和资源

使用 Windows 和 Python 3.12。当前版本在 Python 3.12.14 上开发，直接依赖版本在 `voice-assistant/requirements-tested.txt`。

在仓库根目录创建环境：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r voice-assistant/requirements-tested.txt
```

模型权重随安装包发布。从已安装的 v1.9.0 导入时可取得 SenseVoice 和两套本地播报模型。下面以当前用户的默认安装路径为例，路径不同时替换 `--from` 后的参数。

```powershell
.\.venv\Scripts\python.exe scripts/import_runtime_assets.py --from "$env:LOCALAPPDATA\Programs\LittleNavigator"
```

当前版本使用仓库根目录 `models/sense-voice/` 和 `models/tts/`。从旧发行版导入时，在 `voice-assistant/` 运行 `python -m tools.download_tts_model --voice naiwa` 补齐 `models/tts/naiwa/`。下载私有附件需先登录 GitHub CLI，也可用 `--from-zip` 指定已下载的官方模型包。模型 ZIP 的指纹会在解压前检查。

## 运行

```powershell
Set-Location voice-assistant
..\.venv\Scripts\python.exe -m app.desktop --sim
```

`--sim` 使用明确标记的模拟数据，方便不开游戏测试。连接真实游戏时去掉该参数。源码模式下配置、日志和冷却状态位于 `voice-assistant/`；安装版则保存到用户 AppData 目录。

## 检查

在 `voice-assistant/` 中：

```powershell
..\.venv\Scripts\python.exe -m pytest tests -q
..\.venv\Scripts\python.exe -m tools.download_tts_model --check
..\.venv\Scripts\python.exe -m tools.download_tts_model --voice naiwa --check
```

涉及窗口依赖和打包的改动，还应对实际打包后的 exe 使用 `--window-smoke-test --sim` 检查页面加载。无窗口的服务测试不能代替 WebView2 窗口启动检查。麦克风、方向盘和真实比赛问题也需要实际设备验证。

## 浏览器界面回归

Node.js 22 用于开发测试，发行版不需要 Node。仓库根目录执行 `npm ci`。Windows 默认使用本机 Microsoft Edge；其他环境执行 `npx playwright install chromium`，并将 `PLAYWRIGHT_BROWSER_CHANNEL` 设置为 `chromium`。

先在 `voice-assistant/` 启动隔离服务，使用测试专用配置，禁用 AI、改车及播放：

```powershell
..\.venv\Scripts\python.exe -m app.server --config <测试配置.yaml> --sim --no-listen --port 8789
```

然后在仓库根目录执行 `npm run test:ui`。可通过 `LN_UI_URL` 指定地址，`LN_UI_OUT` 指定报告目录。测试模拟 API 写入，不会启动麦克风、调用收费 AI 或发送改车广播；预览请求使用 `play:false`。

浏览器回归覆盖八个页面、可访问标签和横向溢出，报告与截图默认保存在 `tmp/ui-qa-slim/`。完整双主题矩阵和操作验证见 `voice-assistant/tools/test_design.cjs`。

## 打包

回到仓库根目录，修改 `voice-assistant/VERSION` 后构建便携发行目录：

```powershell
.\.venv\Scripts\python.exe voice-assistant/packaging/build_dist.py
```

完整安装包还需要 Inno Setup，以及 WebView2 安装组件。默认用微软官方**引导器** `MicrosoftEdgeWebview2Setup.exe`（约 2 MB）：缺运行时的机器在安装时联网补装，从而把安装包缩小约 180 MB。要出**全离线版**，改用 Evergreen Standalone Installer `MicrosoftEdgeWebView2RuntimeInstallerX64.exe`（约 180 MB）。两者都从微软官方渠道取得，再显式指定路径：

```powershell
# 默认：引导器（推荐，安装包更小）
.\.venv\Scripts\python.exe voice-assistant/packaging/build_installer.py --compiler "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" --webview-installer "C:\Downloads\MicrosoftEdgeWebview2Setup.exe"

# 全离线版：离线运行时
.\.venv\Scripts\python.exe voice-assistant/packaging/build_installer.py --compiler "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" --webview-installer "C:\Downloads\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
```

安装构建脚本会验证 WebView2 安装文件的微软签名。成品及 SHA-256 校验文件输出到 `build/releases/v版本号/`。发布前检查安装、升级、实际窗口和卸载；不要把个人配置或日志带进安装包。

## 旧版预录语音素材

以下生成流程适用于历史预录资产。v1.9.0 安装包通过本地 ZipVoice 模型实时合成。

先改 `content/assistant-telemetry-v1.1.json`。音频生成工具在 `scripts/`，需要额外安装 `imageio-ffmpeg`，并自行准备可用的豆包语音凭据。`scripts/synthesize_telemetry.py` 从环境变量 `DOUBAO_API_KEY` 或不回显输入中读取密钥。

### 采样率：当前发行 24 kHz；16 kHz 是可选瘦身路径

随包语音实测为 **24 kHz / 16-bit / 单声道**（官方 1015 语音包源本身就是 24 kHz，
`scripts/build_pack.py` 默认也按 24 kHz 输出）。旧版录音校验工具已随预录播报移除。

约定：`build_dist.py` 读取素材的那三处就是**当前要发行的版本**——
`build/pack/Mandarin-CNTW-Xusheng_Chen`、`build/assistant-extra`、
`build/assistant-telemetry`。24 kHz 母带另存（如 `build/master-24k/…`），
不要在未重新派生的情况下把母带混进这三处。16 kHz 瘦身流程（源＝母带、目标＝上述位置）：

```powershell
.\.venv\Scripts\python.exe scripts/resample_pack.py --src build/master-24k/pack/Mandarin-CNTW-Xusheng_Chen --dst build/pack/Mandarin-CNTW-Xusheng_Chen
.\.venv\Scripts\python.exe scripts/resample_pack.py --src build/master-24k/assistant-extra --dst build/assistant-extra
.\.venv\Scripts\python.exe scripts/resample_pack.py --src build/master-24k/assistant-telemetry --dst build/assistant-telemetry
```


不要把密钥写进源码、命令行示例、Issue 或 PR。语音服务调用可能收费，普通玩家使用现成发行版不需要调用这些工具。

### 提交前的密钥扫描

仓库提供两层自动检查，防止把密钥带进公开历史：

- CI：`.github/workflows/secret-scan.yml` 在每次 push / PR 时用 gitleaks 扫全历史，并运行 `scripts/secret_scan.py --all` 补充 DeepSeek / 豆包这类非标准格式。
- 本地（可选）：`python -m pip install pre-commit` 后执行 `pre-commit install`；提交时自动扫描暂存区，并阻止 `dev/`、`reference/`、`release-records/`、`AGENTS.md` 等本地专用路径。

手动全量检查：

```powershell
.\.venv\Scripts\python.exe scripts\secret_scan.py --all
```
