# GitHub Actions 定时拉取 + Walle channel 自动补丁设计

- 任务：t3 — GitHub Actions 定时（cron + 手动触发）拉取极氪最新 Android APK，改写 Walle channel 为 `third`，验证、上传 Artifact 并发布 GitHub Release
- 交付物：`.github/workflows/zeekr-thirdlogin.yml`、本报告
- 复用：t1 的 `reports/ci/resolve-download.mjs`（首选直连）/`reports/ci/resolve-download-playwright.mjs`（兜底）；t2 的 `tools/patch_channel.py`
- 当前上游（2026-12-15 再次实测）：`5.1.3`（id `391`）；首个正式运行预计产出 `v5.1.3-third` /
  `zeekr-5.1.3-third-apk`，Walle `zeekrlife -> third`，APK SHA-256 应为
  `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`（t2 基准；由工作流动态计算，不写死）

---

## 1. Workflow 总览

```text
schedule 17 1 * * * (UTC, 北京时间 09:17)
workflow_dispatch { channel: "third" }
        |
        v
[1] checkout + setup-node 24
        |
        v
[2] resolve-download.mjs（零依赖签名 API）
        |-- 失败 --> npm Playwright 1.66.0 + chromium --> resolve-download-playwright.mjs
        v
[3] 校验 version / URL；必要时从 URL 恢复版本号
        |
        v
[4] 计算 tag/文件名/Artifact 名；查 Releases API
        |-- 已发布 Release 且含已上传的大于 100 MiB 的同名 APK --> SKIP（成功退出）
        v
[5] 磁盘检查（≥3 GiB 且 ≥2×Content-Length+512 MiB）→ curl 断点续传下载官方 APK → SHA-256
        |
        v
[6] tools/patch_channel.py --channel <channel> --verify --apksigner ... --json
        |   + 独立 apksigner verify --verbose --print-certs
        |   + Python 断言 patch JSON：channel、大小、SHA、v2/v3、证书一致
        v
[7] 生成 release-notes.md + SHA256SUMS.txt；删除官方原包
        |
        v
[8] actions/upload-artifact@v7（retention 14 天，compression 0）
        |
        v
[9] softprops/action-gh-release@v3（创建/更新 Release，overwrite_files=true）
        |
        v
[10] always() 打印并写入 GitHub Step Summary
```

11 个 step（含 checkout/setup），完整定义见 [.github/workflows/zeekr-thirdlogin.yml](../../.github/workflows/zeekr-thirdlogin.yml)。

---

## 2. 触发、命名与幂等（同版本跳过）

### 2.1 触发

| 触发 | 配置 | 说明 |
|---|---|---|
| 定时 | `cron: '17 1 * * *'` | 每日 01:17 UTC = 09:17 CST；GitHub 高负载时 schedule 可能延迟数分钟到数十分钟，不是实时 SLA |
| 手动 | `workflow_dispatch.inputs.channel` | 可选，默认 `third`，类型 string；未填/空时 `github.event.inputs.channel \|\| 'third'` 回退 |

