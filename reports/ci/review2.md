# t7 复审报告（第二轮）：t6 修正与 F1–F4 关闭确认

- 任务：t7 — 复审 t6（ci）对 t4 findings 的修正，逐项确认 F1–F4 关闭
- 复核人：reviewer（未参与 t1–t3/t6 实现；t4 为同一复核人首轮结论）
- 复核时间：2026-12-15 22:16–22:30（UTC+8，本地 Windows；Python 3.12.10；Node v24.22.1；本机 Chrome；apksigner build-tools android-15）
- 复核前状态：t6 已在共享任务列表标记 completed（本人在 t6 完成前暂停，仅轮询文件哈希，未提前出结论）
- **verdict = pass**：F1–F4 全部关闭，独立复测未发现新引入的问题

复核对象（本轮重算哈希，与 t6 提交/ERRATA 表一致）：

| 文件 | 行 / 字节 | SHA-256 |
|---|---|---|
| `.github/workflows/zeekr-thirdlogin.yml` | 547 行 / 24,879 B | `b00c518942c31ebe8561ca34a83d07ddbaa6829775b87cf64b50857553b9c4e5` |
| `tools/patch_channel.py` | 739 行 / 29,021 B | `b3487b2ef7c1b0e3f1f48d0e4ba41607dd3878be5ec157101754300befcb9cb6` |
| `reports/ci/resolve-download.mjs` | 174 行 / 7,290 B | `68439b1b3e61bbf9e675f3d002308300d25ccd2d928c217cc9def33e30b2bd26` |
| `reports/ci/resolve-download-playwright.mjs` | 91 行 / 3,730 B | `9ba167436843b2f8830888f685a282a4e2e57a1a935ab916232657293e1f0aed` |
| `README.md`（新增） | 78 行 / 6,273 B | `2adbb1e93a25eb8d435425df29a4c908b722ff1ea02958283f99b784ba791a11` |
| `reports/ci/ERRATA.md`（新增） | 211 行 / 16,217 B | `da973e6e3a06a44201e9cf1eade5b0539585171d743a4a55f4ec97467bd8402c` |
| 原始报告（未改） | — | `download-discovery.md` `fc5be019…f2fb`、`patch-tool.md` `22f8a3ce…0916`、`ci-design.md` `1257c186…d0da`、`review.md`（t4）`cb629ec9…fb55`，均与 ERRATA 表逐字节一致 |

---

## 0. F1–F4 关闭矩阵

| 编号 | t4 问题 | 本轮独立复核方法 | 结论 |
|---|---|---|---|
| F1（medium） | `app_id` 未校验写入 `$GITHUB_OUTPUT`，可注入/覆盖 `url` | 代码走查 + 29 项白名单单测 + 11 例 mock 端到端 + 真实 API + Playwright 兜底 + workflow 静态核对 | **已关闭** |
| F2（low） | 验证失败退出码 1 与文档 EXIT=2 不符 | 代码走查 + stub apksigner 7 例独立矩阵 | **已关闭** |
| F3（low） | `if-no-files-found` 语义描述不准 | workflow 静态核对（12 steps、artifact_files 在 upload 前、5 文件逐个 `[ ! -s ]`）+ ERRATA 文档更正 | **已关闭** |
| F4（low） | 未钉官方证书可信锚点 | 提取 workflow 内嵌断言对真实产物跑正例 + 4 类负例（错锚点/畸形锚点/自签对/独立文本篡改） | **已关闭** |

---

## 1. F1 — resolve 输出白名单与 `GITHUB_OUTPUT` 注入防护

### 1.1 代码核对

`reports/ci/resolve-download.mjs`（174 行）：

