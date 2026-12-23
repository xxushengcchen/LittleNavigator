# 小小领航员官方网站

[首页](index.html) 提供功能演示和官方下载入口，[完整指南](guide.html) 包含分步设置、赛前核对单、故障排查与版本记录。两页共用主题和本地字体。静态文件使用相对路径，能放在域名根目录或项目子路径。阅读指南可以直接打开 [Markdown 原文](../docs/guide/user-guide.md)。

## 本地预览

在仓库根目录运行下面的命令，打开 [首页](http://127.0.0.1:8792/) 与 [使用指南](http://127.0.0.1:8792/guide.html)。预览已提交的网页无需安装 Node.js。

```powershell
python -m http.server 8792 --bind 127.0.0.1 --directory website
```

## 更新使用指南

1. 编辑 [docs/guide/user-guide.md](../docs/guide/user-guide.md)。正文、图片说明、步骤和排错信息统一从这里维护。一级标题用作页面标题，二级标题按「01 下载和校验」的格式进入目录。章节标题应当唯一，修改标题时同步检查其他文档中的锚点。
2. 插图使用客户端原始 PNG，放到 [assets/guide](assets/guide)，正文使用相对路径。控制台、离线问答等截图使用 v2.0.0 安装包内的界面和模拟数据。v2.0.2 指南沿用这些截图，并说明图中版本号。首页和第 07 节的双项预检示例来自 v2.0.1 模拟模式，模型路径已脱敏为 `models/tts`。语音播报页的截图已显示 Estara 和 Vesperis，与 v2.0.1 安装版一致。截图不得含密钥、真实日志或个人信息。
3. 页头、版本记录和页脚在 [guide-template.html](../scripts/guide-template.html)。[生成脚本](../scripts/build_guide.mjs) 使用开发依赖 Marked 转换仓库内的 Markdown。只构建已审阅的内容。保留 `#start`、`#on-track`、`#overlay`、`#versions` 与各版历史链接。
4. 安装 Node.js 22 或更新版本，在仓库根目录运行下列命令。将修改后的原文、图片与生成的 `website/guide.html` 一起提交。直接修改生成页会在下次构建时丢失。

```powershell
npm ci
npm run docs:build
npm run docs:check
python scripts/check_readme_links.py
```

用 `npm run docs:offline` 在 `tmp/manual/` 生成可单独传阅的 HTML。图片、样式和脚本随文件保存，离线使用系统字体。打开即可查目录、点击图片放大、勾选赛前项目和打印。安装包、其他文档和外部服务链接需要联网。核对单供本次检查使用，不写入软件设置。

网页修改后按[开发指南](../DEVELOPMENT.md)运行 `npm run test:browser`。检查日间和夜间主题、窄屏目录、表格与复制按钮。发布新版时还要更新首页和指南中的文件名、版本号、下载地址、校验清单链接和版本记录。

## 静态部署

**自有域名和 VPS** 只需将 `website/` 内的文件按原目录结构放入 Web 服务器的静态站点目录。保留 `LICENSE.txt`、`assets/`、`fonts/`、`styles/`、`scripts/` 和根目录的 CSS 文件。启用 HTTPS 后，分别访问首页、`guide.html` 和 `guide.html#versions`，确认主题、图片、章节跳转与校验命令复制。无需在服务器上运行桌面助手，也不要把本机遥测服务转发到公网。

| 平台 | 配置 |
| --- | --- |
| GitHub Pages | 在 Pages 设置中选择 **GitHub Actions**，将 `website` 作为 `actions/upload-pages-artifact` 的 `path`，用 `actions/deploy-pages` 发布该产物。目录已含 `.nojekyll`。 |
| Cloudflare Pages | 选择静态站点或无框架预设。从仓库根目录部署时将输出目录设为 `website`。如表单要求构建指令，填 `exit 0`。也可直接上传 `website` 的内容。 |
| Vercel | Root Directory 选 `website`，Framework Preset 选 **Other**，留空构建指令，Output Directory 设为 `.`。 |

[GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) · [Cloudflare Pages](https://developers.cloudflare.com/pages/framework-guides/deploy-anything/) · [Vercel](https://vercel.com/docs/builds/configure-a-build)

## 与桌面软件同步

- 独立部署时请保留 `website/LICENSE.txt`。它随官网提供自有源码的 MITNC-1.0 许可全文，内容与[仓库根目录的 LICENSE](../LICENSE) 一致。字体、品牌与其他素材沿用各自的许可。

- `styles/tokens.css`、`scripts/theme.js`、`fonts.css` 与 `voice-assistant/app/static/` 同名文件保持字节一致。修改后同步两处，便于独立部署与离线打包。
- `fonts/` 与软件共用三套本地 WOFF2 字体和 OFL 许可。角色图标和赞助商 PNG 保留原始像素与比例，赞助商源文件来自仓库 `assets/readme/`。资源来源与许可见仓库 `ASSETS-LICENSE.md` 和 `THIRD_PARTY_NOTICES.md`。
- `voice-assistant/tools/test_design.cjs` 会校验共用文件的字节一致性，并运行双主题浏览器检查。
- 首页的 `assets/gt3-outline.png` 与客户端同名文件一致。首页问答使用预设的示例和模拟读数，不连接游戏，也不采集麦克风。
- `assets/voices/` 提供 Estara 和 Vesperis 的 24 kHz 单声道 WAV 试听。原声由 v2.0.1 客户端本地 ZipVoice 按默认参数合成，使用「油量汇报」预设文本。无线电版由同一原声经 `apply_team_radio_wav` 处理。网页在点击试听后才加载音频。替换音频时同步更新播放器中的时长和波形数据（将每段录音均分为 48 段，按均方根振幅绘制）。
- 首页和指南都链接到同一正式版的安装包与 `SHA256SUMS.txt`。更新时同步替换版本号、链接和 PowerShell 命令里的文件名。