`channel` 约束：`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。不满足时在 `meta` 步骤即失败，避免非法字符进入 tag、文件名、shell。99% 场景使用默认 `third`。

### 2.2 命名规则

| 项 | 规则 | 5.1.3 + third 示例 |
|---|---|---|
| Release tag | `v<version>-<channel>` | `v5.1.3-third` |
| APK 文件/Release asset | `com.zeekrlife.mobile-<version>-official-channel-<channel>.apk` | `com.zeekrlife.mobile-5.1.3-official-channel-third.apk` |
| Artifact 名 | `zeekr-<version>-<channel>-apk` | `zeekr-5.1.3-third-apk` |
| Release 标题 | `ZEEKR <version> (<channel>)` | `ZEEKR 5.1.3 (third)` |

- 默认 channel 的 Release 设 `make_latest=true`；自定义 channel 设 `make_latest=false`，避免非 `third` 产物成为仓库 Latest。
- tag 与文件名都带 channel，因此 `third` 与自定义 channel 互不覆盖；也满足“Artifact 名含版本”的要求。

### 2.3 版本去重（Release 作为持久状态）

`meta` 步骤请求：

```http
GET https://api.github.com/repos/<owner>/<repo>/releases/tags/v<version>-<channel>
Authorization: Bearer ${{ github.token }}
Accept: application/vnd.github+json
```

判定矩阵：

| API 状态 | 判定 | 动作 |
|---|---|---|
| 200，`draft=false`，assets 中存在 `name=<asset_name>`、`state=uploaded`、`size > 104857600` 的 asset | 已发布 | `skip=true`，后续下载/补丁/上传/Release 全部跳过，job 成功，Summary 标注 skip 原因 |
| 200，draft 或没有完整同名 asset | 半成品 | `skip=false`，重跑补丁并复用/覆盖该 tag 的 Release |
| 404 | 无该 Release | `skip=false`，正常执行 |
| 其他 HTTP（401/403/429/5xx） | API/鉴权/限流异常 | 立即失败，**不**当作“无 Release”继续，避免重复发布 |
| 网络错误/curl 非零 | 未知 | shell 失败退出 |

- **幂等键 = `<version> + <channel>`**。同版本同 channel 不重复下载 630 MB，也不重复占用 Artifact 存储。
- 只检查 APK asset 的 `state/size`，不只看 Release 是否存在：Release action 中途失败留下的空 Release 会被重试修复，不会被误判为完成。
- 若上游同一版本号重新出包（同 version 但二进制变化），该逻辑不会感知；这是任务“同版本则跳过”的预期取舍。需要重建时手动删除对应 Release 后触发，或改用新的 channel。
- 这里没有单独的状态文件/cache，Release 是 durable state，失败重跑不会丢状态。

---

## 3. 拉取与校验

### 3.1 解析最新版本/直链

首选（t1 方案 A，无浏览器/无 Cookie）：

```bash
node reports/ci/resolve-download.mjs
```

- 调 `api-gw-toc.zeekrlife.com/zeekrlife-app-user/v1/pub/appVersion?appSource=1&appType=2&t=<ms>`，现算 H5 网关签名头；脚本内含 4 次尝试与 JSON/域名/后缀校验。
- 成功后脚本直接向 `GITHUB_OUTPUT` 追加 `apk_version`、`apk_url`、`app_id`；stdout 仍打印 JSON 便于日志审计。
- 本次本地实测（2026-12-15T13:40:23Z）：`version=5.1.3`、`id=391`、URL 为 t1 报告中的 631,428,950 字节官方包。

兜底（t1 方案 B，仅当直连脚本失败时）：

```bash
npm install --no-save --no-package-lock playwright@1.66.0
./node_modules/.bin/playwright install --with-deps chromium
node reports/ci/resolve-download-playwright.mjs
```

- 使用真实移动 UA/视口打开 `https://m.zeekrlife.com/download`，拦截 `appVersion` 200 响应；超时则点击 `.download-wrapper` 捕获 `.apk` 请求。
- 用于 H5 签名 secret/算法轮换等直连失效场景；不需要把任何签名 secret 写进 workflow。
- 点击兜底拿不到响应体时版本是 `unknown`，下一 step 用官方 APK 文件名 `...-v.<version>-<数字>-<数字>.apk` 恢复版本；恢复失败则失败。
- 兜底会临时安装 Node 依赖和 Chromium（约数百 MB、1–2 分钟），只在异常路径发生。

### 3.2 解析结果校验

`Validate resolved version and URL` step 在任何网络/下载动作之前：

- version：`^[0-9]+(\.[0-9]+){1,3}([._-][0-9A-Za-z]+)*$`（`5.1.3` 通过）；
- URL：必须 `https://` + `*.zeekrlife.com` 或 `zeekrlife.com` 域名 + 路径以 `.apk` 结尾，仅允许字母数字及 `._~/%+@=,!-` 等安全字符，可带受限 query；
- 两项都通过 `$GITHUB_OUTPUT` 输出为 `version/url/app_id` 供下游使用；不通过直接 `::error` 退出。

这些校验将 API 返回值视为不可信输入；下游非 release-notes 的 shell 拼接处均用 env+引号，**不把 version/channel/URL 直接内插进 `run:` 脚本**。

### 3.3 下载（630 MB 级）

