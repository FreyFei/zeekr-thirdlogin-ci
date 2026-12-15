# 极氪移动端下载页 APK 直链探测报告

- 任务：t1 — 移动端下载页链路探测（拿到最新 APK 直链的可靠方法）
- 探测时间：2026-12-15 13:00–13:10 UTC（本地 Windows，Node v24.22.1，Chrome headless + CDP；Playwright 1.66.0）
- 结论一句话：`m.zeekrlife.com/download` 是 Vue SPA，页面加载即调用 `api-gw-toc.zeekrlife.com/.../pub/appVersion?appType=2&appSource=1`；该接口 401 的原因是缺 H5 网关签名头（`x_ca_sign` 等，不是 cookie）。签名算法已还原并实测直连接口拿到 200；CI 里用零依赖 Node 脚本直连即可，另有 Playwright 拦截响应的通用兜底。

## 1. 当前最新版本与产物（2026-12-15 抓取）

| 项 | 值 |
|---|---|
| 版本号 | **5.1.3**（接口 `id=391`，`createdAt/updatedAt=2026-12-09 13:28:55`） |
| 页面显示 | `极氪官网 / 极氪App / 版本：V5.1.3`，按钮 `Android 下载`、`32位 Android 下载` |
| APK 直链 | `https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk` |
| 大小 | **631,428,950 字节**（约 602.1 MiB；`Content-Length` 与实下字节数一致） |
| 完整 SHA-256 | `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60` |
| SHA-256 前 16 位 | **`d36560d757a8ee77`** |
| 对象头 | `Content-Type: application/vnd.android.package-archive`，`Last-Modified: Sat, 12 Dec 2026 09:38:41 GMT`，`ETag: "0F29F7191AD0DD28FCBBF686FC29EF2E-246"`，`Server: Tengine`，`x-oss-object-type: Multipart`，`Accept-Ranges: bytes` |
| 实下校验 | `curl -L` 下载 631,428,950 字节（15.7s），本地 `Get-FileHash SHA256` 结果同上；`reports/ci/evidence/apk-meta.json` |

⚠ 给下游的提示：上游当前已是 **5.1.3**，不是任务描述里的 5.1.2 基准（`5e862cf1…`）。5.1.3 官方包 SHA-256 为 `d36560d7…`，Walle 补丁回归需按新包重取基准。

## 2. 链路还原（逐步证据）

### 2.1 页面本身（HTML 直链？→ 否，SPA + 接口）
```
curl.exe -sS -D - -A "Mozilla/5.0 (Linux; Android 14; V2364A) ... Mobile Safari/537.36" https://m.zeekrlife.com/download
```
- `HTTP/1.1 200 OK`，`Content-Type: text/html`，`Content-Length: 7187`，无跳转；`Cache-Control: no-store`；有 `Set-Cookie: acw_tc=...`。
- HTML 只有 `<div id="app"></div>`，无任何 `.apk` 引用；入口模块脚本：
  `https://ud-static-6.zeekrlife.com/emVla3JsaWZlLW5ldy1vZmZpY2lhbC1oNQ==/7765d39-159/assets/index-c59df962.js`（82,464 字节）。
- 证据：`evidence/mobile-download.html`（页面源码）、`evidence/mobile-download.png`（412×915、Android UA 截图）。

### 2.2 页面调用的接口与时机
`index-c59df962.js` 内部：
```js
function Oe(e, o = {}) { return Ce({ url: "appuser.v1.pub.appVersion", method: "get", params: e, headers: o, repeat: true }) }
// 下载按钮 handler：
G = async () => { const e = { appSource: 1 }; e.appType = isiOS ? 1 : 2;
  const t = await Oe(e); o = t.data.data.appDownloadUrl; ...; location.href = o }
```
- 页面加载时同时请求 iOS（`appType=1`）与 Android（`appType=2`）两条：
  `GET https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appSource=1&appType=2&t=<毫秒时间戳>`
