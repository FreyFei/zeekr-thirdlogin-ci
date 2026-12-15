# t6 修订 ERRATA：关闭 t4 复核 findings（F1–F4）

- 依据：[reports/ci/review.md](review.md)（verdict=`needs_revision`，SHA-256 `cb629ec9da22081f0b150fb8e18e6de7c0f24b9aa354d77a680882cc349ffb55`，原始报告不改写）
- 修订日期：2026-12-15
- 原则：原始报告（`download-discovery.md`、`patch-tool.md`、`ci-design.md`、`review.md`）**逐字节不改**；修订说明、更正口径和新增验证证据统一记录在本文件。t5 最终 README/FINAL 以此为准。

## 0. Findings 关闭状态

| 编号 | 级别 | 复核问题 | 修订状态 | 关键证据 |
|---|---|---|---|---|
| F1 | medium（blocking） | `app_id` 未校验写入 `$GITHUB_OUTPUT`，换行可注入/覆盖下游 `url` | **已修复** | 正常 EXIT 0 三行；恶意 id EXIT 1 且输出文件不存在；workflow validate/meta 二次白名单 |
| F2 | low | `patch_channel.py` 验证失败返回 1 与文档 EXIT=2 不符 | **已修复（改脚本统一为 2）** | stub 矩阵：cert mismatch=2、v2=false=2、expect-sha=1、missing=2、ok=0 |
| F3 | low | `if-no-files-found: error` 并不保证“任一文件缺失失败” | **已修复（加逐文件检查 + 更正措辞）** | 新增 `artifact_files` step，逐文件 `[ ! -s ]`；upload 前执行 |
| F4 | low | 未把官方签名证书钉为可信锚点 | **已修复** | `OFFICIAL_CERT_SHA256` 匹配 patch JSON + 独立 apksigner 文本；错误锚点被拒绝；README 维护流程 |
| 残余 | info | 4 个 Action 的 tag→commit 绑定需首次推送前复核 | **已写入 README** | 本机 GitHub 匿名 API 再次请求返回 403（额度）；README 提供认证 `gh api` 命令与期望 SHA |

更新后的交付物 SHA-256：

| 文件 | 行/字节 | SHA-256 |
|---|---|---|
| `.github/workflows/zeekr-thirdlogin.yml` | 12 steps / 547 行 / 24,879 B | `b00c518942c31ebe8561ca34a83d07ddbaa6829775b87cf64b50857553b9c4e5` |
| `reports/ci/resolve-download.mjs` | 174 行 / 7,290 B | `68439b1b3e61bbf9e675f3d002308300d25ccd2d928c217cc9def33e30b2bd26` |
| `reports/ci/resolve-download-playwright.mjs` | 91 行 / 3,730 B | `9ba167436843b2f8830888f685a282a4e2e57a1a935ab916232657293e1f0aed` |
| `tools/patch_channel.py` | 739 行 / 29,021 B | `b3487b2ef7c1b0e3f1f48d0e4ba41607dd3878be5ec157101754300befcb9cb6` |
| `README.md`（新增） | 78 行 / 6,273 B | `2adbb1e93a25eb8d435425df29a4c908b722ff1ea02958283f99b784ba791a11` |

原始报告保持不变（修订前后哈希一致）：

| 原始报告 | SHA-256 |
|---|---|
| `reports/ci/download-discovery.md` | `fc5be01953dcb83a7160311ac397f7ec239fa1927e8d3a7cca35cd8c26bff2fb` |
| `reports/ci/patch-tool.md` | `22f8a3ceaaa1858f0b42afa32b02594f96bab8989bf4008d488cfdd529f00916` |
| `reports/ci/ci-design.md` | `1257c1860c9b5b3809cb34fc8640ab5a130f23e277b4dff8ea96cedb3d73d0da` |
| `reports/ci/review.md` | `cb629ec9da22081f0b150fb8e18e6de7c0f24b9aa354d77a680882cc349ffb55` |