`Download official APK` step：

1. `df -B1 --output=avail work` 取可用空间，要求 **至少 3 GiB**。
2. `curl -fsSIL` 发移动 UA 的 HEAD 取最终 `Content-Length`；如果 HEAD 失败，只告警并继续（仍受 3 GiB 通用门槛保护）。拿到长度后要求剩余空间 ≥ `2 × Content-Length + 512 MiB`（5.1.3 下约 1.68 GiB），因为补丁阶段同时存在官方原包和输出包。
3. `curl` 下载到 `work/official.apk`：
   - `-fL`、`--connect-timeout 30`、`--max-time 1200`（单次 20 分钟）、`--speed-limit 10240 --speed-time 60`（低速 60 秒即中止，可续传）；
   - 外层最多 5 次尝试；只有文件已有字节时才加 `-C -`，每次由 `stat -c %s` 重新取偏移，避免首次请求 `Range: bytes=0-` 依赖服务端行为；
   - 5.1.3 OSS 实测返回 `Accept-Ranges: bytes`，断点续传可用；正常路径 t1 实测 15.7 秒，CI 不依赖这个速度假设。
4. 成功条件：curl 退出 0，或重试失败但文件大小已等于 `Content-Length`（处理“尾包已到、curl 仍报错”）。
5. 最终大小硬校验：若 HEAD 有长度必须逐字节相等；且不得小于 100 MiB（防 200 错误页/空文件冒充 APK）。
6. `sha256sum` 计算官方包哈希并写入 step output `official_sha256/size/content_length`，日志打印。

**时长**：job `timeout-minutes: 60`；resolve 15、download 30、patch 20（顺序上限超过 60 时由 job 级 60 分钟硬截断）。下载 step 的超时是硬上限，curl 单次 20 分钟 + 5 次续传在成功路径上远低于此。

---

## 4. 补丁与 apksigner 验证

`Patch Walle channel and verify signatures` step：

### 4.1 apksigner 选择

```bash
sdk_root="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
find "$sdk_root/build-tools" -mindepth 2 -maxdepth 2 -name apksigner | sort -V | tail -n 1
```

- 优先使用 `ubuntu-latest` 预装 Android SDK 的最新 build-tools（按版本排序取最后一个）。
- 一个都没找到时，才通过 `sdkmanager` 接受 licenses 并安装 `build-tools;35.0.0`，再重新查找。
- 最终要求 apksigner 存在且可执行，日志打印路径、`apksigner --version`、`java -version` 首行。

### 4.2 补丁命令

```bash
python3 tools/patch_channel.py work/official.apk \
  -o "work/<ASSET_NAME>" \
  --channel "$CHANNEL" \
  --verify \
  --apksigner "$APKSIGNER" \
  --json > work/patch-result.json
```

- 使用 t2 的流式、原子写盘实现；只解析/重拼 APK Signing Block 的 Walle pair，不重签、不动证书。
- `--verify` 内部对输入与输出各跑一次 `apksigner verify --verbose --print-certs`：两者 rc=0、v2/v3=true、证书 SHA-256 集合一致；任一失败按 t2 约定 EXIT=2 并删除非原地输出；结构类错误 EXIT=1 且不写产物。
- workflow 未传 `--expect-sha256`：版本升级后哈希会变，写死旧基准会让升级即失败。改为对本次实际产物做一致性断言并在 Release notes/Step Summary 公开哈希；若 `5.1.3 -> third`，本次产物应与 t2 基准 `97a6d992…7de29` 一致。

### 4.3 独立二次验证与断言

补丁成功后：

```bash
"$APKSIGNER" verify --verbose --print-certs "$patched" > work/apksigner-verify.txt
sha256sum "$patched"
```

再以 Python 读取 `work/patch-result.json` 做硬断言（失败即 `SystemExit`，step 失败）：

- `output_sha256` == 实际 `sha256sum`（大小写归一）；
- `output_size` == 实际文件字节数；
- `channel` == 请求的 channel；
- `verification.cert_same is True`；
- `verification.input/output.v2` 与 `.v3` 全为 `true`；
- 输入/输出 `cert_sha256` 非空且集合相等。

断言通过后写入：

