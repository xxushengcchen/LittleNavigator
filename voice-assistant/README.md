# 小小领航员桌面客户端

**想直接上车？** 从 [GitHub Releases](https://github.com/xxushengcchen/LittleNavigator/releases/latest) 下载安装程序，按[完整使用指南](../docs/guide/user-guide.md)设置麦克风、播报和可选的 AI 工程师。安装版自带语音模型，无需安装 Python。更多入口见[仓库首页](../README.md)。

## 从源码试跑

当前版本号见 [VERSION](VERSION)。先按[开发指南](../DEVELOPMENT.md)在仓库根目录配置 Python 3.12 和模型，再从根目录打开 PowerShell 执行以下命令。

```powershell
Push-Location voice-assistant
..\.venv\Scripts\python.exe -m app.desktop --sim --no-listen
Pop-Location
```

应出现桌面窗口和模拟遥测数据。`--sim` 阻止向游戏发送进站指令，`--no-listen` 跳过启动监听。手动测试在线模型仍可能产生费用。需要连接真实游戏时去掉 `--sim`。关闭窗口时选“直接退出”结束进程。

v2.1.1 的[本地问答目录](OFFLINE_CATALOG.md)支持查询赛况、车况、维修、天气、[燃油](FUEL_QA.md)、[圈速与前后车](RACE_QA.md)。关闭 AI 工程师后，双击[试用离线比赛问答](试用离线比赛问答.bat)使用模拟数据。目前支持 167 个单项入口及 8 种双项查询。在「文字试问」试试“最近三圈哪一圈最快”“前后车谁离我近”或“上次进站左前胎温多少”。使用安装包可直接参考[离线问答练习](../docs/guide/v2.0.0-offline-qa.md)。

可在「AI 工程师」改为「全部问答优先走 LLM」，遇到服务故障时可用的读数会回退本地。预检和进站操作仍在本机。

「文字试问」会显示本地匹配分。默认情况下，普通比赛问答达到 [55 分门槛](OFFLINE_CATALOG.md)且有明确候选时由本地处理，低于门槛时转交大模型。此时若大模型未配置或已停用，就用本地音色提示换个说法。关闭播报或本地语音不可用时只显示文字。

本地识别使用仓库根目录下的 `models/sense-voice/`。两套音色都随安装包交付。从 v2.0.1 起，安装版的[音色选择框](../website/assets/guide/voices.png)仅显示英文音色名，配置项 `ai.tts.local_voice` 和试听接口继续使用原有标识，升级无需修改配置。

| 显示名 | 配置值与 v2.0.0 安装版名称 | 模型目录 |
| --- | --- | --- |
| Estara | `naidou` | `models/tts/` |
| Vesperis | `naiwa` | `models/tts/naiwa/` |

## 按问题找代码

| 从这里开始 | 负责的行为 |
| --- | --- |
| [桌面入口](app/desktop.py) · [本地服务](app/server.py) · [页面](app/static/) | 启动参数、窗口、浏览器界面和前后端交互 |
| [监听](src/listener.py) · [方向盘](src/wheel.py) · [语音入口](src/voice_app.py) | 按住说话、设备输入、录音与识别 |
| [遥测](src/telemetry.py) · [比赛上下文](src/race_context.py) | 读取、整理比赛数据 |
| [燃油问答](src/fuel_qa.py) · [意图对比](tools/fuel_bench.py) | 本地燃油意图、有效性检查、回答与开发期评测 |
| [圈速与邻车意图](src/race_intent.py) · [计时比较](src/race_qa.py) · [意图对比](tools/race_bench.py) | 本车圈史、邻车估计秒差、最近趋势与圈速比较 |
| [问答流程](src/ai_pipeline.py) · [模型调用](src/llm_engine.py) · [回答校验](src/answer_checks.py) | 从提问到回复，检查回答与遥测是否一致 |
| [进站指令](src/command_match.py) · [车辆操作](src/car_control.py) | 区分询问与操作，处理进站请求 |
| [主动播报](src/proactive_radio.py) · [语音合成](src/tts_engine.py) · [播放](src/player.py) | 触发播报、选择音色和输出声音 |
| [配置](src/config.py) · [学习库](src/ai_learn.py) · [检查更新](src/updates.py) | 用户数据、赛后记录和新版查询 |
| [测试](tests/) · [工具](tools/) · [打包](packaging/) | 回归测试、模型检查、Windows 发行构建 |

源码运行会在本目录生成 `config.local.yaml`、`logs/` 等个人数据。在 Windows 上，程序用当前用户的 DPAPI 加密问答密钥，将密文写入 `config.local.yaml`。界面填写的云端语音密钥仅在本次运行中生效。请勿将这些文件、`ai_learn/` 或密钥放进提交。提交前阅读[贡献说明](../CONTRIBUTING.md)和[安全策略](../SECURITY.md)。

当前仓库自有源码适用 [MITNC-1.0](../LICENSE)。已发布 v1.9.5 的源码许可见[变更说明](../LICENSE-CHANGE.md)。另请查看[安装包最终用户许可](../INSTALLER-EULA.md)、[素材许可](../ASSETS-LICENSE.md)和[第三方声明](../THIRD_PARTY_NOTICES.md)。
