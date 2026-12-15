# t5 最终整合交付：ZEEKR Android APK third-login CI

- 任务：t5 — 整合交付（README + 产物清单 + 本地干跑证据）
- 状态：实现、验证与复审均完成；t7 复审 **verdict = pass**，t4 findings F1–F4 全部关闭（见 [review2.md](review2.md)）
- 日期：2026-12-15（UTC+8）
- 一句话：GitHub Actions 每日定时（cron `17 1 * * *` UTC）+ 手动触发，从极氪移动端下载页后端取最新官方 APK，仅改写 APK Signing Block 内 Walle `channel` 为 `third`（不改证书、不重签），经 `apksigner` v2/v3 校验与官方证书锚点断言后上传 Artifact 并发布 GitHub Release；当前上游 5.1.3，首跑预期 tag `v5.1.3-third`，产物 SHA-256 **`97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**。

**阅读顺序**：本文件（最终状态与清单）→ [README.md](../../README.md)（使用/维护手册）→ [ERRATA.md](ERRATA.md)（对 t4 报告的修订）→ [review2.md](review2.md)（t7 复审）→ 原始报告 `download-discovery.md` / `patch-tool.md` / `ci-design.md` / `review.md`（历史原文，**逐字节未改写**）。

---

## 1. 仓库目录结构（CI 交付相关路径）

```text
.github/
  workflows/zeekr-thirdlogin.yml          12 steps / 547 行 / 24,879 B — 唯一 workflow
tools/
  patch_channel.py                        739 行 / 29,021 B — Walle channel 补丁（标准库）
reports/ci/
  resolve-download.mjs                    174 行 / 7,290 B — 首选：直连 appVersion 签名 API（零依赖）
  resolve-download-playwright.mjs         91 行 / 3,730 B — 兜底：Playwright 拦截移动页响应
  download-discovery.md                   t1 原始报告（不改写）
  patch-tool.md                           t2 原始报告（不改写）
  ci-design.md                            t3 原始报告（不改写）
  review.md                               t4 原始复核报告（不改写）
  ERRATA.md                               t6 修订说明：F1–F4 修复、文档更正、t6 证据索引
  review2.md                              t7 复审：F1–F4 关闭确认（verdict=pass）
  FINAL.md                                本文件：t5 最终整合交付
  evidence/
    t5-dryrun.txt                         t5 本地干跑记录（本文件 §4.1）
    t5-hashes.txt                         t5 最终全量 SHA-256 清单（含本文件）
    t6-*.json|txt                         t6 修复的实测证据（resolve 正常/恶意/矩阵/退出码/锚点/workflow 静态）
    mobile-download.html / *.js / *.png    t1 页面/JS/截图原始取证
    mobile-probe-result.json / click-apk-result.json / dom-before.json
    resolve-direct-api.json / resolve-playwright.json / apk-*.txt|json
README.md                                 使用/维护手册（t5 定稿：143 行 / 15,491 B）
out/                                      本地验证产物（不进 CI 上传路径）
  t1-evidence/apk-5.1.3.apk               官方 5.1.3 原件（631,428,950 B）
  channel-third/com.zeekrlife.mobile-5.1.2-official-channel-third.apk   5.1.2 基准产物
  channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk   5.1.3 新基准产物
