# ZEEKR Android APK third-login CI

GitHub Actions 定时从极氪移动端下载页后端取最新 Android APK，仅改写 APK Signing Block 内的 Walle `channel`（默认 `third`），不改证书、不重签；通过 `apksigner` 验证后上传 Artifact 并发布 GitHub Release。

## 交付物

| 路径 | 说明 |
|---|---|
| [.github/workflows/zeekr-thirdlogin.yml](.github/workflows/zeekr-thirdlogin.yml) | 每日 cron（`17 1 * * *` UTC = 09:17 CST）+ `workflow_dispatch`（可选 `channel`，默认 `third`） |
| [reports/ci/resolve-download.mjs](reports/ci/resolve-download.mjs) | 直连 `appVersion` 签名接口解析最新版本/APK URL（零 npm 依赖） |
| [reports/ci/resolve-download-playwright.mjs](reports/ci/resolve-download-playwright.mjs) | 直连失败时的 Playwright 页面拦截兜底 |
| [tools/patch_channel.py](tools/patch_channel.py) | Walle channel 补丁工具（流式写盘，EXIT 0/1/2 契约见下） |
| [reports/ci/download-discovery.md](reports/ci/download-discovery.md) | t1 取链链路原始报告（不改写） |
| [reports/ci/patch-tool.md](reports/ci/patch-tool.md) | t2 补丁工具原始报告（不改写） |
| [reports/ci/ci-design.md](reports/ci/ci-design.md) | t3 CI 设计原始报告（不改写） |
| [reports/ci/review.md](reports/ci/review.md) | t4 独立复核原始报告（不改写） |
| [reports/ci/ERRATA.md](reports/ci/ERRATA.md) | t6 对 t4 findings 的修订说明、文档更正与验证证据索引 |
| [reports/ci/review2.md](reports/ci/review2.md) | t7 复审报告（verdict=pass，F1–F4 关闭） |
| [reports/ci/FINAL.md](reports/ci/FINAL.md) | t5 最终整合交付：仓库结构、产物清单与 SHA-256、本地干跑证据、限制 |
| [reports/ci/evidence/](reports/ci/evidence/) | 各阶段原始证据；t5 干跑为 [t5-dryrun.txt](reports/ci/evidence/t5-dryrun.txt) |

原始报告保留历史原文；与最新代码不一致的描述以 `ERRATA.md`、`review2.md` 与 workflow 为准。最终整合版见 [reports/ci/FINAL.md](reports/ci/FINAL.md)。

## 移动端取链说明

- `https://m.zeekrlife.com/download` 是 Vue SPA，HTML 里只有 `<div id="app">`，没有 `.apk` 直链；下载按钮是 div 事件（`location.href = <appDownloadUrl>`）。
- 页面加载即请求 `https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appSource=1&appType=2&t=<ms>`。裸请求返回 401，根因是缺 H5 网关签名头（不是 Cookie）。
- `resolve-download.mjs` 复现签名：每次生成 15 位随机 nonce + 当前毫秒时间戳 `ts`，`x_ca_sign = SHA1(sort([SIGN_SECRET, nonce, ts]).join(''))`，并带 `AppId/WorkspaceId/app_code/x_ca_key/platform/app_type/Version` 等头。`SIGN_SECRET` 由公开 H5 bundle 的 AES-GCM 配置解出（非用户 Cookie/Token），脚本内置，**不需要任何 Cookie 或自定义 secret**。
- 校验 `HTTP 200`、`code=000000`、`appType=2`、`appSource=1`，三个输出字段（version / URL / id）全部通过单行白名单后才一次性写 `GITHUB_OUTPUT`（三行：`apk_version=…`、`apk_url=…`、`app_id=…`）；`ValidationError` 不重试。
- 直连失败（密钥轮换/接口变化）时 workflow 自动回退 Playwright 1.66.0 + Chromium：用 Android UA 打开下载页并拦截 `appVersion` 的 200 响应；超时则点击 `.download-wrapper` 捕获 `.apk` 请求、从官方文件名恢复版本（`app_id=unknown`，符合白名单，仅展示）。两条路径共用同一校验器与输出写入器。
- 本次实测（2026-12-15）：`version=5.1.3`、`id=391`，URL 为 `https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk`，官方包 631,428,950 B，SHA-256 `d36560d7…7df1c60`。
- 仅本地测试用 `ZEEKR_RESOLVE_TEST_ENDPOINT`（只接受 `http://127.0.0.1:PORT/appVersion`），CI 不设置。

