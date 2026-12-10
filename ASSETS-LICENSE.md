# 素材、语音与品牌许可

[LICENSE](LICENSE) 覆盖**项目自己的程序源代码**（MIT License）。它**不自动覆盖**以下第三方内容或品牌权利：

## 项目自制素材

界面文案、图标、排版、文档、项目自制的音频/语音拼接素材等，除另有说明外，版权归项目维护者 xushengchen 所有，保留所有权利。

- 官方安装包中的项目自制素材遵循项目说明，第三方音频/品牌素材保留各自原始许可；
- 源代码中的素材若标注了其他许可证，以该标注为准；说明见 [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)。

## 语音与音频

- 现行助手默认使用本地 ZipVoice-Distill 即时合成。历史发行包曾包含由豆包小何 2.0 音色预生成的音频，对应素材仍受语音服务条款及原始权利约束。
- [等待提示音](voice-assistant/assets/audio/radio_cue.wav) 由维护者提供，从本机的 `f1radio.mp3` 剪辑并转码。维护者确认该剪辑可随项目源码和安装包分发。上游录音的独立开放许可证及权利链尚未登记。见[提示音溯源](docs/assets-provenance.md#问答等待提示音)。
- Spotter 语音包、等待语音、助手补充素材可能来自不同来源；使用、剪辑、再分发前应确认对应权利。
- **不要**把“代码许可证”理解为“语音可以随便商用/再分发”。商业授权也不自动包含语音权利，需逐项确认。

## 模型与第三方依赖

- ZipVoice-Distill 模型及参考音频来源见 [本地 TTS 资产清单](docs/assets-provenance.md)。模型权重受上游 CC BY-NC 许可约束。
- 本地识别使用 SenseVoice 模型，由 sherpa-onnx 运行；模型分发、训练和商业使用须遵循模型提供方许可。
- pywebview、pythonnet、Microsoft WebView2、PySDL2/SDL2、拼音/繁简转换等依赖保留各自许可证。
- 界面字体 Space Grotesk、Inter、JetBrains Mono 与兼容资源 Public Sans 以 SIL Open Font License 1.1 分发。安装包和静态官网各自保留所用字体对应的许可文件。

完整清单与来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；随包模型与音频的版本指纹、来源声明以及仍待补的授权凭据，见 [docs/assets-provenance.md](docs/assets-provenance.md)。

## 品牌与赞助商标识

IFP Wargame、MoonDrop、Drag-On XTT 等名称、Logo、车队标识归各自权利人所有；本项目仅用于展示项目相关信息，**不随代码许可证或商业授权转授权**。使用前需取得权利人许可。

“小小领航员 / LittleNavigator”名称与 Logo 的使用规则见 [TRADEMARK.md](TRADEMARK.md)。

## 安装包

官方安装包及其中随附的官方素材受 [安装包最终用户许可](INSTALLER-EULA.md) 约束；源代码本身仍按 [LICENSE](LICENSE) 授权。两者冲突时，源代码部分以代码许可证为准，第三方素材以其自身许可证为准。