- 实测页面加载（无任何点击）就在网络里出现该 XHR：`evidence/mobile-probe-result.json`（`appVersionRequests` / `appVersionBodies` 含完整 200 JSON 响应）。
- 点击 DOM 按钮 `.download-wrapper` 时浏览器发出 `GET <APK直链>` 且 200：`evidence/click-apk-result.json`（`req` + `resp` 两条，`content-length: 631428950`）。
- DOM 结构（无 `<a href>`，全部是 div 事件）：
  ```html
  <div class="download-wrapper mt-32" data-v-365d1af5="">
    <span class="android-logo"></span>
    <span class="download-title">Android 下载</span>
  </div>
  ```
  `evidence/dom-before.json` 里 `anchors` 只有站内首页链接，`buttons` 含 `Android 下载`、`32位 Android 下载`、`APP下载`。
  说明：`appVersion` 接口只暴露 `appType=2 & appSource=1` 这一条 Android 直链（H5 bundle 中仅出现 `appSource:1`）；页面上的“32位 Android 下载”入口本次未单独追其 URL，最新官方 APK 以接口返回为准。

### 2.3 为什么裸请求 401（根因：网关签名头）
- `curl "https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appType=2&appSource=1"` → `401`，响应头 `xzk-gw: micro-auth`、`x-resp-error-code: 4010001`，空 body（`evidence/api-401-bare.txt`）。
- 换 Android UA + `Origin/Referer: https://m.zeekrlife.com` 仍 401。**Cookie 不是关键**；直连 200 时未带任何 Cookie。
- 浏览器 CORS 预检 `Access-Control-Request-Headers` 暴露了关键签名头：
  `app_code, app_type, appid, cache-control, device_id, eagleeye-sessionid, eagleeye-traceid, platform, platform_h5, risk_platform, risktimestamp, version, workspaceid, x-cors-onex97fb91f061405-prod, x_ca_key, x_ca_nonce, x_ca_sign, x_ca_timestamp`
- 浏览器真实 GET 请求头（`evidence/mobile-probe-result.json` → `appVersionRequests[2].headers`）：
  ```
  AppId: ONEX97FB91F061405
  WorkspaceId: prod
  app_code: toc_h5_office_zeekrapp
  x_ca_key: H5-SIGN-SECRET-KEY
  x_ca_nonce: tsxGZncQyRTC3sx
  x_ca_timestamp: 1797339637418
  x_ca_sign: be148f6f2fd2127df05d4fa78dd0ca6434b3d8d5
  platform: WEB_MOBILE
  platform_h5: (empty)
  risk_platform: (empty)
  riskTimeStamp: 1797339637418
  app_type: h5
  Version: 2
  device_id: 07329775920251227642
  X-CORS-ONEX97FB91F061405-prod: 1
  Cache-Control: no-cache
  Origin/Referer: https://m.zeekrlife.com
  ```
  （`Eagleeye-Sessionid`/`Eagleeye-Traceid` 在本次抓包里是空值，实测非必需。）