## GitHub Actions 配置

- 触发：`schedule`（cron `17 1 * * *` UTC = 北京时间 09:17）与 `workflow_dispatch`（输入 `channel`，默认 `third`）。
- `permissions: contents: write`（唯一显式权限）；`actions/checkout` 设 `persist-credentials: false`；除 `${{ github.token }}` 外无任何自定义 secret。
- `concurrency: group: zeekr-thirdlogin-apk, cancel-in-progress: false`：定时与手动共用一把锁，避免并发写同一个 Release。
- job `build`：`ubuntu-latest`、`timeout-minutes: 60`、Node 24；共 **12 steps**：
  checkout → setup-node（Node 24）→ resolve（首选直连，失败回退 Playwright）→ validate（CR/LF + 三项白名单）→ meta（命名、channel 校验、查已有 Release）→ download（空间门槛、断点续传、大小/SHA）→ patch（`patch_channel.py --verify` + 独立 `apksigner verify` + Python 锚点/一致性断言）→ release notes → validate artifact inputs（5 文件逐个 `[ ! -s ]`）→ upload-artifact@v7.0.2 → action-gh-release@v3.0.6 → `always()` Step Summary。
- 4 个 Action 全部固定到 40 位 commit SHA（见下表）。
- 补丁命令：`python3 tools/patch_channel.py work/official.apk -o "work/${ASSET_NAME}" --channel "$CHANNEL" --verify --apksigner "$apksigner" --json > work/patch-result.json`。apksigner 取 `ANDROID_HOME`/`ANDROID_SDK_ROOT` 下 build-tools 的最新版；若 ubuntu runner 没有则用 `sdkmanager` 安装 `build-tools;35.0.0`。
- 命名：Release tag `v<version>-<channel>`；APK `com.zeekrlife.mobile-<version>-official-channel-<channel>.apk`；Artifact `zeekr-<version>-<channel>-apk`；Release 标题 `ZEEKR <version> (<channel>)`。仅 `channel=third` 的 Release 设 `make_latest=true`。
- 幂等：`meta` 查到同 tag 的已发布 Release（`draft=false`）且其 assets 含同名、`state=uploaded`、`size > 104857600` 的 APK 时 `skip=true`，跳过下载/补丁/上传并以成功结束；draft 或缺完整同名 asset 不跳过，重跑并覆盖（`overwrite_files=true`、`fail_on_unmatched_files=true`）。API 非 200/404（鉴权、限流、5xx）直接失败，不误判为“无 Release”。
- Artifact 内容 5 个文件：补丁 APK、`SHA256SUMS.txt`、`patch-result.json`、`apksigner-verify.txt`、`release-notes.md`；`retention-days: 14`、`compression-level: 0`、`overwrite: true`、`if-no-files-found: error`（单文件完整性由 `Validate artifact inputs` 保证）。Release 附件为补丁 APK + `SHA256SUMS.txt`。

## 触发与预期产物

```bash
gh workflow run zeekr-thirdlogin.yml -f channel=third
gh run watch
```

- 当前上游（2026-12-15 实测）：版本 `5.1.3`（接口 id `391`），官方 APK 631,428,950 B，SHA-256 `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60`。
- **首次运行预期**：Release tag `v5.1.3-third`（标题 `ZEEKR 5.1.3 (third)`）；Artifact `zeekr-5.1.3-third-apk`（5 个文件）；APK `com.zeekrlife.mobile-5.1.3-official-channel-third.apk`，631,428,946 B，SHA-256 **`97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**（`channel=zeekrlife -> third`，delta -4）。
- 首次成功运行的 Step Summary 应显示：`resolve/meta/patch/artifact files/upload/release = success`、`apksigner = v2=true,v3=true,cert_same=true,cert_anchor=matched`、`APK SHA-256 = 97a6d992…7de29`、`skip = false`。
- 紧接着重跑一次应命中幂等：`skip = true — published release v5.1.3-third already contains uploaded com.zeekrlife.mobile-5.1.3-official-channel-third.apk`，不重新下载/补丁/上传，job 仍成功。
- 同一 `<version>+<channel>` 已有发布 Release 且包含上传完整（>100 MiB）的同名 APK 时，同样在 `meta` 后跳过；需要重建时先删除该 Release 或换 channel。
- `channel` 允许 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。自定义 channel 使用 `v<version>-<channel>` 独立 tag，且不设为 Latest。

## 首次推送前：复核 Action tag → commit 绑定

Workflow 使用 4 个固定到 40 位 commit SHA 的 Action。GitHub 匿名 REST API 限额为 60 次/小时；首次推送前请用已认证的 `gh`（`gh auth login` 或设置具只读公开仓库权限的 `GH_TOKEN`）复核 tag 指向的 commit 是否与本仓库常量一致：

```bash
gh api repos/actions/checkout/commits/v7.0.1 --jq .sha
# 期望 3d3c42e5aac5ba805825da76410c181273ba90b1（v7.0.1）