- `work/SHA256SUMS.txt`：`<patched_sha256>  <asset_name>`（可用于 `sha256sum -c`）；
- step outputs：`sha256`、`size`、`old_channel`（换行归一为空格后输出）、`cert_sha256`、`apksigner_version`、`verify_summary=v2=true,v3=true,cert_same=true`。

最后 `rm -f work/official.apk`：官方原包只在验证通过后删除，释放约 602 MiB；若在前序步骤失败，释放后 runner 回收，不会污染下一次运行。

### 4.4 当 Walle 已是 third 时

`patch_channel.py` 对 `old_channel == channel` 走 no-op：只复制输入到输出、不修改任何字节、仍然执行 verify。workflow 视为成功并继续上传/Release；Release notes 显示 `third -> third`，`delta=0`。不会因此静默跳过发布。

---

## 5. 发布：Release notes、Artifact、Release

### 5.1 Release notes

`Prepare release notes` 用 Python 读取 step outputs，生成 `work/release-notes.md`，包含：

- 产物文件名、版本、Walle channel（old -> new）、字节数、最终 SHA-256；
- 上游下载页、官方 APK URL、官方字节数、官方 SHA-256；
- `apksigner` 结论（v2/v3 true、证书输入/输出一致）、证书 SHA-256、apksigner 版本、Artifact 名。

不把 API 的任意字段原样当 Markdown 结构；只使用已校验的 version/URL/channel 与 JSON 中的哈希/证书字段。

### 5.2 Artifact

```yaml
uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
with:
  name: ${{ steps.meta.outputs.artifact_name }}
  path: |
    work/<asset_name>
    work/SHA256SUMS.txt
    work/patch-result.json
    work/apksigner-verify.txt
    work/release-notes.md
  if-no-files-found: error
  retention-days: 14
  compression-level: 0
  overwrite: true
```

- 名称含版本与 channel；如 `zeekr-5.1.3-third-apk`。
- 内容：补丁 APK（约 602 MiB）+ 哈希清单 + 补丁 JSON（签名/结构/偏移/verification）+ apksigner 原始输出 + Release notes。
- `compression-level: 0`：APK 本身已是 ZIP，二次压缩收益极低；v7 README 明确建议对难压缩大文件用 0，以显著减少 CPU/上传时间，产物大小基本等于原包。
- `overwrite: true`：同一 workflow run 重跑时替换同名 Artifact，避免“name already exists”。
- `if-no-files-found: error`：任一文件缺失即失败。
- `retention-days: 14`：自定义短保留期，降低 Artifact 存储占用；不依赖仓库默认 90 天。

### 5.3 GitHub Release

```yaml
uses: softprops/action-gh-release@76df9a0d4636bcedaa4271df5a97749b18adabf5 # v3.0.6
with:
  tag_name: ${{ steps.meta.outputs.tag }}
  name: ZEEKR ${{ steps.meta.outputs.version }} (${{ steps.meta.outputs.channel }})
  body_path: work/release-notes.md
  target_commitish: ${{ github.sha }}
  files: |
    work/<asset_name>
    work/SHA256SUMS.txt
  fail_on_unmatched_files: true
  overwrite_files: true
  draft: false
  prerelease: false
  make_latest: ${{ steps.meta.outputs.channel == 'third' && 'true' || 'false' }}
```

- 放在 Artifact 上传之后：Artifact 上传失败则 `success()` 为 false，Release step 不会执行，不会出现“Release 有包、Artifact 没有”的半完成状态。
- 创建或更新同一 tag 的 Release；`overwrite_files=true` 允许重跑覆盖半成品上传；`fail_on_unmatched_files=true` 防止空 glob 静默成功。
- `target_commitish` 固定为运行时的 `github.sha`，保证 tag 指向可追溯提交。
- Release 附件为 APK + `SHA256SUMS.txt`；Release notes 中记录上游 SHA 与最终 SHA。

### 5.4 Step Summary

最终 `Print run summary` 使用 `if: always()`，即使前序失败也输出并 `tee -a $GITHUB_STEP_SUMMARY`：

