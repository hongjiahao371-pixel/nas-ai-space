# 绿联应用中心候选包的隐私页面

[绿联应用程序审核规范](https://developer.ugnas.com/cn/doc/review/app-review/audit-key-points)第 3 部分要求公开政策与应用内内容一致，链接应为直接可读的 HTTPS 静态页面。大陆版还需要在应用内提供三份清单。第 4、5 部分分别涉及用户上传内容、投诉与未成年人保护。规范可能更新，提交前应再次核对拟上架地区的页面和实际处理流程。

## 核对与生成

- `copytext.py` 是中英内容来源。修订实质性处理规则时同步更新 `VERSION`、`DATE`、`../choice.js` 和 `../store_boot.py`，以便再次征求用户选择。清单在独立页面和隐私政策中共用同一份内容。
- `operator.json` 只存**允许公开**的运营者名称与专用投诉邮箱或 HTTPS 受理页面地址。核实有权公开且受理渠道实际可用后，将 `confirmed_for_publication` 设为 `true`。请勿在源码或静态网站中提交身份证件、证明原件、私人地址或非公开联系方式。公开署名与真实主体的对应关系需要运营者核实。
- 发布校验只检查字段和网页。它无法验证实名、投诉处理能力、分发权、法律适用性或平台审核结论。声明未核实的候选页可用于内部验收。

在仓库根目录使用以下命令。

```sh
python3 -B upk/store/legal/render.py
python3 -B upk/store/legal/render.py --check
python3 -B -m unittest upk.test_store_legal
python3 -B upk/store/legal/check_browser.py
```

浏览器测试使用 Playwright 配置的 Chromium，也可通过 `--chromium` 指定本机 Chrome。测试会离线访问 5 个页面，在 1440、390 和 320 像素宽度下检查英文与中文、目录、链接、溢出和意外网络请求。

## 配送同一份文件

只复制 `privacy.html`、`terms.html`、`collected.html`、`shared.html` 和 `sdks.html`。将这 5 个文件原样放入应用镜像的 `/opt/legal/` 和网站的同一目录。应用对 `/legal/privacy` 和 `/legal/privacy.html` 等两种路径均应返回同一份 HTML。禁用网站自动改写、插入统计脚本或模板的功能。以商店配置中隐私链接所在的 HTTPS 目录执行最终校验。

```sh
python3 -B upk/store/legal/render.py --release --verify-base https://hongjiahao371-pixel.github.io/nas-ai-space/
```

命令逐一匿名读取文件，要求直接返回 HTTP 200、HTML 类型及与本地一致的全部字节。如只核对候选网页部署，可去掉 `--release`。该模式不检查资料是否已获运营者确认。