gh api repos/actions/setup-node/commits/v7.2.0 --jq .sha
# 期望 8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce（v7.2.0）

gh api repos/actions/upload-artifact/commits/v7.0.2 --jq .sha
# 期望 cf430e030ddbb5b0abf93d22962f4752f3646cd9（v7.0.2）

gh api repos/softprops/action-gh-release/commits/v3.0.6 --jq .sha
# 期望 76df9a0d4636bcedaa4271df5a97749b18adabf5（v3.0.6）
```

任何一条与期望不符，先停下核对 tag 是否被移动/重写，不要推送启用 workflow。`gh api` 的 `commits/<tag>` 会解析 annotated tag 到实际 commit；如使用 `git/ref/tags/<tag>` 则需再解引用 tag 对象。

## 证书锚点维护（官方换签名时必须更新）

Workflow 的 `Patch Walle channel and verify signatures` step 固定了官方签名证书 SHA-256 锚点：

```yaml
OFFICIAL_CERT_SHA256: de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8
```

- 该值同时比对 `patch-result.json`（来自 `apksigner --print-certs`）与独立的 `work/apksigner-verify.txt`；`v2=true`、`v3=true`、input/output 证书一致之外，还必须等于此锚点。自签或换证 APK 即使通过 `apksigner verify` 也会失败。
- **官方更换签名证书时**：从新官方 APK 用 `apksigner verify --verbose --print-certs <new-official.apk>` 读出新的 `Signer #1 certificate SHA-256 digest`，人工核对指纹来源后，更新 workflow 中的 `OFFICIAL_CERT_SHA256` 常量；同时更新测试基准、`reports/ci/ERRATA.md` 与本说明。不要删除锚点检查或放宽为“input 与 output 一致”。
- 当前锚点是 t2 两个官方版本（5.1.2 / 5.1.3）验证过的证书 `CN=zeerk, OU=zeerk, O=zeerk, L=HangZhou, ST=ZheJiang, C=86`。

## channel=third 钉子与维护口径

- **默认固定 third**：定时触发没有 inputs，`CHANNEL: ${{ github.event.inputs.channel || 'third' }}` 回退 `third`；手动触发 `channel` 默认也是 `third`；tag、APK 文件名、Artifact 名全部携带 channel；`make_latest` 仅在 `channel == 'third'` 时为 `true`。
- **产物内 channel 可核对**：`work/patch-result.json` 记录 `old_channel` 与 `channel`，Release notes 与 Step Summary 显示 `old -> new`；`apksigner` 证书锚点与哈希断言同时生效。
- **上游已是 third 时**：`patch_channel.py` 走 no-op（不修改任何字节、`changed=false, delta=0`），workflow 视为成功并照常发布（notes 显示 `third -> third`），不会误判失败或重复改字节。
- **不写死版本哈希**：版本升级后产物哈希会变；workflow 以本次 `patch_result.output_sha256` 与实际 `sha256sum` 一致性断言 + 官方证书锚点兜底。`5.1.3 -> third` 的本地基准 `97a6d992…7de29` 仅用于本地回归与首跑核对，不要写进 workflow 的 `--expect-sha256`。
- 维护时不要改：`OFFICIAL_CERT_SHA256` 检查、三项输出白名单、CR/LF 拒绝、`artifact_files` 逐文件检查、Action 40 位 SHA 固定；这些是复审关闭项（F1–F4）。

## URL 与输出注入防护

