# 单独安装中文 Spotter 语音包

想让 iRacing 自带的比赛事件用中文播报，只需安装这个语音包。游戏负责触发播报，无需启动小小领航员，也无需 API Key。需要按住说话键提问时，请另看[助手使用指南](user-guide.md)。

## 取得语音包

1. 打开 [v1.4.1 发布附件](https://github.com/xxushengcchen/LittleNavigator/releases/tag/v1.4.1)，下载 [LittleNavigator-iRacing-VoicePack-v1.4.1.zip](https://github.com/xxushengcchen/LittleNavigator/releases/download/v1.4.1/LittleNavigator-iRacing-VoicePack-v1.4.1.zip) 和同页的 `SHA256SUMS.txt`。只需这个独立的 24 kHz ZIP，跳过旧版助手安装程序和源码压缩包。v1.9.5 助手使用本地语音模型，安装目录中没有这套预录包。
2. 在下载目录打开 PowerShell，运行以下命令。对照清单里 **ZIP 文件名** 所在行的完整摘要，大小写可忽略。不一致请停止并重新下载。

```powershell
(Get-FileHash .\LittleNavigator-iRacing-VoicePack-v1.4.1.zip -Algorithm SHA256).Hash
Get-Content .\SHA256SUMS.txt
```

## 安装

1. 退出 iRacing 模拟器。右键下载的 ZIP，选择“全部解压”，找到 `Mandarin-CNTW-Xusheng_Chen` 文件夹。打开后应直接看到 `spmsg.txt` 和大量 `.WAV` 文件。
2. 找到 **iRacing 游戏安装目录**中的 `sound\spcc`，默认通常为 `C:\Program Files (x86)\iRacing\sound\spcc`。Steam 或自选安装位置以实际游戏目录为准。请勿放到“文档”下的 `iRacing` 配置目录。
3. 复制整个 `Mandarin-CNTW-Xusheng_Chen` 文件夹到 `spcc`。如果已有同名文件夹，先将旧副本备份到游戏目录外。最终目录应如下所示。

```text
iRacing/
└─ sound/
   └─ spcc/
      └─ Mandarin-CNTW-Xusheng_Chen/
         ├─ spmsg.txt
         ├─ SPCC_10MINTOGO_01.WAV
         └─ ...
```

4. 启动模拟器，在 **Options → Sound → Voice Pack** 选择 `Mandarin-CNTW-Xusheng_Chen`，确认 Spotter 已开启。
5. **退出并重新启动模拟器**，再进入练习赛。等游戏触发 Spotter 事件后确认能听到中文。一次只能启用一个语音包。

## 没听到中文时

- **列表里没有语音包**，检查 `spmsg.txt` 是否直接位于语音包文件夹内。多套一层解压目录时，移到上图所示位置。
- **列表里有，仍听到原声**，检查选中的语音包，退出模拟器后重新进入。想恢复原声时同样选回原来的语音包并重启。
- **完全没有 Spotter 声音**，先检查游戏内 Spotter 开关、输出设备和音量。旧版助手的 `assistant-extra`、`assistant-telemetry` 目录无需复制。

安装位置、语音包选择和重启要求见 iRacing 官方的[第三方语音包安装说明](https://support.iracing.com/support/solutions/articles/31000133521-using-third-party-spotter-packs)和[自定义语音包说明](https://support.iracing.com/support/solutions/articles/31000157884-creating-custom-spotter-packs)。

[返回文档目录](../README.md) · [返回项目首页](../../README.md) · [助手使用指南](user-guide.md)