- 三个白名单常量与导出：`APP_ID_RE=/^[0-9A-Za-z._-]{1,32}$/`、`VERSION_RE=/^[0-9]+(?:\.[0-9]+){1,3}(?:[._-][0-9A-Za-z]+)*$/`、`APK_URL_RE=/^https:\/\/zeekrlife-oss\.zeekrlife\.com\/[A-Za-z0-9._~/%+@=,!-]+\.apk$/`；三者字符类均不含 CR/LF，URL 收紧为官方 OSS 精确前缀、不带 query。
- `validateAppId`（仅 string 或非负安全整数；空/超 32/含换行/其他类型均抛 `ValidationError`）、`validateVersion`、`validateApkUrl` 在 `resolveOnce()` 返回前对 `id/appVersion/appDownloadUrl` 全部执行。
- `renderGithubOutput(name, value, pattern)` 先显式拒绝 `\r`/`\n` 再匹配 pattern；`writeGithubOutputs(out)` 先把三行**全部渲染完**再一次性 `appendFileSync`，任一处抛错则一个字节都不写。
- `main()`：`ValidationError` 立即 `break`（不重试），resolve 失败或写出被拒均 `process.exitCode=1`；成功才 `console.log(JSON.stringify(out))`。
- `resolve-download-playwright.mjs`：`normalizePayload()` 复用同一组 `validateAppId/validateVersion/validateApkUrl`，输出统一走 `writeGithubOutputs`；响应体路径要求 `code==='000000'`、`appType=2`、`appSource=1`；点击兜底路径的 URL 先过 `validateApkUrl`、版本从官方文件名提取、`id='unknown'`（在 `[0-9A-Za-z._-]{1,32}` 内）。
- 未改变取链机制：签名头仍每次现算 `SHA1(sort([SIGN_SECRET, nonce, ts]).join(''))`；新增 `ZEEKR_RESOLVE_TEST_ENDPOINT` 仅接受 `http://127.0.0.1:PORT/appVersion`，CI 不设置。

### 1.2 独立复测（本轮现场执行）

**A. 白名单单测（`review2-tmp/validator.mjs`，直接 import 模块导出）— 29 项全 PASS，FAILS=0**

- id 12 项：`'391'`、数字 `391`、32 字符（接受）；33 字符、空串、`391\nurl=https://evil.example/x.apk`、`391\r\nx`、`391\rx`、`1.5`、`-1`、`null`、`{a:1}`（拒绝）。
- version 5 项：`5.1.3`、`5.1.3-beta` 接受；`unknown`、`5.1.3\n`、空串拒绝。
- url 8 项：官方 URL 接受；`?x=1` query、`http://`、其他 zeekrlife 子域、父域仿冒 `zeekrlife-oss.zeekrlife.com.evil.example`、`.zip`、尾部换行拒绝；`/../app/` 通过（同为官方主机路径约束，不构成问题）。
- render 2 项：含换行拒绝、合法接受。
- write 2 项：恶意 id 时抛错且 `GITHUB_OUTPUT` **文件不存在**；正常输出恰 3 行（`apk_version=5.1.3` / `apk_url=…` / `app_id=391`，末尾一个换行）。

**B. mock `appVersion` 端到端（`review2-tmp/resolve_mock_tests.py`，本地 127.0.0.1 HTTP server + `ZEEKR_RESOLVE_TEST_ENDPOINT`）— 11 例全 PASS，FAILS=0**

| 用例 | 退出码 | GITHUB_OUTPUT | 请求次数 |
|---|---|---|---|
| normal / numeric_id | 0 | 3 行（version/url/app_id） | 1 |
| malicious_id_newline（`391\nurl=https://evil.example/x.apk`） | 1 | **不存在**，stdout 空 | 1（不重试） |
| malicious_id_crlf（`391\r\nskip=true`） | 1 | 不存在 | 1 |
| id_33 | 1 | 不存在 | 1 |
| bad_url_host（`evil.zeekrlife.com`） | 1 | 不存在 | 1 |
| bad_url_query（`?x=1`） | 1 | 不存在 | 1 |
| bad_url_zip（`.zip`） | 1 | 不存在 | 1 |
| bad_version（`5.1.3\n`） | 1 | 不存在 | 1 |
| bad_apptype（appType=1） | 1 | 不存在 | 1 |
| 未设置 GITHUB_OUTPUT | 0 | —（stdout JSON 正常） | 1 |