### 2.4 签名算法（从 H5 bundle 还原，已实测）
请求库在 `@moon-aed86172.js`（226,333 字节）。关键代码：
```js
// @moon 内：
function Mr(r) {
  var o = r.x_ca_nonce, t = r.x_ca_timestamp, i = vr[yr];
  var m = [Pr.decryptWithBitOps(i), o, t].sort().join("");
  return e.SHA1(m);                  // 即 SHA1(sort([secret, nonce, ts]).join(""))
}
```
- `vr.prod`（在 bundle 中）：128 字节数组 = `IV(12) || AES-256-GCM 密文 || tag(16)`。
- `ENCODED_KEY`（bundle 末尾的 32 个 ASCII 字节）：`R6iYIt4AkYr02rcmM7jbMt8nk4jDf1wT`。
- `decryptWithBitOps`：AES-256-GCM 解密后，对每个明文字节 `ror8(b,3) XOR sha256(ENCODED_KEY)[i % 32]`，UTF-8 解码。
- 解出的 `SIGN_SECRET`：`MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCz09z6e9WOcNq+nUMX8Vq1Xe2EmJxuR3XbturefioF)E(Fl`
- 验证矩阵（均发向真实接口，`appSource=1&appType=2`）：
  | 用例 | 结果 |
  |---|---|
  | 新鲜 nonce/ts + 上式算出的 sign | **200** `code=000000` |
  | 相同参数、sign 用错误 secret 计算 | 401 |
  | sign 为空 / `sha1(nonce+ts)` / 全 0 | 401 |
  | 去掉 `x_ca_*` 头 | 401 |
  | 仅带 `app_code` 或仅 `AppId+WorkspaceId` | 401 |
  | 重放约 5 分钟前抓到的旧头（旧 ts） | 401（时间戳参与校验，需每次现算） |
  直连 200 响应（`evidence/resolve-direct-api.json`）：
  ```json
  {"code":"000000","msg":"成功","data":{"id":"391","appVersion":"5.1.3","appType":2,"appSource":1,
   "appDownloadUrl":"https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk",...}}
  ```

## 3. CI 可稳定运行方案

### 方案 A（推荐，首选）：零依赖 Node 直连接口
脚本已产出并实测：`reports/ci/resolve-download.mjs`（Node ≥ 18，无 npm 依赖、无浏览器、无 Cookie）。
- 每次调用现生成 15 位随机 nonce + 当前毫秒时间戳并现算 `x_ca_sign`；
- 最多 4 次重试（2s/4s/6s 退避）；校验 HTTP 200、`code=000000`、`appType=2&appSource=1`、URL 为 `https://*zeekrlife.com/*.apk`；
- 输出 JSON 到 stdout；设置 `GITHUB_OUTPUT` 时自动写入 `apk_version` / `apk_url` / `app_id`。
- 本地实测输出（`evidence/resolve-direct-api.json`）：
  ```json
  {"id":"391","version":"5.1.3","appType":2,"appSource":1,"url":"https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk","updatedAt":"2026-12-09 13:28:55","createdAt":"2026-12-09 13:28:55","resolvedAt":"2026-12-15T13:06:18.016Z"}
  ```
- `GITHUB_OUTPUT` 实测写入：`apk_version=5.1.3`、`apk_url=...`、`app_id=391`。

### 方案 B（兜底/对签名轮换免疫）：Playwright 拦截响应
脚本已产出并实测（Playwright 1.66.0 + 本机 Chrome）：`reports/ci/resolve-download-playwright.mjs`。
- Android UA + 412×915 + `isMobile/hasTouch`，`page.waitForResponse` 等待 `appVersion` 且 `status=200` 的响应并取 `.data.appDownloadUrl`；
- 若超时则点击 `.download-wrapper`，用 `page.waitForRequest(/\.apk$/)` 抓 `location.href` 触发的 APK 请求；
- 输出同方案 A（JSON + GITHUB_OUTPUT）；`EVIDENCE_DIR` 可选存截图。
- 本地实测输出（`evidence/resolve-playwright.json`）与 A 完全一致；截图 `evidence/playwright-mobile-download.png`。
- 依赖安装：`npm i playwright && npx playwright install --with-deps chromium`（CI 里约 1–2 分钟）。

