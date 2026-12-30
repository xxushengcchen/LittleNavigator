# 安全策略

## 私下报告漏洞

打开仓库的 [Security → Advisories](https://github.com/xxushengcchen/LittleNavigator/security/advisories)。如果有 **Report a vulnerability** 按钮，请通过该入口私下报告。若看不到按钮且没有其他私密渠道，可在公开 Issue 中只询问维护者的私下联系方式，参见 [GitHub 私密报告指南](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately)。

私下报告请写明软件版本或提交号、Windows 版本、安装方式、影响、触发条件和最小复现步骤。请用虚构数据替换真实凭据。不要在公开 Issue、PR 或讨论中披露漏洞细节。普通使用问题可按[反馈模板](CONTRIBUTING.md)提交。

## 密钥泄露时先止损

1. 立即在相应服务商控制台撤销旧密钥，检查近期调用、账单和额度。发现异常请联系服务商。删除聊天消息或 Git 文件无法让已泄露的密钥失效。
2. 清理本地配置、环境变量、截图和共享附件中的旧密钥。若误提交到仓库，请私下告知维护者受影响的文件与提交号，切勿再次发送密钥本身。
3. 创建新密钥，确认服务商、接口地址和用途后再配置。更新环境变量后重启应用，并检查新密钥能否使用。参见 [GitHub 泄露密钥处理建议](https://docs.github.com/en/code-security/secret-scanning/working-with-secret-scanning-and-push-protection/remediating-a-leaked-secret)。

## 哪些数据需要保护

- **问答密钥**。点击「保存模型设置」后，程序使用当前 Windows 用户的 DPAPI 加密密钥，将密文写入 `config.local.yaml`。仅当服务商和接口地址都匹配时才会恢复。不要分享该文件，也不要在共用的 Windows 账户中保存个人密钥。
- **语音密钥和环境变量**。界面填写的云端语音密钥仅在本次运行中生效。启动时，若未保存问答密钥，可从 `LITTLE_NAVIGATOR_AI_KEY` 读取。云端语音可用 `LITTLE_NAVIGATOR_TTS_KEY`。继承环境变量的其他进程也能读取这些值。请勿把明文密钥写进配置文件、命令行示例或截图。详见[接口配置](docs/guide/api-setup.md#5-重启后自动读取密钥)。
- **语音和比赛信息**。本地 SenseVoice 识别和 ZipVoice 合成在电脑上运行。“试录转写 2 秒”只做本地测试。默认本地命中的常用问答不调用大模型。选择「全部问答优先走 LLM」后，普通语音和文字问答会优先向已配置的模型发送文本和相关比赛数据。低分问题转交在线模型时，服务端会收到提问文字和相关比赛上下文。使用云端语音时，待播报文字也会发给对应服务。
- **问题反馈**。v2.1.1 在本机检查描述并生成日志摘要，发送开关默认关闭。核对描述、软件版本、事件类别、次数档位和可用的近期事件顺序后，勾选本次发送开关并点「发送反馈」，才会通过 Google 转交给开发者。网络服务可见请求 IP。不附带日志原文、问答内容、配置、路径、设备信息、音频、截图或游戏数据。没有后台自动上传、附件或失败自动重试。自动检查可能漏检，请自行移除描述中的个人信息和密钥。手动复制的内容仍可能留在系统剪贴板中。详见[反馈操作与隐私说明](docs/guide/v2.1.1-feedback.md)。
- **诊断资料**。安装版用户数据默认在 `%LOCALAPPDATA%\LittleNavigator`。日志、学习库、诊断导出和截图可能包含提问、回复、用户路径或设备信息。分享前逐项检查，只截取必要的脱敏片段。
- **桌面服务**。桌面程序在本机回环地址提供界面。请勿将它通过反向代理或端口映射暴露到公网。部署官网请使用[静态网站目录](website/README.md)。

## 安装前核对文件

v2.1.1 的安装程序未做代码签名，Windows 可能显示“未知发布者”。从[官方发布页](https://github.com/xxushengcchen/LittleNavigator/releases/latest)下载同一版本的安装文件与 `SHA256SUMS.txt`。在下载目录打开 PowerShell，以 v2.1.1 为例运行以下命令。其他版本请替换文件名。

```powershell
(Get-FileHash -LiteralPath .\LittleNavigator-2.1.1-Setup-x64.exe -Algorithm SHA256).Hash
Get-Content -LiteralPath .\SHA256SUMS.txt
```

对照**同文件名**一行的全部 64 个十六进制字符，大小写可忽略。若不一致，请停止安装并从官方发布页重新下载。校验值只能确认文件与清单一致，仍需核对下载来源。详见[安装与使用指南](docs/guide/user-guide.md)。

## 提交前检查

仓库当前没有随代码提交的 GitHub Actions 工作流。先检查并暂存本次改动，再按[开发指南](DEVELOPMENT.md)运行 `python scripts/check_staged_paths.py` 和 `python scripts/check_project.py`。后者包含 `scripts/secret_scan.py --all` 和 `--staged`，分别扫描本地 Git 引用可达的历史与暂存区变更。浅克隆只能检查已取得的历史，这两步也不会覆盖未暂存的修改。可选装[本地提交钩子](.pre-commit-config.yaml)。