**C. 真实上游现场复测（无 Cookie / 无登录）**

- `node reports/ci/resolve-download.mjs` → EXIT 0；`{"id":"391","version":"5.1.3","appType":2,"appSource":1,"url":"https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk",…}`；`GITHUB_OUTPUT` 恰 3 行：`apk_version=5.1.3` / `apk_url=https://zeekrlife-oss.zeekrlife.com/…apk` / `app_id=391`。
- `node reports/ci/resolve-download-playwright.mjs`（Playwright 1.66.0 + 本机 Chrome，临时仓库根 `node_modules` junction 至 `out/pwtest/node_modules`，跑完删除）→ EXIT 0，4.1 s，同 URL/id，`GITHUB_OUTPUT` 同 3 行。

**D. workflow 对 resolve 输出的校验（`reports/ci/resolve-download.mjs` 的消费侧）**

`Validate resolved version, URL and app id`（step `resolved`）按顺序执行：

1. `[[ "$version$url$app_id" == *$'\n'* || … *$'\r'* ]]` → 失败即 `::error` + exit 1（在写入前拦截任何 CR/LF）；
2. URL 必须匹配 `^https://zeekrlife-oss\.zeekrlife\.com/[A-Za-z0-9._~/%+@=,!-]+\.apk$`；
3. `unknown` 版本从文件名恢复（sed 正则限定官方 OSS 前缀 + `…-v.<ver>-<digits>-<digits>.apk$`）；
4. version 正则 `^[0-9]+(\.[0-9]+){1,3}([._-][0-9A-Za-z]+)*$`；
5. `app_id` 必须匹配 `^[0-9A-Za-z._-]{1,32}$`（空值失败）；
6. 全部通过后 `printf 'version=%s\nurl=%s\napp_id=%s\n'` 写入（值已不含换行，保持三行输出契约）。

`meta` 步骤在调用 GitHub API / 拼 tag 前对 `VERSION/APK_URL/APP_ID` 再做一次 CR/LF + 三项白名单的防御性校验。静态核对：上述正则/检查文本全部存在于解析后的 `run` 中；等价规则实测——官方 URL 通过，换 `evil.` 子域 / 加 `?x=1` / 改 `http://` 拒绝；id `391`、32 字符通过，33 字符、含换行拒绝；`5.1.3` 版本通过；sed 等价规则能从官方文件名恢复 `5.1.3`。

**F1 结论：关闭。** 注入入口（未校验 `app_id` 直写 output、后续 `url=` 覆盖通道）已从 resolver 与 workflow 两侧同时消除；t4 演示的拆行 payload 现在在 resolver 内即被 `ValidationError` 拒绝（EXIT 1、零写入、无重试），即便绕过 resolver，validate/meta 的 CR/LF + 白名单也会拦截。ERRATA §1 的实现选择（保留三行输出而非 heredoc 多行语法）与 t7 任务描述的“heredoc 或不再输出 app_id”二选一相比虽属第三种写法，但安全属性等价且更严格（单行白名单 + 显式 CR/LF 拒绝 + 全量渲染后单次写入），并经上述实测验证，不构成 finding。

---

## 2. F4 — 官方签名证书可信锚点

### 2.1 代码核对

- `Patch Walle channel and verify signatures` step 的 `env` 固定 `OFFICIAL_CERT_SHA256: de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`（YAML 解析值核对一致）。
- 内嵌 Python（68 行，compile 通过）在独立 `apksigner verify --verbose --print-certs > work/apksigner-verify.txt` 之后：
  1. `re.fullmatch(r"[0-9a-f]{64}", expected_cert)` 校验锚点常量格式；
  2. `set(in_certs) == {expected}` 且 `set(out_certs) == {expected}`（不再只是 input==output）；
  3. 重新用正则 `Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F]{64})` 解析独立文本，集合也必须等于 `{expected}`；
  4. 任一失败 `SystemExit`，不写 `GITHUB_OUTPUT`，后续 artifact/release 不执行。