---

## 1. F1 — resolve 输出白名单与 `GITHUB_OUTPUT` 注入

### 1.1 改动

`reports/ci/resolve-download.mjs`：

- 新增导出白名单与校验器（三个输出字段全部先校验，且正则本身都不含 CR/LF）：
  - `APP_ID_RE = /^[0-9A-Za-z._-]{1,32}$/`（`validateAppId`：仅接受 string 或非负安全整数并转 string；空串/超 32/换行/其他类型直接拒绝）；
  - `VERSION_RE = /^[0-9]+(?:\.[0-9]+){1,3}(?:[._-][0-9A-Za-z]+)*$/`（`validateVersion`）；
  - `APK_URL_RE = /^https:\/\/zeekrlife-oss\.zeekrlife\.com\/[A-Za-z0-9._~/%+@=,!-]+\.apk$/`（`validateApkUrl`，只接受官方 OSS 前缀 + `.apk` 结尾，不再接受 query/其他子域）。
- `resolveOnce()` 在返回前校验 `id / appVersion / appDownloadUrl`；`validate*` 抛出 `ValidationError`，主循环不再对结构/注入类错误重试，直接 EXIT 1。
- 输出改为 `renderGithubOutput(name, value, pattern)` + `writeGithubOutputs(out)`：
  - 三个字段全部校验通过并把完整 payload 渲染完成后，才单次 `appendFileSync`；任何字段异常都不写（不会留下部分输出）。
  - `renderGithubOutput` 在追加前再次显式拒绝 CR/LF；三个字段在正常用例下是**三行单行格式**。
- 新增仅用于本地测试的 `ZEEKR_RESOLVE_TEST_ENDPOINT`，仅接受 `http://127.0.0.1:PORT/appVersion`；生产默认 endpoint 不变，CI 不设置该变量。

**关于 heredoc 的实现选择**：任务给出“改 heredoc（`name<<EOF`）或干脆不输出 `app_id`”两种方式，同时又要求正常用例保持“三行输出”。多行 heredoc 会把物理输出变成 9 行，与三行契约冲突；因此本次保留三行单行输出，但把安全性做得更严格：三个值的字符类均不允许 CR/LF，`renderGithubOutput` 再显式拒绝 CR/LF，且先完整渲染再一次性写入。正常三行、恶意换行拒绝、无部分写入均由下方实测覆盖。`app_id` 仍只作展示，不参与任何下游决策。

`reports/ci/resolve-download-playwright.mjs`：

- 引入同一组 `validateAppId / validateVersion / validateApkUrl / writeGithubOutputs`，不再自行拼接输出。
- 响应体路径要求 `code === '000000'`、`appType=2`、`appSource=1`，并校验 id/version/URL；非法 payload 不再能写 `GITHUB_OUTPUT`。
- 点击兜底路径的 URL 先过 `validateApkUrl`；版本号从官方文件名 `...-v.<ver>-<digits>-<digits>.apk` 提取；无响应体时 `id` 填 `unknown`（符合白名单、仅展示）。
- Playwright 的 `GITHUB_OUTPUT` 同样固定三行。

`.github/workflows/zeekr-thirdlogin.yml`：

- `Validate resolved version and URL` 改为 `Validate resolved version, URL and app id`：
  - 先检查 `$version$url$app_id` 是否包含 `\n`/`\r`，有则失败；
  - URL 只接受 `^https://zeekrlife-oss\.zeekrlife\.com/[A-Za-z0-9._~/%+@=,!-]+\.apk$`；
  - `unknown` 版本从 URL 恢复（恢复路径也限定官方 OSS 前缀与 `.apk` 结尾）；
  - 版本走原白名单；
  - `app_id` 必须匹配 `^[0-9A-Za-z._-]{1,32}$`（空值也失败）；
  - 全部通过后 `printf 'version=%s\nurl=%s\napp_id=%s\n'` 写入（值不含换行）。