- resolve/meta/patch/artifact/release 各 step outcome；
- channel、version、APK URL、tag、skip 状态/原因；
- APK 字节数、最终 SHA-256、apksigner 结论（`v2=true,v3=true,cert_same=true`）。

成功日志同时包含 `Downloaded ... upstream SHA-256=...`、`patched size=... sha256=...`、`walle channel: ... -> ...`、`apksigner: ...`，满足摘要要求。

---

## 6. 权限、安全与供应链

### 6.1 权限

```yaml
permissions:
  contents: write
```

- 唯一显式权限是 `contents: write`：查 GitHub Release、创建/更新 Release、上传 Release asset 需要。
- 不授予 `actions: write`（upload-artifact 使用 Actions 注入的 runtime token，不需要 `GITHUB_TOKEN` 的 actions 权限）、不授予 `packages`、`id-token`、`security-events`。
- `actions/checkout` 设 `persist-credentials: false`，避免把 `GITHUB_TOKEN` 留在 `.git/config` 给后续 shell/第三方工具使用。
- `GH_TOKEN` 只在 `meta` step 以 env 注入；`softprops/action-gh-release` 只拿到 `${{ github.token }}`。
- 无任何自定义 repository secret。t1 的签名 secret 来自公开 H5 bundle，已在 `resolve-download.mjs` 中内置，不需要 secret/env 配置。
- 触发仅 `schedule` + `workflow_dispatch`，没有 `pull_request`/`issue_comment` 等可由外部输入触发的路径；`channel` 是唯一人工输入，且先做白名单正则校验。

### 6.2 第三方 Action 固定到 commit SHA

所有 Action 用完整 40 位 commit SHA 固定，注释版本；通过 GitHub API `repos/.../commits/<tag>` 核对过 tag→commit（2026-12-15）：