- 输出 `verify_summary=v2=true,v3=true,cert_same=true,cert_anchor=matched`；Release notes 与 Summary 同步更新；`README.md` 增加「证书锚点维护」流程（换签名时用 `apksigner --print-certs` 读新指纹并显式更新常量，禁止删除锚点检查）。

### 2.2 独立复测（真实 apksigner + 真实 5.1.3 官方包）

- 先用更新后的 `tools/patch_channel.py --verify --apksigner <android-15 apksigner.bat>` 重跑 `out/t1-evidence/apk-5.1.3.apk → third`：EXIT 0（18 s），输出 631,428,946 B、SHA-256 `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`（与 t2 基准一致）；in/out 均 `v1=false v2=true v3=true v3.1=false`、证书 `de29a434…c8b5b8`、`cert_same=True`。
- 独立 `apksigner verify --verbose --print-certs` 原始输出（由 subprocess 以字节捕获写 UTF-8，模拟 Ubuntu 上 shell 重定向）：`Verified using v1…false / v2…true / v3…true / v3.1…false / v4…false`，`Number of signers: 1`，`Signer #1 certificate SHA-256 digest: de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`（无冒号 64 hex，与 workflow 文本正则匹配）。
- 从 YAML 原样提取该 step 的内嵌 Python 到临时文件，以真实 `work/patch-result.json` + `work/apksigner-verify.txt` 运行（cwd 模拟仓库根）：

| 用例 | 结果 |
|---|---|
| 正例（锚点=`de29…b8b5b8`） | **rc=0**；`GITHUB_OUTPUT` 6 行：`sha256=97a6d992…de29` / `size=631428946` / `old_channel=zeekrlife` / `cert_sha256=de29…b8b5b8` / `apksigner_version=build-tools-android-15` / `verify_summary=v2=true,v3=true,cert_same=true,cert_anchor=matched` |
| 负例：锚点改为 `00…00` | rc=1，`official certificate anchor mismatch: expected=000… input=de29… output=de29…`，不写 GITHUB_OUTPUT |
| 负例：自签对（patch JSON 的 input/output 证书都改成 `ab…ab`，即 input==output 但非官方） | rc=1，锚点不匹配拒绝，不写 GITHUB_OUTPUT（证明不再只靠 input==output） |
| 负例：锚点畸形（`not-a-sha`） | rc=1，`OFFICIAL_CERT_SHA256 anchor must be 64 lowercase hex chars`，不写 GITHUB_OUTPUT |
| 负例：仅篡改独立 `apksigner-verify.txt`（JSON 仍正确） | rc=1，`standalone apksigner certificate anchor mismatch: … got=abab…`，不写 GITHUB_OUTPUT |

**F4 结论：关闭。**

---

## 3. F2 — `patch_channel.py` 退出码统一（改为 EXIT=2）

### 3.1 代码核对

- 新增 `class VerificationError(PatchError)`（第 60 行）；`check_verification()` 四类失败（输入验签失败、输出验签失败、证书不一致、输出缺 v2/v3）全部改抛 `VerificationError`（:414/:416/:418/:420/:426）；`_run_apksigner()` 把 `OSError`/`subprocess.SubprocessError`（含超时）包装为 `VerificationError`（:381-382）；`main()` 判定 `isinstance(exc, VerificationError) or "apksigner" in str(exc)` → EXIT 2（:732），其余 `PatchError` 仍 EXIT 1。
- 结构/字节写盘逻辑未变（实跑 5.1.3 仍得同一基准 `97a6d992…de29` 即为佐证）；非原地失败仍删除已写输出。
- 文档契约（`patch-tool.md:77`、`ci-design.md:186/:389` 的 EXIT=2 描述）现在与实现一致，无需改原文。