- `Compute release identity and check previous release`（meta）在调用 GitHub API/拼 tag 前，对 `VERSION / APK_URL / APP_ID` 再做一次防御性 CR/LF + 白名单校验；即使上游 step 输出被污染也不会进入 API URL、tag 或文件名。

### 1.2 实测证据

1. **正常用例**：[evidence/t6-resolve-normal.json](evidence/t6-resolve-normal.json)、[evidence/t6-resolve-normal.github_output.txt](evidence/t6-resolve-normal.github_output.txt)
   - `node reports/ci/resolve-download.mjs` → **EXIT 0**
   - stdout：`id=391`、`version=5.1.3`、`appType=2`、`appSource=1`、官方 OSS URL
   - `GITHUB_OUTPUT` 恰 3 行：`apk_version=5.1.3` / `apk_url=https://zeekrlife-oss.zeekrlife.com/...apk` / `app_id=391`
2. **异常用例（含换行 id）**：[evidence/t6-resolve-malicious-id.json](evidence/t6-resolve-malicious-id.json)
   - 本地 mock `appVersion` 返回 `id = "391\nurl=https://evil.example/x.apk"`，其余字段合法
   - 进程 **EXIT 1**，stdout 为空，stderr：`unexpected app id ... "391\nurl=https://evil.example/x.apk"`
   - `GITHUB_OUTPUT` **不存在（0 字节）**；mock 仅收到 1 次请求（`ValidationError` 不重试）
3. **白名单用例矩阵**：[evidence/t6-validator-cases.txt](evidence/t6-validator-cases.txt)
   - 15 项输入校验 + 1 项写入校验全部 PASS；包括 id 32 字符通过/33 字符拒绝/空拒绝/`\n`/`\r\n` 拒绝；http、父域仿冒、其他子域、`.apk?x=1`、`.zip` 均拒绝；`writeGithubOutputs` 对恶意 id 先拒绝且 `GITHUB_OUTPUT` 不存在。
4. **Playwright 兜底回归**：[evidence/t6-resolve-playwright-normal.json](evidence/t6-resolve-playwright-normal.json)、[evidence/t6-resolve-playwright-normal.github_output.txt](evidence/t6-resolve-playwright-normal.github_output.txt)
   - 本机 Chrome（临时将仓库根 `node_modules` junction 到 `out/pwtest/node_modules`，跑完已删除）实测 `resolve-download-playwright.mjs` **EXIT 0**，三行输出与直连一致（`app_id=391`、`5.1.3`、同 URL）。

> 既有 ci-design.md §3.2/§6.3 曾声称 `app_id` 已过白名单，t4 指出当时实现不符；修订后该声明成立。旧报告中“任意 `*.zeekrlife.com` / 可带 query”的 URL 口径由本 ERRATA 收紧为官方 OSS 前缀且 `.apk` 结尾。

---

## 2. F4 — 官方签名证书可信锚点

### 2.1 改动

- Workflow `patch` step 固定：

  ```yaml
  OFFICIAL_CERT_SHA256: de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8
  ```

- `work/apksigner-verify.txt` 独立生成后，workflow 内嵌 Python（从 `patch-result.json` 与独立 apksigner 文本两处）做锚点断言：
  1. `expected_cert` 必须是 64 位小写十六进制（常量被改坏也失败）；
  2. `verification.input/output.cert_sha256` 集合必须**严格等于** `{OFFICIAL_CERT_SHA256}`（不再只比较 input 与 output 相等）；
  3. 重新解析 `work/apksigner-verify.txt` 中所有 `Signer #N certificate SHA-256 digest`，集合也必须严格等于锚点；
  4. 任一不符即 `SystemExit`（step 失败，后续 artifact/release 不执行）。
