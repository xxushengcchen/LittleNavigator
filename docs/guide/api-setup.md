# AI 与语音 API 接入

面向 v1.7.0。通过页面底部的服务商入口申请 Key，再按需配置模型与云端语音。默认本地语音合成可离线运行。

## 三个环节分别做什么

| 环节 | 当前实现 | 是否需要外部 Key |
| --- | --- | --- |
| 听懂语音 | SenseVoice 本地识别 | 不需要 |
| 实时遥测问答 | 兼容 Chat Completions 的接口 | 模型服务商的 Key |
| 播报回答 | 默认本地 ZipVoice；可选云端语音 | 仅云端适配器需要语音 Key |

在「AI 工程师」保存模型设置，在「语音播报」保存语音设置并试听。主动赛事无线电只有启用 DeepSeek 时才为部分事件生成文案，其他服务商使用本地话术。

## 参数怎样对应代码

模型接口地址对应 `ai.base_url`，模型名对应 `ai.model`，模型 Key 可在界面输入，或由 LITTLE_NAVIGATOR_AI_KEY 环境变量提供。软件在基础地址后补 `/chat/completions`，发送 Bearer 鉴权的非流式请求。保存接口地址与 Key 后，可拉取服务商的模型列表，也可手动填写模型名。

豆包模式对应 `ai.tts.adapter: doubao`，音色 ID 对应 `ai.tts.speaker`，语音 Key 可在界面输入，或由 LITTLE_NAVIGATOR_TTS_KEY 环境变量提供。软件内置 HTTP 单向流式地址 `https://openspeech.bytedance.com/api/v3/tts/unidirectional`，使用 `X-Api-Key` 和 `X-Api-Resource-Id` 鉴权；默认资源 `seed-tts-2.0`。使用豆包时，请选择与当前资源匹配的音色。不要照抄旧版 AppID/Access Token 教程到此界面。

## 如何验证

1. 保存模型设置后点「测试连接」，检查返回结果。该检查只验证接口连通，不代表完整分析一定成功。
2. 保存语音合成后点「试听」，检查是否听到合成音、字节数与耗时。未听到声音时检查输出设备。
3. 在模拟模式或练习赛提出分析问题，检查实际 AI 答案与耳机声音。可在问答记录中确认普通遥测提问实际走过模型路径。
4. 使用文字试问时，先「预览解析」，再点「执行并播报」。仅预览不会调用外部服务。

本版本模型请求上限 3 秒、TTS 上限 2.5 秒，遥测回答首声前的新鲜度预算 6 秒；连续超时会影响 AI 可用状态。接口虽能连通，也可能因延迟或回答格式不符合要求而失败。模型接入区提供「关闭思考模式」：默认关闭；不关闭时 DeepSeek 使用 `thinking` 开启加 `reasoning_effort: low`，OpenAI 系列使用 `reasoning_effort: low`，其他兼容服务商是否支持由对方决定。

## 常见问题

| 现象 | 排查顺序 |
| --- | --- |
| 鉴权失败 | 核对服务商与 Key，去掉粘贴的首尾空格；豆包必须使用豆包语音新版控制台 Key |
| 模型不可用 | 核对当前模型名称和账号权限，重新保存；不要继续使用过期预设名 |
| 余额、额度或服务错误 | 在相应服务商控制台核对余额、试用额度、服务开通与限额；模型和语音分别计费 |
| 豆包音色或资源错误 | 同一项目开通语音合成 2.0，选择该模型支持的公版音色并复制 ID；不要填昵称或复刻 ID |
| AI 有文字没有声音 | 检查模型文件或云端语音配置，再到「语音播报」检查试听、音量与输出设备 |
| 连通但分析失败或偏慢 | 检查问答记录中的 AI 错误、延迟及连续超时状态；赛前完成实际问题验证 |

安装版设置保存在本机 `%LOCALAPPDATA%\LittleNavigator`。不要公开完整配置、真实密钥或私人日志。更换泄露的密钥应在服务商控制台撤销旧 Key 并重新保存。

## 官方入口

- [DeepSeek 开放平台](https://platform.deepseek.com/) · [首次调用 API](https://api-docs.deepseek.com/zh-cn/)
- [豆包语音新版控制台入门](https://docs.volcengine.com/docs/DoubaoVoice/QuickStartNewConsole?lang=zh) · [HTTP 单向流式接口](https://docs.volcengine.com/docs/DoubaoVoice/unidirectional-streaming-text-to-speech-http?lang=zh)

软件侧依据：`voice-assistant/app/static/app.js` 的 AI/TTS 表单与保存处理、`voice-assistant/src/config.py` 的默认参数、`voice-assistant/src/llm_engine.py` 与 `voice-assistant/src/tts_engine.py` 的请求实现。

界面输入的凭据仅在当前进程中生效。切换接口地址或服务商后请重新输入对应的密钥。