### 3.2 独立复测（stub apksigner 7 例，`review2-tmp/exitcodes.py`）— 全 PASS，FAILS=0

| 用例 | 实际 EXIT | 输出文件 |
|---|---|---|
| 全部通过（v2/v3=true、cert 一致） | **0** | 保留 |
| 输入/输出证书不一致 | **2**（t4 时为 1） | 已删除 |
| 输出 `v2=false` | **2**（t4 时为 1） | 已删除 |
| `--expect-sha256` 不匹配 | **1** | 不生成 |
| 找不到 apksigner | **2** | 不生成 |
| apksigner 进程 rc=1（输入验签失败） | **2** | 已删除 |
| 缺 Walle pair（结构错误） | **1** | 不生成 |

**F2 结论：关闭。** 退出码现与文档/README 契约（0 成功 / 1 结构参数 / 2 apksigner 相关）一致。

---

## 4. F3 — Artifact 单文件完整性检查与文档更正

### 4.1 代码核对（workflow 12 steps，YAML 解析成功）

- 新增第 9 步 `Validate artifact inputs`（`id: artifact_files`，条件 `success() && steps.meta.outputs.skip != 'true'`），位于 `Prepare release notes`（idx 7）之后、`Upload workflow artifact`（idx 9）之前（idx 8 < 9 已由解析确认）。
- 其 `run` 对 `work/${ASSET_NAME}`、`work/SHA256SUMS.txt`、`work/patch-result.json`、`work/apksigner-verify.txt`、`work/release-notes.md` 逐个执行 `[ ! -s "$file" ]`，缺失或 0 字节即 `::error` + `exit 1`；`set -euo pipefail` 下 `stat -c '%s %n'` 逐个打印大小。文件清单与 `upload` step 的 5 条 `path` 完全一致（已逐项比对）。
- `Print run summary` 增加 `artifact files | ${ARTIFACT_FILES_OUTCOME:-not-run}` 行；`steps.artifact_files.outcome` 已接入 env。
- `ERRATA.md` §4.2 把 `ci-design.md:254` 的原句更正为 upload-artifact v7 真实语义（仅“零文件匹配”触发 `if-no-files-found: error`；单文件完整性由新增 step 保证），与 v7 README 一致。

### 4.2 说明

- 本地无 bash（WSL 无发行版），该 step 未 `bash -n`；逻辑为最朴素的 `for/[ ! -s ]/exit`，静态审阅无语法风险。t6 证据 `t6-workflow-static.txt` 亦记录 12 steps / 两段内嵌 Python compile 通过，本轮已独立复算一致。
- 补充观察（非 finding）：上传前检查只验证存在且非空，不校验文件类型/哈希；但 5 个文件均由前序步骤生成（patch 断言已锁 SHA/大小/channel/锚点），风险可忽略。

**F3 结论：关闭。**

---

## 5. 回归与一致性检查（本轮独立执行）

1. **补丁字节正确性**：更新后的 `tools/patch_channel.py` 在真实 5.1.3 官方包上复跑 `→ third`，输出 `631,428,946 B`、`97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`（= t2/t6 基准，= out/channel-third 基准），`delta=-4`，`old_channel=zeekrlife`；apksigner 双次验签 v2/v3=true、cert 一致；**未重签/证书未变**。
2. **workflow 静态**：PyYAML 解析成功；12 steps；`on`（cron `17 1 * * *` + `workflow_dispatch.channel` 默认 third）、`permissions: contents: write`、`concurrency`、顶层 `env.CHANNEL` 回退逻辑未变；download/patch/notes/artifact_files/upload/release 六步均为 `success() && steps.meta.outputs.skip != 'true'`，summary 为 `always()`；两段内嵌 Python（patch 68 行、release notes 27 行）`compile()` 通过；`[[ =~ ]]` 正则与 CR/LF 检查文本存在于解析后的 `run` 中（等价的 Python 规则测试结果见 §1.2D）。
3. **哈希/口径一致性**：ERRATA §0 表中的 7 个交付物哈希与本轮复算逐一相等；四份原始报告（含 t4 `review.md`）逐字节未改；`README.md` 的锚点常量、URL/输出防护描述、退出码契约、12-step 说明与 workflow/ERRATA 一致；t6 证据文件（`t6-resolve-normal.json`、`t6-resolve-malicious-id.json`、`t6-validator-cases.txt`、`t6-patch-exitcodes.txt`、`t6-real-patch-anchor.json`、`t6-workflow-static.txt`）内容与本轮独立结果相互印证，无矛盾。
4. **未发现新引入问题**：`resolve-download.mjs` 生产 endpoint 默认值未变、签名头逻辑未变；`resolve-download-playwright.mjs` 新增导出复用未破坏原拦截/点击兜底路径（真实页面实测通过）；`patch_channel.py` 仅增加异常类型与捕获，不改结构解析与写盘。