- 日志、`verify_summary` 与 Release notes 均体现锚点匹配：`GITHUB_OUTPUT` 的 `verify_summary` 由 `v2=true,v3=true,cert_same=true` 扩展为 `v2=true,v3=true,cert_same=true,cert_anchor=matched`；Release notes 文字更新为“输入/输出证书一致且匹配官方证书锚点”。
- 新增根 [README.md](../../README.md) 的“证书锚点维护”章节：官方换签名时用 `apksigner --print-certs` 核对新指纹后显式更新 workflow 常量，同步更新基准与 ERRATA，不得删除锚点检查。

### 2.2 实测证据

- [evidence/t6-real-patch-anchor.json](evidence/t6-real-patch-anchor.json)：用真实 5.1.3 官方包 + 本机 build-tools android-15 的 apksigner 重跑 `patch_channel.py --verify --apksigner ... --json`，再执行 workflow 内嵌断言：
  - 输出仍为 631,428,946 B，SHA-256 `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`（与 t2 基准一致）；
  - 正确锚点：PASS，输出 `verify_summary=v2=true,v3=true,cert_same=true,cert_anchor=matched`；
  - 把锚点替换为 `00…00`：被拒绝，错误 `official certificate anchor mismatch: expected=000… input=de29…`，且未写 `GITHUB_OUTPUT`。

---

## 3. F2 — `patch_channel.py` 退出码统一

### 3.1 改动

选择“改脚本为 EXIT=2”，使文档 `patch-tool.md:77` / `ci-design.md:186/:389` 的契约与实际一致：

- 新增 `class VerificationError(PatchError)`；
- `check_verification()` 的 4 类失败（输入验签失败、输出验签失败、证书不一致、输出缺 `v2/v3`）统一抛 `VerificationError`；
- `_run_apksigner()` 把 `OSError`/`subprocess.SubprocessError`（含超时）包装为 `VerificationError("apksigner 执行失败…")`；
- `main()` 判定：`isinstance(exc, VerificationError) or "apksigner" in str(exc)` → EXIT=2；其余 `PatchError`（结构/参数/`--expect-sha256` 等）仍 EXIT=1。

未改变结构/字节写盘逻辑；非原地失败仍删除已写输出。

### 3.2 实测证据

[evidence/t6-patch-exitcodes.json](evidence/t6-patch-exitcodes.json) / [evidence/t6-patch-exitcodes.txt](evidence/t6-patch-exitcodes.txt)（stub apksigner，在真实 5.1.3 官方包上执行）：

| 用例 | 实际 EXIT | 期望 EXIT | 输出文件 | 结果 |
|---|---|---|---|---|
| 全部通过（cert=de29…、v2/v3=true） | 0 | 0 | 存在 | PASS |
| 输入/输出证书不一致 | **2** | 2 | 已删除 | PASS |
| 输出 `v2=false` | **2** | 2 | 已删除 | PASS |
| `--expect-sha256` 不匹配 | 1 | 1 | 已删除 | PASS |
| 找不到 apksigner | 2 | 2 | 不存在 | PASS |

（同轮真实 apksigner 回归见 §2.2：EXIT=0、基准 SHA 不变。）

---

## 4. F3 — Artifact 文件完整性检查

### 4.1 改动

- Workflow 在 Release notes 之后、`upload-artifact` 之前新增 step `Validate artifact inputs`（id `artifact_files`，与 upload 相同 `if: success() && steps.meta.outputs.skip != 'true'`）：

  ```bash
  for file in "work/${ASSET_NAME}" work/SHA256SUMS.txt work/patch-result.json work/apksigner-verify.txt work/release-notes.md; do
    if [ ! -s "$file" ]; then
      echo "::error::Missing or empty artifact input: ${file}"
      exit 1
    fi
    stat -c '%s %n' "$file"
  done
  ```

  任一文件缺失或为 0 字节即 EXIT 1；之后的 upload/release 因 `success()` 为 false 不执行。
- `Print run summary` 增加 `artifact files` 状态行（`steps.artifact_files.outcome`）。
- workflow 现在共 **12 steps**（t3 报告写 11 步，已被本 ERRATA 取代）。

### 4.2 文档更正（ci-design.md 原文不改写）