```

说明：workspace 根还有其他无关任务目录，上表只列本 CI 交付链路。CI 运行时不读取 `out/`，只使用 `tools/` 与 `reports/ci/*.mjs`；`out/` 仅作为本地回归基准。

## 2. README 要点（完整文本见 [README.md](../../README.md)）

### 2.1 移动端取链说明

- `https://m.zeekrlife.com/download` 是 Vue SPA，HTML 无 `.apk` 直链，按钮为 div 事件；页面加载即调用 `https://api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appSource=1&appType=2&t=<ms>`。裸请求 401 的根因是缺 H5 网关签名头（不是 Cookie）。
- `resolve-download.mjs` 每次现生成 15 位随机 nonce + 毫秒时间戳，计算 `x_ca_sign = SHA1(sort([SIGN_SECRET, nonce, ts]).join(''))`，并带 `AppId/WorkspaceId/app_code/x_ca_key/platform/app_type/Version` 等头；`SIGN_SECRET` 来自公开 H5 bundle 解密（非用户凭据），无 Cookie、无自定义 secret。
- 校验 HTTP 200、`code=000000`、`appType=2&appSource=1`，三字段（version/url/id）过单行白名单后一次性写 `GITHUB_OUTPUT` 三行；`ValidationError` 不重试。URL 仅接受 `https://zeekrlife-oss.zeekrlife.com/...apk`（无 query）。
- 直连失败自动回退 Playwright 1.66.0 + Chromium：移动 UA 打开下载页拦截 `appVersion` 200 响应；超时点击 `.download-wrapper` 捕获 `.apk` 请求并从官方文件名恢复 version（`app_id=unknown`）。两条路径共用同一校验器/写入器；`ZEEKR_RESOLVE_TEST_ENDPOINT` 仅本地 127.0.0.1 测试用，CI 不设置。

### 2.2 GitHub Actions 配置

- 触发：`schedule` cron `'17 1 * * *'`（UTC = 09:17 CST）+ `workflow_dispatch`（`channel` 默认 `third`）。
- `permissions: contents: write`（唯一显式权限）；`checkout` 设 `persist-credentials: false`；只有 `${{ github.token }}`，无自定义 secret；`concurrency: group=zeekr-thirdlogin-apk, cancel-in-progress=false`。
- job `build`：`ubuntu-latest`、`timeout-minutes: 60`、Node 24；**12 steps**：checkout → setup-node → resolve → validate → meta → download → patch → release notes → artifact_files → upload → release → `always()` summary。
- 补丁命令（与本地干跑一致）：`python3 tools/patch_channel.py work/official.apk -o "work/${ASSET_NAME}" --channel "$CHANNEL" --verify --apksigner "$apksigner" --json > work/patch-result.json`；apksigner 取 SDK build-tools 最新版，缺失时 `sdkmanager` 安装 `build-tools;35.0.0`。
- 命名：tag `v<version>-<channel>`；APK `com.zeekrlife.mobile-<version>-official-channel-<channel>.apk`；Artifact `zeekr-<version>-<channel>-apk`；仅 `third` 的 Release 设 `make_latest=true`。
- 幂等：同 tag 已发布 Release 且含 `state=uploaded` 且 `size>104857600` 的同名 APK → `skip=true` 并成功结束；draft/缺完整 asset 则重建并覆盖（`overwrite_files=true`、`fail_on_unmatched_files=true`）；API 非 200/404 直接失败。
- Artifact 5 文件：补丁 APK、`SHA256SUMS.txt`、`patch-result.json`、`apksigner-verify.txt`、`release-notes.md`；`retention-days: 14`、`compression-level: 0`、`overwrite: true`，上传前 `artifact_files` 逐文件 `[ ! -s ]`。Release 附件：APK + `SHA256SUMS.txt`。

### 2.3 首次推送前：复核 Action tag → commit 绑定

4 个 Action 固定到 40 位 commit SHA；匿名 API 限额 60 次/小时（t6/t7 复核时 HTTP 403），**首次推送前**用认证 `gh`（`gh auth login` 或只读 `GH_TOKEN`）复核：

```bash
gh api repos/actions/checkout/commits/v7.0.1 --jq .sha              # 期望 3d3c42e5aac5ba805825da76410c181273ba90b1
gh api repos/actions/setup-node/commits/v7.2.0 --jq .sha            # 期望 8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce
gh api repos/actions/upload-artifact/commits/v7.0.2 --jq .sha       # 期望 cf430e030ddbb5b0abf93d22962f4752f3646cd9
gh api repos/softprops/action-gh-release/commits/v3.0.6 --jq .sha   # 期望 76df9a0d4636bcedaa4271df5a97749b18adabf5
```

任何一条不符 → 停下核对 tag 是否被移动，不要推送启用 workflow。

### 2.4 首次运行预期（5.1.3）

| 项 | 预期值 |
|---|---|
| 触发 | `gh workflow run zeekr-thirdlogin.yml -f channel=third`（或等次日 09:17 CST 定时） |
| Release tag / 标题 | `v5.1.3-third` / `ZEEKR 5.1.3 (third)` |
| Artifact | `zeekr-5.1.3-third-apk`（5 个文件，retention 14 天） |
| APK 文件名 | `com.zeekrlife.mobile-5.1.3-official-channel-third.apk` |
| 官方包 | 631,428,950 B，`d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60` |
| 补丁包 | **631,428,946 B，`97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**（`zeekrlife -> third`，delta -4） |
| Step Summary | `resolve/meta/patch/artifact files/upload/release = success`；`apksigner = v2=true,v3=true,cert_same=true,cert_anchor=matched`；`skip = false` |
| 立即重跑 | `skip=true — published release v5.1.3-third already contains uploaded ...`，不重复下载/上传，job 成功 |

工作流不写死版本哈希（升级后哈希会变）；`97a6d992…7de29` 用于本地回归与首跑核对。`channel` 白名单 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。

### 2.5 真机安装与回滚

补丁包与官方包同证书（`de29a434…c8b5b8`）、同版本（`com.zeekrlife.mobile`，versionName `5.1.3`，versionCode `2026121201`，launcher `com.zeekrlife.main.SplashActivity`）：

```bash
# 取产物与校验
gh release download v5.1.3-third --pattern 'com.zeekrlife.mobile-5.1.3-official-channel-third.apk' --pattern 'SHA256SUMS.txt'
# 或 gh run download <run-id> -n zeekr-5.1.3-third-apk -D zeekr-5.1.3-third
sha256sum -c SHA256SUMS.txt          # 期望 97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29

# 安装/覆盖（同签名同 versionCode，保留数据）
adb install -r com.zeekrlife.mobile-5.1.3-official-channel-third.apk
adb shell dumpsys package com.zeekrlife.mobile | grep -E 'versionName|versionCode'   # 5.1.3 / 2026121201
adb shell monkey -p com.zeekrlife.mobile -c android.intent.category.LAUNCHER 1

# 回滚到官方同版本（直接覆盖）
adb install -r -d com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk
# 或：adb uninstall com.zeekrlife.mobile && adb install <official-5.1.3.apk>
```

- 首次安装用 `adb install`；已装官方 5.1.3 时 `-r` 直接覆盖；已装更高官方版本（如未来 5.1.4）需 `-r -d` 或卸载重装（卸载清数据）。
- 真机验证点：登录页出现第三方登录入口（`channel=third` 的预期表现，5.1.2+）。CI 不做真机 UI 测试；签名/字节正确性由 apksigner + 锚点 + 字节基准保证。

### 2.6 channel=third 钉子

- 定时无 inputs → `CHANNEL: ${{ github.event.inputs.channel || 'third' }}` 恒回退 `third`；手动默认 `third`；tag/asset/Artifact 名均带 channel；`make_latest` 仅 `third` 为 `true`。
- 产物实际值记录于 `patch-result.json`（`old_channel`/`channel`）、Release notes 与 Step Summary。
- 上游若已是 `third`：`patch_channel.py` 走 no-op（不改字节、`delta=0`），仍正常发布（`third -> third`）。
- 禁止改动：证书锚点检查、输出白名单/CR-LF 拒绝、`artifact_files` 逐文件检查、Action 40 位 SHA 固定。

### 2.7 证书锚点维护

- Workflow `patch` step 固定 `OFFICIAL_CERT_SHA256: de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`；同时约束 `patch-result.json` 的 input/output 证书集合与独立 `apksigner-verify.txt` 文本。自签/换证包即使通过 apksigner 也会被拒。
- 官方换签名时：用新官方 APK 跑 `apksigner verify --verbose --print-certs`，人工核对新指纹来源后更新 workflow 常量、测试基准、ERRATA 与 README；不得删除锚点检查或放宽为 input==output。
- 当前锚点由 5.1.2 / 5.1.3 两版官方包共同验证（DN `CN=zeerk, OU=zeerk, O=zeerk, L=HangZhou, ST=ZheJiang, C=86`）。

## 3. 产物清单与 SHA-256

### 3.1 仓库交付文件（t5 定稿）

| 文件 | 字节 / 行 | SHA-256 |
|---|---|---|
| [.github/workflows/zeekr-thirdlogin.yml](../../.github/workflows/zeekr-thirdlogin.yml) | 24,879 / 547 | `b00c518942c31ebe8561ca34a83d07ddbaa6829775b87cf64b50857553b9c4e5` |
| [tools/patch_channel.py](../../tools/patch_channel.py) | 29,021 / 739 | `b3487b2ef7c1b0e3f1f48d0e4ba41607dd3878be5ec157101754300befcb9cb6` |
| [reports/ci/resolve-download.mjs](resolve-download.mjs) | 7,290 / 174 | `68439b1b3e61bbf9e675f3d002308300d25ccd2d928c217cc9def33e30b2bd26` |
| [reports/ci/resolve-download-playwright.mjs](resolve-download-playwright.mjs) | 3,730 / 91 | `9ba167436843b2f8830888f685a282a4e2e57a1a935ab916232657293e1f0aed` |
| [README.md](../../README.md)（t5 定稿） | 15,491 / 143 | `a2f2671fb57ee639ba9950743bbb33f7119c0c8c1a1cad5709fbadb950053790` |
| [reports/ci/ERRATA.md](ERRATA.md)（t6，不改） | 16,217 / 211 | `da973e6e3a06a44201e9cf1eade5b0539585171d743a4a55f4ec97467bd8402c` |
| [reports/ci/review2.md](review2.md)（t7） | 19,705 / 197 | `8a4b09e8b8c0d14e5c4a5fcf7edb3cd10126cac60a3f4b62c841201c40dc297d` |
| [reports/ci/review.md](review.md)（t4，不改） | 25,277 / 224 | `cb629ec9da22081f0b150fb8e18e6de7c0f24b9aa354d77a680882cc349ffb55` |
| [reports/ci/download-discovery.md](download-discovery.md)（t1，不改） | 13,036 / 201 | `fc5be01953dcb83a7160311ac397f7ec239fa1927e8d3a7cca35cd8c26bff2fb` |
| [reports/ci/patch-tool.md](patch-tool.md)（t2，不改） | 12,645 / 161 | `22f8a3ceaaa1858f0b42afa32b02594f96bab8989bf4008d488cfdd529f00916` |
| [reports/ci/ci-design.md](ci-design.md)（t3，不改） | 29,655 / 448 | `1257c1860c9b5b3809cb34fc8640ab5a130f23e277b4dff8ea96cedb3d73d0da` |
| [reports/ci/evidence/t5-dryrun.txt](evidence/t5-dryrun.txt)（t5 新增） | 7,578 / 115 | `15008c9b86e36fa891eed2673b6132550b8d87225e2723d45cc8a27c86eff889` |
| [reports/ci/FINAL.md](FINAL.md)（本文件） | 见 `evidence/t5-hashes.txt` | 见 `evidence/t5-hashes.txt` |

- 工作流、脚本、resolver、ERRATA、review2 与四份原始报告的哈希均与 t7/ERRATA 记录一致（**未改动**）。
- **README 在 t5 定稿**：新增「移动端取链说明」「GitHub Actions 配置」「首次运行预期」「channel=third 钉子」「真机安装与回滚」「交付物清单/限制」等章节，t7 记录的 t6 时点 README 哈希 `2adbb1e9…91a11` 已被 t5 的 `a2f2671f…3790` 取代（仅文档扩展，无代码/workflow 变更）。
- 全量清单（含 `evidence/` 全部文件、`FINAL.md` 自身）见 [reports/ci/evidence/t5-hashes.txt](evidence/t5-hashes.txt)。

### 3.2 本地 APK 产物与基准

| 产物 | 字节 | SHA-256 |
|---|---|---|
| 官方 5.1.3 原件 [out/t1-evidence/apk-5.1.3.apk](../../out/t1-evidence/apk-5.1.3.apk) | 631,428,950 | `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60` |
| **5.1.3 third 新基准** [out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk](../../out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk) | 631,428,946 | **`97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`** |
| 5.1.2 官方原件（t2 来源，不在 workspace） | 629,568,157 | `89c5ee5ec9f28aa3368277d7b2a3d6f628a7403175f25875d63593ae93016986` |
| 5.1.2 third 基准 [out/channel-third/com.zeekrlife.mobile-5.1.2-official-channel-third.apk](../../out/channel-third/com.zeekrlife.mobile-5.1.2-official-channel-third.apk) | 629,568,153 | `5e862cf16916fbba6dc646eb2cc9a1372a5c619060afb184f0ce2c4d636b4a7c` |

两版官方与补丁包证书均为 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`；apksigner 输出 v1=false、**v2=true、v3=true**、v3.1=false、v4=false。

### 3.3 CI 运行时产物（本地已干跑模拟，云端待首跑）

- `work/com.zeekrlife.mobile-5.1.3-official-channel-third.apk` — 631,428,946 B，`97a6d992…7de29`
- `work/SHA256SUMS.txt` — `<sha256>  <asset_name>`（干跑实测 121 B）
- `work/patch-result.json` — `patch_channel.py --json` 输出（干跑实测 2,299 B；含 `signing_block` 偏移、pairs、verification）
- `work/apksigner-verify.txt` — 独立 `apksigner verify --verbose --print-certs` 原始文本（996 B）
- `work/release-notes.md` — Release notes（1,096 B / 25 行）
- Artifact：`zeekr-5.1.3-third-apk`；Release：`v5.1.3-third`（附件 APK + `SHA256SUMS.txt`）

## 4. 本地干跑证据

### 4.1 t5 本地干跑（[reports/ci/evidence/t5-dryrun.txt](evidence/t5-dryrun.txt)，2026-12-15T14:27:03Z）

在本地 Windows（python 3.12.10 / node v24.22.1 / PyYAML 6.0.3 / apksigner build-tools android-15 0.9）上，按 workflow 的实际命令与内嵌脚本执行，**不使用 bash 的等价逻辑**（本机无 bash）：

| 阶段 | 实际执行 | 结果 |
|---|---|---|
| A. workflow 静态 | PyYAML 解析最终 workflow；12 steps；提取两段 heredoc Python 并 `compile()`；核对锚点/上传路径/清单 | name、cron `17 1 * * *`、dispatch `channel` 默认 `third`、`env.CHANNEL` 回退表达式、`contents: write`、concurrency、`ubuntu-latest/60min` 全部符合；12 steps；heredoc 68 行 + 27 行 compile OK；`OFFICIAL_CERT_SHA256 = de29a434…c8b5b8`；`artifact_files` 检查 5 个 `work/` 路径与 upload 5 条 path 一致；4 个 Action pinned |
| B. 真实 resolver | `node reports/ci/resolve-download.mjs`（真实 API，`GITHUB_OUTPUT` 指向临时文件） | EXIT 0；stdout `id=391/version=5.1.3/appType=2/appSource=1/官方 URL`；`GITHUB_OUTPUT` 恰 3 行：`apk_version=5.1.3`、`apk_url=https://zeekrlife-oss.zeekrlife.com/…v.5.1.3….apk`、`app_id=391` |
| C. 真实补丁 + 验签 | 与 workflow patch step 同命令：`python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o work/<asset> --channel third --verify --apksigner <…android-15/apksigner.bat> --json`；随后独立 `apksigner verify --verbose --print-certs` | EXIT 0（17.7s）；官方 631,428,950 B → 补丁 **631,428,946 B / `97a6d992…7de29`**，`old_channel=zeekrlife`、`channel=third`、delta -4；block size 4088→4084，CD 630,386,688→630,386,684，EOCD 631,428,928→631,428,924；patch JSON：in/out `verified=true, v2=true, v3=true, v3.1=false`，`cert_same=true`，证书 `de29a434…c8b5b8`；独立 apksigner EXIT 0、`Verifies`、v2=true、v3=true、DN `CN=zeerk…C=86` |
| D. workflow 内嵌断言 | 直接从 YAML 提取 patch step 的 68 行 Python，对真实 `work/patch-result.json` + `work/apksigner-verify.txt` + `work/<asset>` 运行（GITHUB_OUTPUT 临时文件） | EXIT 0；stdout `patched size=631428946 sha256=97a6…de29 / walle channel: zeekrlife -> third / apksigner: v2=true v3=true cert_same=true cert_anchor=matched`；GITHUB_OUTPUT 6 行：`sha256`、`size`、`old_channel=zeekrlife`、`cert_sha256=de29…`、`apksigner_version=0.9`、`verify_summary=v2=true,v3=true,cert_same=true,cert_anchor=matched` |
| E. Release notes | 提取 27 行 Python，用 patch step outputs 作为 env 运行 | EXIT 0；`work/release-notes.md` 1,096 B / 25 行（含版本、old→new、大小、SHA、官方 URL/大小/SHA、v2/v3/证书锚点结论、artifact 名） |
| F. artifact 输入检查 | PowerShell 等价于 workflow `[ ! -s "$file" ]` 循环（5 个文件） | 全部存在且非空：APK 631,428,946 B、SHA256SUMS 121 B、patch-result.json 2,299 B、apksigner-verify.txt 996 B、release-notes.md 1,096 B → `DRY_RUN_OK` |

未模拟（需要 GitHub 远端）：Artifact 上传、Release 创建、真实 Step Summary 渲染、`meta` 的 GitHub API 查询。

### 4.2 t7 独立复审结论（[review2.md](review2.md)，verdict=pass）

| 编号 | 复核项 | t7 独立复测摘要 | 结论 |
|---|---|---|---|
| F1 | `app_id` 注入 → GITHUB_OUTPUT 白名单 | validator 29 项 PASS；mock 端到端 11 例 PASS（normal/numeric_id rc=0 三行；含换行 id、CRLF、33 字符、坏 host/query/zip、坏 version、坏 appType 均 rc=1 且 GITHUB_OUTPUT 不存在、仅 1 次请求）；真实 API rc=0 3 行（5.1.3/391）；Playwright 兜底 4.1s rc=0；workflow validate/meta 文本核对 + 等价规则实测 | 关闭 |
| F2 | `patch_channel.py` 退出码 | 统一 `VerificationError`：stub 矩阵 7 例全 PASS（cert mismatch=2、v2=false=2、missing apksigner=2、apksigner rc=1=2、expect-sha=1、缺 Walle=1、ok=0；失败输出删除） | 关闭 |
| F3 | Artifact 单文件完整性 | workflow 12 steps；`artifact_files`（idx8）位于 `upload`（idx9）前；5 个文件逐个 `[ ! -s ]`，清单与 upload path 一致；ERRATA §4.2 已更正 `if-no-files-found` 语义 | 关闭 |
| F4 | 官方证书可信锚点 | 内嵌断言对真实 5.1.3 产物：正例 rc=0、6 行输出含 `cert_anchor=matched`；错锚点 `00…`、畸形锚点、自签对（in==out=`ab…`）、独立 apksigner 文本篡改 4 类负例全 rc=1 且不写 GITHUB_OUTPUT | 关闭 |

回归：更新后 `patch_channel.py` 真实重跑 5.1.3 官方 → third 得 `97a6d992…7de29`（631,428,946 B，delta -4），apksigner in/out v2=v3=true、证书一致，签名未变。

### 4.3 t2 补丁基准回归（[patch-tool.md](patch-tool.md)）

- 5.1.2 官方 `89c5ee5e…016986`（629,568,157 B）→ `5e862cf1…b4a7c`（629,568,153 B，delta -4），与既有基准逐字节一致。
- 5.1.3 官方 `d36560d7…7df1c60`（631,428,950 B）→ `97a6d992…7de29`（631,428,946 B，delta -4）。
- 双向可逆：third → zeekrlife（delta +4）还原官方哈希；长 channel（delta +14）后再回改也恢复官方哈希。
- 已 == third → no-op（输出与输入逐字节相同）；原地改写、`--expect-sha256` 失败清理非原地产物、合成结构用例（EOCD 注释、多字段 JSON key 顺序、缺/重复 Walle、非法 JSON、等长替换）均通过。
- 结构差异自检：补丁前后前缀/CD SHA-256 相同、EOCD 除 CD offset 字段外全同、唯一变化 pair 为 `0x71777777`；其余 `0x7109871a`（v2，1531 B）、`0xf05368c0`（v3，1531 B）、`0x42726577`（padding，931 B）原样。

### 4.4 t1 取链结论（[download-discovery.md](download-discovery.md)）

- 页面无直链，接口 `appVersion` + H5 网关签名头是唯一可靠来源；裸请求 401，签名头实测 200；签名密钥在公开 H5 bundle 中（AES-256-GCM + ROR3/SHA256-XOR 后处理解出）。
- 直连（方案 A）与 Playwright 拦截（方案 B）实测输出一致（5.1.3 / 391 / 同 URL）；t7 再次实测两者 rc=0。

## 5. 限制说明（残余项与注意）

1. **未云端实跑**：本机无 GitHub 仓库/runner/云端环境；Artifact 上传、Release 创建、真实 Step Summary 与 Ubuntu bash 行为未实测。首次应以 `workflow_dispatch` 触发并按 §2.4 核对（tag `v5.1.3-third`、SHA-256 `97a6d992…7de29`、`cert_anchor=matched`、`artifact files=success`）；紧接着重跑验证 `skip=true`。
2. **Action tag→commit 绑定待认证复核**：匿名 GitHub API 限流（HTTP 403），t3 的 4 个期望 SHA 已在 §2.3 列出；首次推送前按 README 用认证 `gh api` 复核，任何不符先停下。
3. **本机无 bash**：未执行 `bash -n`；workflow 以 PyYAML 解析、两段内嵌 Python `compile`（68/27 行）、C/R-LF 与白名单规则等价实测、真实 patch/verify/断言/notes 干跑覆盖；首次 Ubuntu 运行是 shell 层最终验证。
4. **未重跑真机 UI**：5.1.3 补丁包仅本地 apksigner/结构/哈希验证；真机安装与“第三方登录入口”依据 t2 的 5.1.2 真机结论 + 签名未变推导。§2.5 已给出安装/回滚命令。
5. **上游依赖与白名单收紧**：直连依赖 H5 签名 secret/算法；轮换后自动回退 Playwright。URL 白名单现只接受 `https://zeekrlife-oss.zeekrlife.com/…apk` 无 query；若上游改为签名 URL/其他子域，两条路径均会拒绝（有意收紧），需同步更新正则与文档。
6. **补丁工具边界**：仅 ZIP32（ZIP64 报错）；Walle value 必须是含字符串 `channel` 的 UTF-8 JSON 对象，重写为紧凑 JSON（原始空白被规范化，其余 key 与顺序保留）；原地模式校验失败不回滚（workflow 不用原地）；不生成 v4 `.idsig`，v2/v3 签名保持有效。
7. **幂等键 `version+channel`**：同版本重新出包不会感知（需删 Release 或换 channel）；部分失败重跑可覆盖半成品，但仓库启用不可变 Release 时需手动清理半成品 Release。
8. **存储/额度**：单个 Artifact ≈0.588 GiB、保留 14 天（约 0.274 GB-month，超额约 $0.07/版本）；私有 Free 账户 500 MB 共享存储不足以容纳单次上传，需公开仓库或提升额度；Release 附件不计 Artifact 存储（单文件 <2 GiB）。
9. **调度与范围**：schedule 可能延迟数分钟到数十分钟（非实时 SLA）；只取 Android 主包（`appType=2&appSource=1`），未处理“32 位 Android 下载”入口；Release 的 `make_latest` 仅 `third` 为 true。
10. **本地 Windows 编码坑（非 workflow 缺陷）**：本机 PowerShell 重定向可能生成 UTF-16 文本；t7 用原始字节写出 apksigner 文本（等价 Ubuntu `>` 的 UTF-8）后断言正常。CI 在 Ubuntu bash 下无此问题。

## 6. 维护手册（Runbook）

| 场景 | 操作 |
|---|---|
| 首次推送前 | 复核 §2.3 的 4 条 Action commit SHA；确认 `README.md`/`FINAL.md`/`ERRATA.md`/`review2.md` 哈希（§3.1）后推送；先 `workflow_dispatch -f channel=third` 并核对 §2.4；再重跑确认 `skip=true` |
| 官方换签名证书 | 按 §2.7：读新证书指纹并人工核对来源 → 更新 workflow `OFFICIAL_CERT_SHA256`、本地基准、ERRATA/README；**不得删除锚点检查** |
| 上游 URL/接口变化 | 直连 401/字段变化时先看 Playwright 兜底是否成功；若 URL 换域/签名 URL，更新 `APK_URL_RE`（resolver + workflow validate/meta + ERRATA/README），并重跑白名单用例 |
| Action 升级 | 更新 40 位 commit SHA 与注释、更新 README §2.3 期望值；保留 upload 前 `artifact_files` 检查 |
| Playwright 升级 | 改 workflow 中 `playwright@<ver>` 与 README/ci-design；本机实跑 `resolve-download-playwright.mjs` |
| 补丁工具行为变化 | 用 5.1.3 官方包回归：期望 631,428,946 B / `97a6d992…7de29`；5.1.2 回归：`5e862cf1…b4a7c`；检查 v2/v3=true、证书 `de29…c8b5b8` |
| 新版本发布后 | 首跑核对新旧哈希、证书锚点、delta、`old_channel`；更新 FINAL/README 的“当前上游/预期产物”基准（不写进 workflow 的 `--expect-sha256`） |
| 文档修改原则 | `download-discovery.md`、`patch-tool.md`、`ci-design.md`、`review.md` **不改写**；口径更正进 ERRATA；最终状态/清单/干跑证据进 README + FINAL |

## 7. 变更与状态记录（t5）

- 新增：`reports/ci/FINAL.md`（本文件）、`reports/ci/evidence/t5-dryrun.txt`、`reports/ci/evidence/t5-hashes.txt`。
- 更新：`README.md` 在 t5 定稿（143 行 / 15,491 B / `a2f2671f…3790`；t6 时点哈希 `2adbb1e9…91a11` 仅存档于 ERRATA/review2）。
- 未改动：`.github/workflows/zeekr-thirdlogin.yml`、`tools/patch_channel.py`、`reports/ci/resolve-download.mjs`、`reports/ci/resolve-download-playwright.mjs`、`reports/ci/ERRATA.md`、`reports/ci/review2.md`、`reports/ci/review.md` 及三份原始报告、`out/` 基准 APK —— 哈希与 §3.1/t7 记录一致。
- 复审状态：t7 verdict=pass，F1–F4 关闭；残余项见 §5（均不阻塞，首次推送前完成 §2.3 认证复核）。
