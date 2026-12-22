# 小小领航员官方网站

`index.html` 是首页，`guide.html` 提供快速开始、功能边界和版本记录。页面使用相对路径，可部署到域名根目录或项目子路径。预览时从仓库根目录运行：

```powershell
python -m http.server 8792 --bind 127.0.0.1 --directory website
```

打开 [本地网站](http://127.0.0.1:8792/)。

## 静态部署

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
- 下载按钮指向官方最新 GitHub Release。版本记录可以覆盖源码基线，安装包和 `SHA256SUMS.txt` 以对应公开 Release 的附件为准。