`reports/ci/ci-design.md` §5.2 原句：

> `if-no-files-found: error`：任一文件缺失即失败。

**更正为**：

> `upload-artifact@v7` 的 `if-no-files-found: error` 只在 `path` **没有任何文件匹配**时才失败；`path` 列表里个别文件缺失不会触发。工作流另设 `Validate artifact inputs` step，在 upload 前对 5 个文件逐个执行 `[ ! -s "$file" ]`，任一缺失/空文件即失败，作为单文件完整性的实际保证。

---

## 5. 残余项 — Action tag→commit 绑定复核

- t3 实现时经 GitHub API 查询并记录的 tag→commit 期望值：
  - `actions/checkout@v7.0.1` → `3d3c42e5aac5ba805825da76410c181273ba90b1`
  - `actions/setup-node@v7.2.0` → `8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce`
  - `actions/upload-artifact@v7.0.2` → `cf430e030ddbb5b0abf93d22962f4752f3646cd9`
  - `softprops/action-gh-release@v3.0.6` → `76df9a0d4636bcedaa4271df5a97749b18adabf5`
- t6 再次用本机匿名 GitHub API 复核时收到 **HTTP 403**（t4 已记录匿名额度 60 次/小时耗尽），本轮未能重新验证；该限制已写入根 [README.md](../../README.md)「首次推送前：复核 Action tag → commit 绑定」章节。
- 首次推送前应执行 README 中的 4 条认证 `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`（`gh auth login` 或带只读公开仓库 token），输出必须与上表一致，否则停止推送。

---

## 6. 对原报告其他口径的补充/更正

以下均为在本 ERRATA 中生效，不修改原始报告：

1. `ci-design.md` 的 workflow step 数由 11 改为 **12**（新增 `artifact_files`）；id 列表为 `resolve/resolved/meta/download/patch/artifact_files/upload/release`。
2. URL 校验由 `https://*.zeekrlife.com/...apk`（可选 query）收紧为 **`https://zeekrlife-oss.zeekrlife.com/...apk`，不接受 query**。
3. `app_id` 白名单由“待实现/声明”变为三个输出字段全部严格白名单 + CR/LF 拒绝 + 全量渲染后单次写；`resolve-download-playwright.mjs` 共用同一校验器。
4. `verify_summary` 由 `v2=true,v3=true,cert_same=true` 扩展为 **`v2=true,v3=true,cert_same=true,cert_anchor=matched`**；`cert_sha256` 锚点固定为 `de29a434…c8b5b8`。
5. Artifact 单文件限制：`if-no-files-found: error` 语义按 §4.2 更正；action 的 500 artifact/job、retention 14 天、0.588 GiB、存储配额/成本口径不变（见 ci-design §7）。
6. 退出码：`patch-tool.md` / `ci-design.md` 写的 EXIT=2 分类现在与脚本一致（F2 通过改脚本解决）；原地模式校验失败不回滚的已声明限制仍在。

---

## 7. 验证范围与限制

- 本轮实测：直连正常/恶意 id、白名单矩阵、Playwright 正常、真实 apksigner 补丁与锚点正反例、stub apksigner 退出码矩阵均通过；证据在上表及 `reports/ci/evidence/t6-*`。
- 未在云端 `ubuntu-latest` 实跑 workflow/Artifact/Release；workflow 仅做 PyYAML 解析与内嵌 Python `compile`（2 段均通过），并用真实 apksigner 单独执行了 patch step 的内嵌断言。本机无 bash，未执行 `bash -n`；workflow 的 `[[ =~ ]]`/CRLF 检查为静态审阅 + 与 resolver 同规则测试。
- 未修改/重跑真机安装；仍以 apksigner v2/v3 + 官方证书锚点 + t2 字节级基准作为签名/产物正确性证据。
- 原始报告与 `review.md` 未改写；本 ERRATA 是后续 t7 复核与 t5 最终文档的修订依据。