| Action | 版本 | Commit SHA |
|---|---|---|
| `actions/checkout` | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-node` | v7.2.0 | `8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce` |
| `actions/upload-artifact` | v7.0.2 | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
| `softprops/action-gh-release` | v3.0.6 | `76df9a0d4636bcedaa4271df5a97749b18adabf5` |

v7/v3 系列 action 运行时为 `node24`，`ubuntu-latest`（GitHub-hosted）支持；workflow 里 `setup-node` 也固定 Node 24，保证 resolver 运行环境一致。Playwright 兜底固定 `1.66.0`。

### 6.3 输入与数据流

- API 的 `version`、`url`、`app_id` 和人工 `channel` 都先过格式白名单，再进入 tag/文件名/shell 变量；`run` 脚本内全部通过带引号的 env 使用。
- `url` 域名限定 `zeekrlife.com` 及其子域、HTTPS、`.apk` 后缀与受限字符；防止被异常响应引导到非官方域。
- `jq` 只解析 GitHub Releases API 的 JSON；`patch-result.json` 只被 Python `json.load` 读取并断言，不 `eval`。
- Release notes/Step Summary 使用受控字段；`old_channel` 在写入 `$GITHUB_OUTPUT` 前、`apksigner_version` 在写入前均把 `\r\n` 压成空格，避免破坏 GitHub 输出格式。
- 上游链接与脚本作为 t1/t2 已审阅的仓库文件使用；workflow 不在运行时从上游下载代码执行（只下载 APK 数据）。

---

## 7. 资源、Artifact 限制与存储成本

### 7.1 Runner 磁盘与时间

- `ubuntu-latest` 标准 runner 公开规格为 4 vCPU / 16 GB RAM / 约 14 GB SSD（以 runner 实际环境为准）。
- 5.1.3 单包 631,428,950 B（约 602.2 MiB）：
  - 下载后官方原包：约 602 MiB；
  - 补丁输出：约 602 MiB（5.1.3 Walle 缩短 4 B，最终 631,428,946 B）；
  - 同时存在峰值约 1.18 GiB；workflow 的硬门槛是 3 GiB 可用，以及 Content-Length 已知时 `2×size+512 MiB`（约 1.68 GiB）。
  - Playwright 兜底另需数百 MB，最坏仍在 14 GB 级别内；补丁成功立即删除官方原包，Artifact/Release 上传时工作目录只剩 ~602 MiB 的补丁包和元数据。
- 时间预算：job 60 分钟；resolve 15；download 30；patch 20；Artifact/Release 使用默认 step 超时（受 job 60 分钟约束）。正常路径下载约十几秒（t1 实测 15.7s）、补丁/验签约几十秒、两次上传各约 1–2 分钟；60 分钟留足重试与慢网络余量。

### 7.2 Artifact 限制

- `upload-artifact@v7` README：单个 job 最多创建 **500 个 Artifact**；本 workflow 只创建 1 个，远低于限制。
- 同一次 workflow run 内 Artifact 名称必须唯一；`overwrite: true` 处理同一 run 重跑。
- retention：本 workflow 显式 `retention-days: 14`（必须在仓库/组织/企业设置的 retention 上限内；默认 90 天；公开仓库可设 1–90 天，私有仓库可设 1–400 天）。
- v7 默认 `archive: true`，上传时打包；压缩级别 0 下 artifact 包体约 602 MiB（按官方二进制 GB 口径约 0.588 GB）。ZIP 上传默认不保留可执行权限，本产物是 APK + 文本元数据，不影响使用。
- **单个 Artifact 大小以后端限制为准**；本包约 602 MiB，远低于 GitHub artifact 后端上限，无需拆分。

### 7.3 存储配额与成本

GitHub Actions 的 Artifact 存储按账户套餐的 included storage 计，并与 GitHub Packages 共享额度（官方文档 `about-billing-for-github-actions`，2026-12 读取）：

| 套餐 | Artifact + Packages 共享存储包含量（每账户） |
|---|---|
| GitHub Free / Free for organizations | 500 MB |
| GitHub Pro | 1 GB |
| GitHub Team | 2 GB |
| GitHub Enterprise Cloud | 50 GB |

计费口径（官方文档 "How storage billing works"）：

- 存储按 **每小时使用量累计**，单位为 **GB-Hours**，月末除以当月小时数换算成 **GB-Month**；这里 1 GB = 2^30 B（GiB），1 GB-Month 约 720 GB-Hours（30 天月）。
- 私有仓库：Artifact 存储计入上述额度；超出部分按共享存储（artifacts + Packages）**$0.25 USD / GB-month** 计费。GitHub 的用量数据约 6–12 小时更新一次；删除 Artifact 会立即降低当前占用、停止后续累计，但已累计的 GB-Hours 不回退。
- 公开仓库：标准 GitHub-hosted runner 的 Actions 使用免费；Artifact 仍受上传大小与账户共享存储上限约束，建议保持短保留期（实际是否出账以账户账单页为准）。
- 本 workflow 的占用：单个 Artifact ≈ **0.588 GB**（602.2 MiB / 631.4 MB 十进制），保留 14 天；若一个月只发一版，按小时累计约 `0.588 GB × 14 × 24 = 197.6 GB-Hours`，折合 30 天月约 **0.274 GB-month**。若全部为超额计费，约 `0.274 × $0.25 ≈ $0.07 USD/版本`。若 14 天内发布 N 个不同版本，则当前在库约 `N × 0.588 GB`（`skip` 的同版本/同 channel 不新增占用）。
- 私有 Free 账户仅 500 MB，单个 Artifact 0.588 GB 已超出包含额度：首次上传可能因共享存储额度不足失败，需要改用公开仓库、升级套餐或购买额度（≥ 约 0.6 GB 并给旧 Artifact 留余量）。上传失败会阻止 Release step（见 §8），不会留下只有 Release 没有 Artifact 的结果。
- **Release 附件**：Release 的 APK 附件不计入 Actions Artifact 存储。按 GitHub 官方文档：单次 Release 最多 **1000** 个 asset，单个文件必须小于 **2 GiB**，Release 总大小与带宽不设限。本 APK 约 0.588 GiB < 2 GiB；长期分发由 Release 承担，Artifact 只是 14 天构建产物副本。
- 若仓库流量/存储政策敏感，可把 `retention-days` 调低到 1–7 天；APK 仍永久保留在 Release 附件中。Release 附件删除需走 Releases 页面/API，不受 Artifact 过期影响。

---

## 8. 失败策略

| 阶段 | 触发条件 | 行为 | 产物/状态 |
|---|---|---|---|
| resolve | 直连 API 4 次尝试均失败 | 自动切 Playwright 1.66.0 + chromium 兜底 | 兜底成功则继续；失败 job 失败 |
| resolve 兜底 | npm/apt/浏览器安装失败、页面无响应、未捕获 APK 请求 | 非零退出 | 无下载/无上传/无 Release |
| resolved | version 非法；`unknown` 且无法从 URL 恢复；URL 非 `https://*.zeekrlife.com/*.apk` | `::error` + exit 1 | 无下载/无上传/无 Release |
| meta | channel 不在白名单；GitHub API 返回非 200/404（鉴权、限流、5xx）；JSON 解析失败 | exit 1 | 不把 API 故障误判成无 Release |
| meta | 已发布 Release 且有已上传同名 APK（>100 MiB） | `skip=true`，成功结束 | 不下载、不打补丁、不上传重复产物 |
| download | 可用空间 <3 GiB；Content-Length 已知时空间 <2×size+512 MiB | exit 1 | 无补丁/无上传/无 Release |
| download | HEAD 失败 | 告警并继续（仍受 3 GiB 门槛与大文件最低 100 MiB 校验） | 继续 |
| download | curl 失败后下一次 `-C -` 续传；最多 5 次 | 全部失败 → exit 1 | 无补丁/无上传/无 Release |
| download | 最终大小 != Content-Length，或 <100 MiB | exit 1 | 无补丁/无上传/无 Release |
| patch | `patch_channel.py` EXIT=1（结构异常/缺 Walle/重复 Walle/非法 JSON） | job 失败；脚本不写输出 | 无 Artifact/无 Release |
| patch | `patch_channel.py` EXIT=2（apksigner 不可用或验证失败） | job 失败；脚本删除非原地输出 | 无 Artifact/无 Release |
| patch | 独立 apksigner verify 非零，或 Python 断言失败（SHA/大小/channel/v2/v3/证书不一致） | exit 1 | 无 Artifact/无 Release；官方原包保留到 runner 回收 |
| release notes | 生成失败 | 后续 step 的 `success()` 为 false | 无 Artifact/无 Release |
| upload | Artifact 上传失败（含配额不足/文件名错误） | job 失败；Release step 因 `success()` 不执行 | 可重跑；Artifact `overwrite=true` |
| release | softprops 创建/更新/上传失败 | job 失败；Artifact 已存在 | 重跑时 meta 检测 asset 不完整 → 重新构建并 `overwrite_files=true`；若仓库开启不可变 Release 导致无法覆盖，需要先手动删除半成品 Release（或关闭不可变发布）再重跑 |
| 任意 | 失败/取消 | 最终 summary 仍尝试输出（`always()`） | 便于从 Actions 日志直接看到版本、skip 原因和失败阶段 |