---

## 6. 残余限制（不影响 pass）

1. **Action tag→commit 绑定**：GitHub 匿名 REST API 仍受限（HTTP 403，60 次/小时），本轮未再核；tag 存在性、`action.yml` 输入名与 `node24` 运行时已在 t4 经 jsDelivr 确认。`README.md` 已写入首次推送前用认证 `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha` 复核 4 条期望 SHA 的步骤；首次推送时照此执行即可。
2. **未云端实跑**：本地无 GitHub 仓库/runner，仍未实际创建 Artifact/Release；首次实跑预期 `v5.1.3-third` / `97a6d992…de29`（与本地复跑一致），建议首次以 `workflow_dispatch` 触发并核对 Step Summary 的 `cert_anchor=matched` 与 `artifact files=success`。
3. **shell 未做 `bash -n`**：本机无 bash；workflow 的 shell 逻辑以逐段人工审阅 + YAML 解析 + 内嵌 Python compile + 等价规则实测覆盖。
4. **URL 白名单收紧的维护含义**：现在仅接受 `https://zeekrlife-oss.zeekrlife.com/…apk`（不接受 query）；若上游改为签名 URL 或换子域，直连与 Playwright 兜底都会因 `validateApkUrl` 拒绝而使 job 失败（ERRATA §6.2 已声明）。这是有意的收紧，届时更新 `APK_URL_RE`、validate/meta 正则与 ERRATA。
5. **既有限制不变**：`patch_channel.py` 原地模式校验失败不回滚（workflow 不使用）；只支持 ZIP32 APK；不生成 v4 `.idsig`；真机安装未在本轮重复（签名未变由 apksigner v2/v3 + 官方证书锚点 + 字节级基准共同保证）。
6. **本地重定向编码提示（非 workflow 缺陷）**：本轮在 Windows 上复现 workflow 的组装时，PowerShell `>` 重定向产生过 UTF-16 的 `apksigner-verify.txt`，导致内嵌断言一度失败；改用 subprocess 以原始字节写入（等价 Linux `>` 的 UTF-8）后正例通过、负例按预期拒绝。CI 在 Ubuntu bash 下为原始字节，无此问题。

---

## 7. 复核产物与清理

- 新增交付：仅本报告 `reports/ci/review2.md`。
- 复核临时目录 `review2-tmp/`（含 validator.mjs、resolve_mock_tests.py、exitcodes.py、stub apksigner、anchor 断言脚本与真实 5.1.3 补丁产物/验签文本）与仓库根临时 `node_modules` junction 均已删除。
- 未修改 t6 任何交付物；复核前后哈希一致（见头部表格）。
- 复现命令（本地）：
  ```powershell
  node review2-tmp/validator.mjs                    # 需先重建临时脚本；已删除，步骤见 §1.2
  node reports/ci/resolve-download.mjs              # 真实 API，EXIT 0 + 三行 GITHUB_OUTPUT
  python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o <out>.apk --channel third --verify --apksigner <build-tools/android-15/apksigner> --json
  # 期望 output_sha256=97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29
  ```
