# 小小领航员文档

第一次使用，请打开 **[从下载安装到第一次上赛道](guide/user-guide.md)**。按顺序跟着做，先确认麦克风能识别、耳机能播放，再在练习赛中完成第一次本地问答。

[仓库首页](../README.md) · [下载 Windows 安装版 v2.1.1](https://github.com/xxushengcchen/LittleNavigator/releases/latest) · [版本更新记录](../RELEASE_NOTES.md)

## 玩家指南

| 我现在想做什么 | 打开哪一篇 |
| --- | --- |
| 选安装包、设说话键、开始问答、排查没声音或听不懂 | [完整使用指南](guide/user-guide.md) |
| 移动主窗口，了解标题栏上的可拖动区域 | [v2.0.1 窗口拖动指南](guide/v2.0.1-window.md) |
| 不接模型，练习查油量、圈速和邻车 | [离线问答练习（适用于 v2.0 系列）](guide/v2.0.0-offline-qa.md) |
| 调整问答方式、检查语音和定位白屏 | [v2.1.0 设置说明](guide/v2.1.0-settings.md) |
| 提交故障描述，查看日志摘要与发送范围 | [v2.1.1 反馈与隐私说明](guide/v2.1.1-feedback.md) |
| 重启后继续使用已保存的问答密钥 | [保存和清除问答密钥](guide/v2.0.2-ai-key.md) |
| 从旧版升级，确认设置和进站读数 | [升级与备份](guide/user-guide.md#13-退出更新和卸载) · [赛前核对单](guide/user-guide.md#赛前核对单) |
| 试听并切换两款本地中文播报音色 | [Estara 与 Vesperis 对比试听](guide/user-guide.md#03-先让耳机出声) |
| 配置问答模型或云端语音，处理连接失败 | [API 接入与排错](guide/api-setup.md) |
| 找能直接照着问的例句，了解遥测缺失和进站操作限制 | [能问什么、能做什么](guide/capabilities-and-limits.md) |
| 只让 iRacing 的内置 Spotter 说中文 | [单独安装中文 Spotter 语音包](guide/spotter-install.md) |

本地试录、离线试听和常用赛场问答无需密钥。需要模型补充分析时再接入 AI 工程师。只装 Spotter 语音包时，播报由游戏事件触发。

## 开发与维护

| 任务 | 资料 |
| --- | --- |
| 反馈错误、提供问法、提交代码 | [贡献指南与反馈模板](../CONTRIBUTING.md) · [安全漏洞与密钥泄露](../SECURITY.md) |
| 运行源码、导入语音模型、测试、构建安装包 | [开发指南](../DEVELOPMENT.md) · [客户端源码导航](../voice-assistant/README.md) |
| 维护静态官网和仓库图片 | [官网说明](../website/README.md) · [首页素材说明](../assets/readme/README.md) |
| 追溯模型、素材和许可 | [素材来源](assets-provenance.md) · [素材许可](../ASSETS-LICENSE.md) · [第三方声明](../THIRD_PARTY_NOTICES.md) · [商标政策](../TRADEMARK.md) |
| 查不同版本的授权范围 | [当前源码许可](../LICENSE) · [换证记录](../LICENSE-CHANGE.md) · [安装包许可](../INSTALLER-EULA.md) · [商业使用说明](../COMMERCIAL-LICENSE.md) |

## 版本归档

各篇记录的是对应版本发布时的功能、限制和验证结果。旧文中的界面、下载文件名和授权说明可能与当前版本不同。

| 版本系列 | 逐版发布说明，按新到旧排列 |
| --- | --- |
| v2.1 | [v2.1.1](releases/v2.1.1.md) · [v2.1.0](releases/v2.1.0.md) |
| v2.0 | [v2.0.2](releases/v2.0.2.md) · [v2.0.1](releases/v2.0.1.md) · [v2.0.0](releases/v2.0.0.md) |
| v1.9 | [v1.9.5](releases/v1.9.5.md) · [v1.9.0](releases/v1.9.0.md) |
| v1.7 | [v1.7.0](releases/v1.7.0.md) |
| v1.6 | [v1.6.7](releases/v1.6.7.md) · [v1.6.6](releases/v1.6.6.md) · [v1.6.5](releases/v1.6.5.md) · [v1.6.4](releases/v1.6.4.md) · [v1.6.3](releases/v1.6.3.md) · [v1.6.2](releases/v1.6.2.md) · [v1.6.1](releases/v1.6.1.md) · [v1.6.0](releases/v1.6.0.md) |
| v1.5 | [v1.5.5](releases/v1.5.5.md) · [v1.5.4](releases/v1.5.4.md) · [v1.5.3](releases/v1.5.3.md) · [v1.5.2](releases/v1.5.2.md) · [v1.5.1](releases/v1.5.1.md) · [v1.5.0](releases/v1.5.0.md) |
| v1.4 及更早 | [v1.4.5](releases/v1.4.5.md) · [早期更新记录](../RELEASE_NOTES.md) |

还可查看[客户端变更日志](../voice-assistant/CHANGELOG.md)和 [GitHub 历史发布附件](https://github.com/xxushengcchen/LittleNavigator/releases)。

## 历史设计与问题记录

回查旧版本时可参考[早期界面设计记录](design/DESIGN.md)、[v1.4.5 设计说明](design/v1.4.5-ui.md)、[旧版工程台操作](guide/v1.4.5-interface.md)、[v1.5.0 知识库页面](knowledge-base.md)和[实赛问题修复记录](live-race-fixes.md)。当前界面和操作以[完整使用指南](guide/user-guide.md)为准。