- `resolve-download.mjs` / `resolve-download-playwright.mjs` 只输出三行 `GITHUB_OUTPUT`：`apk_version`、`apk_url`、`app_id`。三个值分别通过单行白名单（version `^[0-9]+(?:\.[0-9]+){1,3}(?:[._-][0-9A-Za-z]+)*$` / 精确 `https://zeekrlife-oss.zeekrlife.com/...apk` 无 query / `app_id ^[0-9A-Za-z._-]{1,32}$`），任何含 CR/LF 或非法字符的字段都会以非零退出且**不写** `GITHUB_OUTPUT`。
- Workflow 的 `validate` step 对三个字段再做相同白名单/长度/换行校验，`meta` step 在调用 GitHub API 与拼 tag/文件名之前还会防御性重校验一次。
- URL 只接受 `https://zeekrlife-oss.zeekrlife.com/` 前缀且以 `.apk` 结尾；不接受 query、其他子域或仿冒父域。若上游改为签名 URL 或换子域，两条解析路径会按设计拒绝并失败，需同步更新 `APK_URL_RE`、validate/meta 正则与文档。

## 真机安装与回滚

补丁 APK 与官方包**证书相同、版本相同（`com.zeekrlife.mobile`，versionName `5.1.3`，versionCode `2026121201`，launcher `com.zeekrlife.main.SplashActivity`）**，仅 Walle channel 不同：

```bash
# 1) 取产物并校验（二选一；Release 带 APK 与 SHA256SUMS.txt）
gh release download v5.1.3-third --pattern 'com.zeekrlife.mobile-5.1.3-official-channel-third.apk' --pattern 'SHA256SUMS.txt'
gh run download <run-id> -n zeekr-5.1.3-third-apk -D zeekr-5.1.3-third
sha256sum -c SHA256SUMS.txt        # 期望 97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29

# 2) 安装/覆盖（同签名同 versionCode，保留数据）
adb install -r com.zeekrlife.mobile-5.1.3-official-channel-third.apk
adb shell dumpsys package com.zeekrlife.mobile | grep -E 'versionName|versionCode'   # 5.1.3 / 2026121201

# 3) 启动验证
adb shell monkey -p com.zeekrlife.mobile -c android.intent.category.LAUNCHER 1
```

- 首次安装：`adb install com.zeekrlife.mobile-5.1.3-official-channel-third.apk`。
- 设备已装官方 5.1.3：`adb install -r` 直接覆盖（同证书、同 versionCode 2026121201），应用数据保留。
- 设备已装更高版本官方包（如未来 5.1.4）：先备份必要数据，再 `adb install -r -d` 允许降级，或卸载后安装（卸载清数据）；是否降级由使用者评估。
- 真机验证点：启动后登录页应出现第三方登录入口（Walle `channel=third` 的预期表现，5.1.2+）。仓库 CI 只验证 apksigner v2/v3、证书锚点、结构与字节基准，不跑真机 UI。
- **回滚**：取回同版本官方包（5.1.3 官方 SHA-256 `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60`；官方下载页/官方 URL），同签名可直接覆盖：

  ```bash
  adb install -r -d com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk
  # 或先卸载再装：adb uninstall com.zeekrlife.mobile && adb install <official-5.1.3.apk>
  ```

  官方与补丁包证书均为 `de29a434…c8b5b8`，`-r` 覆盖不会触发签名不一致错误。

## 关键验证与退出码契约

- `resolve-download.mjs` 正常：EXIT 0，`GITHUB_OUTPUT` 三行（实测 `apk_version=5.1.3` / `apk_url=...` / `app_id=391`）；恶意 `id` 含换行：EXIT 1，不写 `GITHUB_OUTPUT`。
- `tools/patch_channel.py`：EXIT 0 成功（含 no-op）；EXIT 1 参数/结构/`--expect-sha256` 等；EXIT 2 所有 apksigner 相关失败（找不到、执行失败、输入/输出验签失败、证书不一致、要求的 v2/v3 不通过）。非原地输出在失败时删除；原地模式不回滚（workflow 不使用原地）。
- Artifact 上传前有 `Validate artifact inputs` step，对 5 个文件逐个 `test -s`；`if-no-files-found: error` 仅作“零文件匹配”兜底，不能替代逐文件检查。
- 最终整合说明、产物清单与 SHA-256、本地干跑证据、限制见 [reports/ci/FINAL.md](reports/ci/FINAL.md)；修订、测试证据与限制另见 [reports/ci/ERRATA.md](reports/ci/ERRATA.md)、[reports/ci/review2.md](reports/ci/review2.md) 与 [reports/ci/evidence/t5-dryrun.txt](reports/ci/evidence/t5-dryrun.txt)；Artifact 存储配额与成本见 [reports/ci/ci-design.md](reports/ci/ci-design.md) §7 与 ERRATA 的补充口径。