设计取舍：

- **不跳过同版本但缺 APK 的 Release**：宁可重下 630 MB 也要修复半成品状态。
- **不把下载/patch 错误吞掉**：所有验证失败都以非零退出，后续 release 用 `if: success()` 保护。
- **Artifact 先于 Release**：Artifact 失败不会产生 Release；Release 失败可重跑且 Artifact 可覆盖。
- **artifact 配额不足**：上传失败会明确停在 upload step；若私有 Free 账户 500 MB 配额不足，需改用公开仓库或提升额度，不能靠工作流绕过账户配额。

---

## 9. 本地验证记录

本次在本地 Windows 工作区完成（不修改上游服务）：

1. **Workflow YAML 解析**：PyYAML `safe_load` 成功，`jobs.build.steps` 11 个 step 全部识别，env/if/with 表达式语法结构完整。
2. **内嵌 Python 编译**：从 YAML 实际解析后的 `run` 中提取 2 段 `python3 - <<'PY'` heredoc，`compile(..., "exec")` 均通过（patch 断言 46 行、release notes 27 行）。
3. **内嵌 Python 逻辑模拟**：在临时目录用合成 `patch-result.json` + 占位 APK 路径执行两段 Python，验证：
   - 输出 `sha256/size/old_channel/cert_sha256/apksigner_version/verify_summary=v2=true,v3=true,cert_same=true`；
   - release notes 生成 25 行、979 字节（合成值），包含版本号、SHA、官方大小、v2/v3、证书一致结论；模拟通过（退出码 0）。