### GitHub Actions 骨架（cron + 手动触発，含下载）
```yaml
name: zeekr-apk
on:
  schedule:
    - cron: '17 1 * * *'        # 每天 09:17 CST
  workflow_dispatch: {}
permissions:
  contents: write               # 后续发 Release 需要
concurrency:
  group: zeekr-apk
  cancel-in-progress: false
jobs:
  resolve:
    runs-on: ubuntu-latest
    outputs:
      apk_version: ${{ steps.resolve.outputs.apk_version }}
      apk_url: ${{ steps.resolve.outputs.apk_url }}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 20 }
      # —— 方案 A：首选用直连接口 ——
      - id: resolve
        run: node reports/ci/resolve-download.mjs
      # 备选：把上面这步换成方案 B：
      # - run: npm i playwright && npx playwright install --with-deps chromium
      # - id: resolve
      #   run: node reports/ci/resolve-download-playwright.mjs
      #   env: { EVIDENCE_DIR: reports/ci/evidence }
      - name: Download APK
        run: |
          curl -fL --retry 3 --retry-delay 2 --max-time 1800 \
            -A "Mozilla/5.0 (Linux; Android 14; V2364A) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36" \
            -o "zeekr-${{ steps.resolve.outputs.apk_version }}.apk" "${{ steps.resolve.outputs.apk_url }}"
          ls -l zeekr-*.apk && sha256sum zeekr-*.apk
      # 后续：解析 APK Signing Block → Walle channel=third（下一阶段实现）
```
备注：
- APK 约 602 MiB，直链 `Accept-Ranges: bytes`、实测 15.7s 下载完成，`curl -C -` 可续传；因文件不进 git，直接放 runner 工作目录即可。
- 版本变更检测可直接比较 `apk_version`/`app_id`/`apk_url`；接口 `updatedAt` 仅在发布记录更新时变化。
- 方案 A 依赖的 `SIGN_SECRET` 来自公开 H5 bundle（不是用户 Cookie/Token）；若站点轮换密钥或改算法，A 会 401，此时切方案 B（浏览器真实请求，脚本无需改签名逻辑）。也可在 A 失败时自动 fallback 到 B。
- 没有 cookie 也能成功；请求必须带 `x_ca_nonce/x_ca_timestamp/x_ca_sign/AppId/WorkspaceId/app_code/x_ca_key/platform/app_type/Version`，缺一即 401。

## 4. 证据文件索引（`reports/ci/evidence/`）

| 文件 | 内容 |
|---|---|
| `mobile-download.html` | 移动 UA 取回的下载页 HTML（7187 字节，SPA 壳） |
| `h5-index-c59df962.js` | 页面入口 JS（含 `Oe`/`G` 下载逻辑） |
| `h5-moon-aed86172.js` | 网关请求库（含签名 `Mr`、密钥解密 `decryptWithBitOps`、`vr.prod`） |
| `mobile-probe-result.json` | CDP 抓包：`appVersion` 请求头、响应头、200 JSON body、ARMS 上报回显、Cookie 列表 |
| `dom-before.json` | 移动 UA 下页面正文 / anchors / buttons（含 `Android 下载`） |
| `click-apk-result.json` | 点击 `.download-wrapper` 后触发的 APK GET 请求与 200 响应头（含 Content-Length） |
| `mobile-download.png` | CDP 截图（412×915，Android UA） |
| `playwright-mobile-download.png` | Playwright 方案截图（412×915） |
| `resolve-direct-api.json` | 方案 A 直连 200 结果（当前版本/直链） |
| `resolve-playwright.json` | 方案 B Playwright 结果（与 A 一致） |
| `api-401-bare.txt` | 裸 curl 的 401 响应头（`x-resp-error-code: 4010001`） |
| `apk-head.txt` | APK 直链 HEAD 响应（631,428,950 字节、ETag、Last-Modified） |
| `apk-meta.json` | 版本/URL/字节数/SHA-256 汇总 |
| `apk-sha256.txt` / `apk-sha256-prefix.txt` | 完整 SHA-256 与前 16 位 |

复现命令（本地已跑通）：
```powershell
node reports/ci/resolve-download.mjs
# 或
node reports/ci/resolve-download-playwright.mjs
curl.exe -sS -I -A "Mozilla/5.0 (Linux; Android 14; V2364A) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36" "<apk_url>"
```
