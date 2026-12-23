# 开发指南

只想驾驶时使用？下载[官方安装包](https://github.com/xxushengcchen/LittleNavigator/releases/latest)，按[完整使用指南](docs/guide/user-guide.md)操作即可。开发者可先浏览[客户端源码导航](voice-assistant/README.md)、[官网说明](website/README.md)和[贡献说明](CONTRIBUTING.md)。

以下命令使用 **Windows x64 的 PowerShell**。每段从包含 `scripts` 和 `voice-assistant` 的仓库根目录开始，使用项目虚拟环境，无需修改脚本执行策略。

## 1. 准备 Python 环境

使用 Windows 10 2004 及以上版本或 Windows 11、Git、64 位 Python 3.12 和 Microsoft Edge WebView2 Runtime。[验证过的直接依赖](voice-assistant/requirements-tested.txt)以 Python 3.12.14 为基准，含 pytest、PyInstaller 和 imageio-ffmpeg。只检查文档链接时可直接用 `py -3.12 scripts/check_readme_links.py`。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r voice-assistant/requirements-tested.txt
```

## 2. 导入语音模型

Git 仓库不含完整模型权重。先安装 [v2.0.2](https://github.com/xxushengcchen/LittleNavigator/releases/tag/v2.0.2)，退出程序，再从**包含 `models` 子目录的程序安装目录**导入。下例使用默认的“仅为我安装”路径。为所有用户安装时通常改为 `"$env:ProgramFiles\LittleNavigator"`，自选目录请填实际路径。

```powershell
.\.venv\Scripts\python.exe scripts/import_runtime_assets.py --from "$env:LOCALAPPDATA\Programs\LittleNavigator"
```

[导入脚本](scripts/import_runtime_assets.py)先检查关键模型文件，再复制模型和存在的旧版预录目录。同名文件会被覆盖，自定义模型请先备份。不会复制个人配置和日志。

| 仓库根目录下的路径 | 用途 |
| --- | --- |
| `models/sense-voice/` | SenseVoice 识别，至少先检查 `model.int8.onnx`、`tokens.txt` 是否存在 |
| `models/tts/` | Estara（`naidou`） 与两套音色共用的词典、声码器等文件 |
| `models/tts/naiwa/` | Vesperis（`naiwa`），仅试跑默认音色时可选，构建完整发行包时必需 |

逐个检查播报模型。`--check` 只检查本地文件，不会下载。

```powershell
Push-Location voice-assistant
..\.venv\Scripts\python.exe -m tools.download_tts_model --check
..\.venv\Scripts\python.exe -m tools.download_tts_model --voice naiwa --check
Pop-Location
```

如果从旧版导入后只缺 `naiwa`，优先从完整安装版重新导入。已有官方模型 ZIP 时，在 `voice-assistant/` 内运行 `..\.venv\Scripts\python.exe -m tools.download_tts_model --voice naiwa --from-zip "C:\Downloads\taoyuan_zipvoice_distill_onnx_v750.zip"`。省略 `--from-zip` 和文件名会尝试用 GitHub CLI 下载，需要已登录且有附件访问权限。脚本会在解压前核对 SHA-256。完成后再检查两种音色。

## 3. 用模拟数据启动

```powershell
Push-Location voice-assistant
..\.venv\Scripts\python.exe -m app.desktop --sim --no-listen
Pop-Location
```

看到主窗口和模拟遥测后，可在“语音播报”中用本地 ZipVoice 合成并试听。关窗选“直接退出”，确保程序退出后再重新启动。通过界面手动调用在线模型仍可能消耗额度。

| 目标 | 启动参数 |
| --- | --- |
| 模拟圈数随时间推进 | 保留 `--sim`，加 `--sim-advance` |
| 检查真实遥测 | 去掉 `--sim`，进入 iRacing 练习赛并坐进车内。模拟模式会阻止向游戏发送进站指令 |
| 测试说话键 | 保留 `--no-listen` 可跳过启动试录。需要时在“语音输入”点击“启动监听” |
| 只启动本地服务 | 加 `--no-window`，用 Ctrl+C 退出。默认 `127.0.0.1:8770`，端口占用时加 `--port 0` 自动选端口 |

### 设置与用户数据

默认值在 [config.yaml](voice-assistant/config.yaml)，个人设置由 `config.local.yaml` 覆盖。检查故障时先确认运行的是哪个副本。

| 运行方式 | 默认用户数据目录 |
| --- | --- |
| 源码 | `voice-assistant/` |
| 便携版 | 可执行文件所在目录 |
| 安装版，带 `installed-mode` 标记 | `%LOCALAPPDATA%\LittleNavigator`，可用绝对路径环境变量 `LITTLE_NAVIGATOR_DATA_DIR` 指定测试目录 |

不要提交 `config.local.yaml`、`logs/`、`ai_learn/`、模型或生成音频。Windows 下，程序用当前用户的 DPAPI 加密界面保存的问答密钥，云端语音密钥仅保留在内存中。自动化测试请隔离用户数据目录，使用虚构密钥。启动时，已保存的问答密钥优先于 `LITTLE_NAVIGATOR_AI_KEY`。云端语音可用 `LITTLE_NAVIGATOR_TTS_KEY`。详见[接口配置](docs/guide/api-setup.md)和[安全策略](SECURITY.md)。

## 4. 提交前检查

先核对 `git diff --cached`，确保暂存区就是本次要提交的改动。当前仓库未跟踪 GitHub Actions 工作流，在本地运行以下检查。

```powershell
.\.venv\Scripts\python.exe scripts/check_staged_paths.py
.\.venv\Scripts\python.exe scripts/check_project.py
```

[项目检查脚本](scripts/check_project.py)依次执行本地文档链接与锚点检查、密钥扫描、`build_dist.py --check-config-only` 和 `voice-assistant/tests` 全套 Python 回归。任一环节失败时返回非零退出码。`secret_scan.py --all` 只扫描本地引用可达的 Git 历史，浅克隆范围有限。`--staged` 检查暂存区变更，未暂存的内容需另行检查。

单独调试 Python 回归时可运行以下命令。

```powershell
Push-Location voice-assistant
..\.venv\Scripts\python.exe -m pytest tests -q
Pop-Location
```

可选装[提交钩子](.pre-commit-config.yaml)，提交时检查暂存区密钥，并阻止 `dev/`、`reference/`、`release-records/`、`AGENTS.md` 等本地专用路径进入仓库。

```powershell
.\.venv\Scripts\python.exe -m pip install pre-commit
.\.venv\Scripts\pre-commit.exe install
```

### 浏览器回归

涉及客户端界面或官网时，另装 Node.js 22，默认使用本机 Microsoft Edge。运行以下命令验证双主题、交互和可访问性。没有 Edge 时，在 `npm ci` 后运行 `npx playwright install chromium` 并设置 `$env:PLAYWRIGHT_BROWSER_CHANNEL = "chromium"`。

```powershell
npm ci
npm run docs:check
.\.venv\Scripts\python.exe scripts/run_browser_tests.py
```

虚拟环境已激活时也可用 `npm run test:browser` 一次运行指南同步检查和浏览器回归。脚本自动分配本地端口，用临时配置启动模拟服务和官网，关闭 AI、进站操作、监听与播放，结束时关闭服务。更新玩家指南时按[官网文档](website/README.md)重新生成静态页，可同时导出单文件离线版。

单独调试可用 `npm run test:states` 测试模拟 API。`npm run test:ui` 需要客户端测试服务，默认 `127.0.0.1:8791`。`npm run test:design` 还需要 `127.0.0.1:8792` 上的官网。只连接隔离的测试实例，可用 `LN_UI_URL`、`LN_SITE_URL` 覆盖地址，`LN_UI_OUT`、`LN_DESIGN_OUT` 指定截图和报告目录。

## 5. 构建 Windows 发行包

版本来自 [VERSION](voice-assistant/VERSION)。本地验证可沿用当前版本。准备新版本时一并核对 `package.json`、`package-lock.json`、下载链接、更新说明和[许可变更记录](LICENSE-CHANGE.md)。请先备份构建目录中的自定义文件，重新构建可能覆盖已有产物。

**便携目录**由 PyInstaller 生成，输出到 `build/dist/小小领航员/`。

```powershell
.\.venv\Scripts\python.exe voice-assistant/packaging/build_dist.py
```

**完整安装包**另需 Inno Setup 6 和微软官方 WebView2 安装组件。构建脚本会自行生成 `build/dist-v版本号/`，无需先构建便携目录。以下示例沿用 [v2.0.2 发布包](docs/releases/v2.0.2.md)使用的离线运行时。根据本机情况修改路径。

```powershell
.\.venv\Scripts\python.exe voice-assistant/packaging/build_installer.py --compiler "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" --webview-installer "C:\Downloads\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
```

当前源码默认读取 `build/tooling/inno/ISCC.exe` 和 `build/tooling/MicrosoftEdgeWebview2Setup.exe`。后者是在线引导器，目标机缺运行时才需联网补装。脚本会核对 WebView2 组件的微软签名。项目安装包需单独核对来源和校验值。`build/releases/v版本号/` 中应有 `LittleNavigator-版本号-Setup-x64.exe` 和 `SHA256SUMS.txt`。

### 验收实际程序

用独立测试环境执行以下检查。便携版的日志位于程序目录下的 `logs/`，安装版请查看对应用户数据目录。确认报告生成时间属于本次运行，逐项检查退出码和结果。

```powershell
$exe = Resolve-Path '.\build\dist\小小领航员\小小领航员.exe'
(Start-Process -FilePath $exe -ArgumentList '--tts-smoke-test' -Wait -PassThru).ExitCode
(Start-Process -FilePath $exe -ArgumentList '--window-smoke-test --sim --port 0' -Wait -PassThru).ExitCode
(Start-Process -FilePath $exe -ArgumentList '--overlay-smoke-test --sim --port 0' -Wait -PassThru).ExitCode
```

- 三次退出码都应为 `0`。`--tts-smoke-test` 须单独使用，检查提示音与两套本地音色。`app.log` 应分别出现 `TTS_SMOKE_OK voice=naidou` 和 `TTS_SMOKE_OK voice=naiwa`。
- 核对 `window-smoke.json` 中的 `loaded` 和 `overlay-smoke.json` 中的 `ok` 均为 `true`。这两项需要 Windows 桌面会话和实际 WebView2 窗口。
- 发布前另测全新安装、原目录升级、设置保留、托盘退出与卸载，确认包内没有个人配置、日志和凭据。麦克风、扬声器、方向盘和真实遥测需在设备与练习赛中另测，记录未覆盖的环境。

## 附录 · 旧版预录语音素材

当前安装包使用 ZipVoice 实时合成。旧版 `build/pack/Mandarin-CNTW-Xusheng_Chen`、`build/assistant-extra`、`build/assistant-telemetry` 仅在维护历史素材时使用。

- 旧版遥测文案在 [assistant-telemetry-v1.1.json](content/assistant-telemetry-v1.1.json)。[合成工具](scripts/synthesize_telemetry.py)从 `DOUBAO_API_KEY` 或不回显输入读取凭据，调用云服务可能收费。
- [旧版打包工具](scripts/build_pack.py)默认输出 24 kHz。请单独保留 24 kHz、16 位、单声道母带。要生成 16 kHz 副本，使用[重采样工具](scripts/resample_pack.py)，为源文件和输出指定不同目录。

```powershell
.\.venv\Scripts\python.exe scripts/resample_pack.py --src build/master-24k/assistant-telemetry --dst build/assistant-telemetry
```