4. **直连 resolver 复测**：`node reports/ci/resolve-download.mjs` 返回 `5.1.3` / id `391` / 官方 URL（与 t1 一致）。
5. **Action pin 核对**：通过 GitHub API 读取 tag 对应 commit，4 个 Action SHA 如上表（2026-12-15 查询）；读取了 upload-artifact v7.0.2 与 softprops v3.0.6 的 `action.yml` 确认全部输入名（`retention-days`、`compression-level`、`overwrite`、`overwrite_files`、`fail_on_unmatched_files`、`make_latest`）有效。
6. **下载前 HEAD 实测**：用 workflow 同款移动 UA 对 resolver 返回的直链执行 `curl -fsSIL`，exit 0，`HTTP/1.1 200 OK`、`Content-Length: 631428950`、`Content-Type: application/vnd.android.package-archive`、`Accept-Ranges: bytes`；下载 step 的 HEAD 解析与断点续传前提成立。
7. **限制说明**：本地无 Docker/GitHub runner，未在 cloud ubuntu-latest 实际执行整条 workflow，也未实际创建 Release/Artifact（需要推送到有 Actions 的 GitHub 仓库）。首次真实运行应从 `workflow_dispatch` 触发并核对 `v5.1.3-third` 产物哈希 `97a6d992…7de29` 与 Step Summary。

真实仓库首次验证命令（GitHub CLI）：

```bash
gh workflow run zeekr-thirdlogin.yml -f channel=third
gh run watch
```

若 `v5.1.3-third` 已存在且包含完整 APK，预期运行会在 `meta` 后跳过并成功结束；否则完整跑通后生成 Release/Artifact。重跑一次应命中 skip 分支，验证幂等。

---

## 10. 已知限制与维护建议

- **依赖上游接口/页面结构**：直连签名 secret 或 `appVersion` 字段变化时，直连会 401/解析失败；Playwright 兜底依赖移动页面 DOM/接口路径。若两者都变，job 明确失败，不会发旧版/错包。
- **只支持 ZIP32 APK**：`patch_channel.py` 对 ZIP64 会报错；官方当前为 ZIP32。v4 签名（`.idsig`）不生成，官方包本身 v4=false，APK 的 v2/v3 签名保持有效。
- **只处理 Android `appType=2 & appSource=1` 主包**：不做 32 位包（t1 未单独追踪其 URL）。
- **不做真机安装测试**：CI 只做 apksigner 验签/证书一致与结构断言；真机安装/第三方登录 UI 回归在 t1/t2 的本地真机链路验证。
- **不感知同版本重打包**：幂等键为 version+channel；上游同版本替换二进制时不会自动重建，需删除对应 Release 或更换 channel。
- **不可变 Release 仓库**：部分失败时无法覆盖半成品 asset，需人工清理后再重跑。
- **schedule 延迟**：GitHub 定时任务非精确闹钟；需要立即获取时使用 `workflow_dispatch`。
- **维护**：Action 版本升级时同步更新 40 位 SHA 与注释；Playwright 兜底版本固定，升级时改 `playwright@1.66.0`；上游新版本导致验证失败时先看 `patch-result.json`/`apksigner-verify.txt` 定位是 Walle 结构、证书还是 apksigner 行为变化。

### 参考文档

- GitHub Actions limits：<https://docs.github.com/en/actions/reference/limits>
- GitHub Actions 计费与存储（included storage、GB-Hours、$0.25/GB-month、$0.006/min）：<https://docs.github.com/en/billing/concepts/product-billing/github-actions>
- Actions 存储额度摘要（docs `actions-included-quotas`）：<https://docs.github.com/en/actions/concepts/billing-and-usage>
- upload-artifact v7 README（500 artifact/job、compression、retention、overwrite）：<https://github.com/actions/upload-artifact/tree/v7.0.2>
- Releases 存储/带宽/大小限制：<https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#storage-and-bandwidth-quotas>
- softprops/action-gh-release v3 输入：<https://github.com/softprops/action-gh-release/tree/v3.0.6>
