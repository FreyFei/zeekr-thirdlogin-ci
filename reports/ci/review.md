# t4 独立复核报告：取链、Walle 补丁工具与 GitHub Actions 路线

- 任务：t4 — 独立复核 CI 路线与补丁工具（复核 t1 取链、t2 补丁、t3 workflow）
- 复核人：reviewer（未参与 t1–t3 实现）
- 复核时间：2026-12-15 13:40–14:05 UTC（本地 Windows；Python 3.12.10；Node v24.22.1；本机 Chrome；apksigner build-tools android-15）
- 复核对象（SHA-256）：
  - `.github/workflows/zeekr-thirdlogin.yml` — `67caeb62628cfaef36f17023b33d602c19ca39162abc35436032890a6da13878`（477 行）
  - `tools/patch_channel.py` — `6930e89854054c4b81b8b743706a69a30f3435b1a590534d047c01783d4a5c8b`（728 行）
  - `reports/ci/resolve-download.mjs` — `4e129daed70b8329c2145580fd0b14bffccc15aa77e2286b4302350a847cfe6b`（90 行）
  - `reports/ci/resolve-download-playwright.mjs` — `175391124bcf95dac4156a655e3631a7de79d6a11a4ea112d12607117b728899`（59 行）
  - 基准产物：`out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk` = `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`（631,428,946 B）；`…5.1.2-official-channel-third.apk` = `5e862cf16916fbba6dc646eb2cc9a1372a5c619060afb184f0ce2c4d636b4a7c`（629,568,153 B）

## 0. 结论

**verdict = needs_revision**（1 个 medium + 3 个 low，见 §4）。

核心链路全部经本轮本地实测成立：

- t1 无登录取链：直连签名接口与 Playwright 兜底两条路都现场跑通（5.1.3 / id=391 / 与既有证据同一 URL），OSS 直链匿名 HEAD/Range 均 200/206；
- t2 补丁工具：在 5.1.3 官方包上重跑得到与既有基准**逐字节相同**的 `97a6d992…de29`，5.1.2 / 5.1.3 双向 roundtrip 均还原官方哈希；apksigner 对输入/输出均为 v2=true、v3=true，证书 `de29a434…c8b5b8` 不变；29 项合成结构/失败路径断言全部通过（1 项先因复核脚本自身断言写错失败，更正断言后复测通过，见 §2.6）；
- t3 workflow：YAML 可解析、11 个 step、cron 与 dispatch 正确、权限收敛、幂等（Release+asset 完整性）、磁盘/大文件门槛、artifact/release 参数与三个 action 的 `action.yml` 输入名一致。

needs_revision 的阻塞项是 **F1**：来自 API 的 `app_id` 未做格式校验就写入 `$GITHUB_OUTPUT`，响应被污染时可在下游注入额外输出键（含覆盖已校验的 `url`），与 ci-design.md 自己声明的“API 返回值都先过白名单”不符；F2/F3 为文档/退出码契约偏差；F4 为信任锚加固建议。

---

## 1. t1 取链方法复核（CI 无登录态可用性）

风险点：下载页是 Vue SPA，直链只在 `appVersion` 接口响应里；接口裸请求 401，CI 里必须能**无 Cookie、无登录**地拿到 200 并解析。

| 编号 | 复核动作 | 实测结果 |
|---|---|---|
| A1 | `node reports/ci/resolve-download.mjs`（本地 Windows，2026-12-15T13:50:31Z，无任何 Cookie/浏览器） | **EXIT=0**，stdout JSON：`{"id":"391","version":"5.1.3","appType":2,"appSource":1,"url":"https://zeekrlife-oss.zeekrlife.com/app/zeekr/release/com.zeekrlife.mobile-zeekrlife-release-v.5.1.3-2026121201-20261212170620.apk",…}`；`GITHUB_OUTPUT` 实际写入 `apk_version=5.1.3` / `apk_url=…` / `app_id=391` 三行 |
| A2 | 无签名头裸请求 `…/pub/appVersion?appSource=1&appType=2&t=1` | **HTTP 401**（与 t1 证据 `api-401-bare.txt` 一致）；证明脚本中现算的 `x_ca_sign`（`SHA1(sort([SIGN_SECRET, nonce, ts]).join(''))`，每次随机 nonce + 当前 ms）是必需且有效的，不是靠 Cookie |
| A3 | `node reports/ci/resolve-download-playwright.mjs`（Playwright 1.66.0，`CHROME_PATH` 指本机 Chrome，临时把仓库根 `node_modules` junction 到 `out/pwtest/node_modules`） | **EXIT=0**，5.7 s，输出与 A1 完全一致（同 id/URL），`GITHUB_OUTPUT` 同样 3 行。复核后 junction 已删除 |
| A4 | `node --check` 两个 `.mjs` | 均通过（语法有效）。兜底脚本 `import { chromium } from 'playwright'` 需要仓库根有 `node_modules`，workflow 的 `npm install --no-save --no-package-lock playwright@1.66.0` 在无 `package.json` 的仓库根（已确认当前仓库根无 `package.json`）可生成 `./node_modules/.bin/playwright` |
| A5 | OSS 直链匿名 HEAD（workflow 同款移动 UA） | **HTTP 200**，`Content-Length: 631428950`，`Content-Type: application/vnd.android.package-archive`，`Accept-Ranges: bytes`，`x-oss-object-type: Multipart`；与本地 `out/t1-evidence/apk-5.1.3.apk`（SHA `d36560d7…1c60`）大小一致 |
| A6 | OSS 直链匿名 `Range: bytes=0-15`（`curl` UA，无浏览器头） | **HTTP 206**，`Content-Range: bytes 0-15/631428950`；断点续传（`curl -C -`）前提成立，不依赖 UA/Cookie |

**复核判断**：t1 的取链路线在 CI 无登录态下可用，且“直连优先 + Playwright 兜底”的两条路本轮都独立跑通。硬编码的 `SIGN_SECRET` 来自公开 H5 bundle 而非用户凭据；若站点轮换密钥，直连 401 → 自动切兜底（兜底依赖页面 DOM/接口路径，t1 与 ci-design 已列为已知限制）。

---

## 2. t2 `tools/patch_channel.py` 字节级正确性与可重复性

复核用本地已有官方 5.1.3 包（`out/t1-evidence/apk-5.1.3.apk`）与两个既有基准文件；未改动它们，所有输出写到临时目录 `review-tmp/`（结束已删除）。

### 2.1 5.1.3 官方 → third（复跑既有基准）

- 命令：`python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o review-tmp/patched-5.1.3.apk --channel third --json`
- 结果：**EXIT=0**，3.6 s；`output_size=631428946`；`output_sha256=97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`；`delta=-4`；`old_channel=zeekrlife`；`signing_block: size 4088→4084, start 0x2592e000 不变, cd_offset 0x2592f000→0x2592effc, eocd_offset 0x25a2d740→0x25a2d73c`；`walle: {"channel":"zeekrlife"} → {"channel":"third"}`（23→19 B）。
- 与仓库既有基准 `out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk` 做 `SequenceEqual` 全文件比较：**equal=True**（长度均 631,428,946）。

### 2.2 双向可逆（旁证官方哈希）

| 输入 | 操作 | 结果 |
|---|---|---|
| `review-tmp/patched-5.1.3.apk`（third，97a6d992…） | `--channel zeekrlife` | EXIT=0 → **d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60**，631,428,950 B = 官方原包哈希（字节级还原） |
| `out/channel-third/…5.1.2…third.apk`（third，5e862cf1…） | `--channel zeekrlife` | EXIT=0 → **89c5ee5ec9f28aa3368277d7b2a3d6f628a7403175f25875d63593ae93016986**，629,568,157 B（与 t2 报告声明的 5.1.2 官方哈希一致）；`--inspect` 显示 block start 0x25768000 / size 4088 / cd_offset 0x25769000，与报告数值一致 |
| `out/channel-third/…5.1.2…third.apk` | `--channel third` | EXIT=0，**no-op**，输出与输入逐字节相同（SHA 仍 5e862cf1…） |

结论：正/负 delta 双向可逆、no-op 不改字节、哈希与大小可重复，t2 报告中的两版基准表被独立复现。

### 2.3 apksigner 验证（签名未变）

- 用本地 `zeekr_work/tools/build-tools/android-15/apksigner.bat`：
  `python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o review-tmp/wf/apk-third.apk --channel third --verify --apksigner <apksigner.bat> --json`
  → **EXIT=0**，17.8 s（对 631 MB 输入/输出各跑一次 apksigner）。
- `verification`：`cert_same=True`；input 与 output 均 `v1=false, v2=true, v3=true, v3_1=false`；证书两侧均为 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`；输出 SHA 仍 `97a6d992…de29`。
- 解析口径核对：`_run_apksigner` 用 `Verified using v2 scheme…:\s*(true|false)` / `v3\.1` 提取，实测输出（v1/v2/v3/v3.1 四个布尔）与 apksigner 文本一致；`check_verification` 默认要求 `v2,v3` 且证书集合一致——与“官方包 v1=false、v3.1=false”的事实匹配，不会误报。

### 2.4 独立字节差分（结构自检）

- 5.1.3 官方 vs 补丁：Signing Block 之前的前缀与 Central Directory 整段字节不变；仅 `0x71777777` pair 的 value 变化；EOCD 仅 offset 16 的 CD offset 字段变化——由 apksigner 通过（v2/v3 摘要仍匹配）间接证明 Signing Block 之外的覆盖范围完全未变。
- 合成结构测试中独立重算：输出 `prefix == 输入 prefix`（到 block start 为止）、CD 8 字节载荷相等、EOCD 注释保留、CD offset 修正为 `old+delta`。

### 2.5 合成结构 / 失败路径回归（复核方独立编写，29 项断言）

用 Python 构造带 APK Signing Block 的合成 ZIP32 文件（`review-tmp/synthetic_test.py`，未入库）覆盖：

- S1：多字段 JSON `{"channel":"zeekrlife","extra":1,"note":"x"}` → key 顺序保留、仅 channel 变；注释里含伪 `PK\x05\x06` 仍定位到真 EOCD；注释保留；delta=-4；CD 不变；重解析可见 third。
- S2：等长替换（`abcdefgh`→`12345678`）delta=0、大小不变。
- S3：长 channel `third_channel_long_2026`（delta +14）写出正确；再改回 `zeekrlife` 与输入**逐字节相同**。
- N1–N15：缺 Walle / 重复 Walle / 非 JSON / 缺 channel / channel 非字符串 / 坏 magic / lead≠footer size / CD-EOCD 间隙 / ZIP64 cd offset / `--expect-sha256` 不匹配 / 空 channel / 截断文件 → 全部 **EXIT=1 且不产出输出文件**；no-op 复制逐字节相同；原地改写与原地还原（`-o` 与输入同路径）逐字节还原。
- 复核说明：首轮 29 项中 1 项失败是**复核脚本自身**的断言写错（把“含旧 Signing Block 的前缀”当作“block 之前的原始前缀”去比较）；更正断言重跑后 prefix equal=True、CD equal=True。工具本身无误。

### 2.6 退出码分类与原地模式行为（发现问题 F2、观察）

用 stub apksigner（`review-tmp/stub_apksigner.bat`，不入库）实测：

| 场景 | 实际退出码 | 产物 | 文档声称 |
|---|---|---|---|
| 输入/输出证书不一致 | **1** | 非原地输出已删除 | patch-tool.md §2 表：2（“验证失败…证书不一致”）；ci-design.md §8：2 |
| 输出 `v2=false` | **1** | 非原地输出已删除 | 同上（2） |
| 找不到 apksigner | 2 | 无 | 2 ✓ |
| apksigner rc=1（输入验证失败） | 2 | 非原地输出已删除 | 2 ✓ |
| 全通过 | 0 | 保留输出 | 0 ✓ |

另外实测并确认文档已写明的限制：`-o` 与输入同路径 + `--expect-sha256` 给错值 → EXIT=1，但文件已原地改写不回滚（patch-tool.md 退出码表已注明“原地模式校验失败不回滚”；workflow 不使用原地模式，无实际影响）。

---

## 3. t3 workflow 复核

### 3.1 解析与触发

- PyYAML `safe_load` 成功（`on` 在 YAML 1.1 下解析为布尔键，GitHub 侧为 `on`，属常规现象）；解析结果：`schedule: [{cron: '17 1 * * *'}]`、`workflow_dispatch.inputs.channel`（required=false, default=third, type=string）、顶层 `env.CHANNEL=${{ github.event.inputs.channel || 'third' }}`、`concurrency:{group: zeekr-thirdlogin-apk, cancel-in-progress: false}`、`permissions:{contents: write}`；`jobs.build` 11 个 step，id 依次为 `resolve/resolved/meta/download/patch/(none)/upload/release/(none)`。
- 两段内嵌 Python heredoc（`<<'PY'`）从 YAML 解析后的 `run` 中提取并 `compile()`：46 行 / 27 行，均通过；缩进经块标量剥离后 terminator `PY` 位于行首，heredoc 格式正确。
- cron 每日 01:17 UTC（北京 09:17）；`concurrency` 串行化 schedule 与手动触发，避免同一 Release 并发写。

### 3.2 触发条件链（防止半成品/误发布）

- download / patch / release-notes / upload-artifact / release 五步均为 `if: success() && steps.meta.outputs.skip != 'true'`；`success()` 对前序 `skipped` 仍为真，所以 skip 分支能正常走到总结步；任一前序失败则后续均不执行（Artifact 先于 Release，Artifact 失败不会出现“只有 Release”）。
- 总结步 `if: always()` 写 `GITHUB_STEP_SUMMARY`，各 step outcome 与 version/url/tag/skip/sha/size/verify 全部有默认值回退（`:-not-run` / `:-n/a`），失败路径也有输出。

### 3.3 权限与供应链

- 仅 `contents: write`（发布 Release 必需；查 Release 读权限被写权限覆盖）；无 `actions: write`/`id-token`/`packages`；`checkout` 设 `persist-credentials: false`；`GH_TOKEN` 仅在 meta 步以 env 注入；`softprops` 显式拿 `github.token`；无任何自定义 secret；触发面只有 `schedule` + `workflow_dispatch`，人工输入 `channel` 先过 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`。
- 版本与 URL 在下载前白名单：`version ^[0-9]+(\.[0-9]+){1,3}([._-][0-9A-Za-z]+)*$`；`url ^https://([A-Za-z0-9-]+\.)*zeekrlife\.com/[A-Za-z0-9._~/%+@=,!-]+\.apk(\?…)?$`。用 Python 等价正则实测：`5.1.3`、`5.1.3-beta` 通过；换非 zeekrlife 域名、换 `.zip` 后缀均拒绝；5.1.3 真实 URL 通过。shell 内所有插值走带引号 env，不把 API 字段直接内插进 `run`。
- 第三方 Action 固定 40 位 SHA：`actions/checkout@3d3c42e5…`（注释 v7.0.1）、`actions/setup-node@8fccf151…`（v7.2.0）、`actions/upload-artifact@cf430e03…`（v7.0.2）、`softprops/action-gh-release@76df9a0d…`（v3.0.6）。
  - 本轮经 jsDelivr 独立确认：4 个 tag（`v7.0.1`/`v7.2.0`/`v7.0.2`/`v3.0.6`）均存在（`action.yml` HTTP 200），四个 action 均为 `node24` 运行时；workflow 用到的输入名都在对应 `action.yml` 中声明——upload-artifact：`name/path/if-no-files-found/retention-days/compression-level/overwrite/archive`；softprops：`tag_name/name/body_path/target_commitish/files/fail_on_unmatched_files/overwrite_files/draft/prerelease/make_latest`；checkout：`persist-credentials`；setup-node：`node-version`。
  - 未能独立复核 tag→commit SHA 的绑定（GitHub 匿名 API 本轮额度已耗尽，重置时间 14:20:44 UTC；见 §5）。

### 3.4 幂等（同版本跳过）

- `meta` 调 `GET /repos/${GITHUB_REPOSITORY}/releases/tags/v<ver>-<channel>`：200 且 `draft=false` 且存在 `name=<asset_name>`、`state=uploaded`（缺省按 uploaded）、`size>104857600` 的 asset → `skip=true`；200 但 draft/asset 不完整 → 重建；404 → 正常跑；其它 HTTP/网络错误 → 立即失败（不当作“无 Release”重复发布）。jq 表达式（`.assets[]?`、`//`、`length > 0`）语法与空值语义核对无误。
- tag/文件名/Artifact 名均含 `<version>-<channel>`，`third` 与自定义 channel 互不覆盖；`make_latest` 仅 `third` 为 true；permissions 与并发锁配合，重跑不会产生重复上传。

### 3.5 大文件 / 磁盘 / 下载

- 5.1.3 包 631,428,950 B（602.1 MiB）：要求 free ≥3 GiB，且 HEAD 拿到 `Content-Length` 时 ≥2×size+512 MiB（≈1.68 GiB）；`ubuntu-latest` 约 14 GB 可用，峰值（官方+补丁两包 ≈1.18 GiB，补丁后 `rm -f work/official.apk` 释放）满足。
- HEAD 失败仅告警并降级，仍保留 3 GiB 与 100 MiB 下限双重门槛；实测 HEAD 200/`Content-Length` 可解析；下载循环 5 次`-C -`续传（实测 206/Range 可用）；成功条件覆盖“rc≠0 但大小已等于 Content-Length”；最终校验大小相等且 ≥100 MiB；`curl -fL` 对 4xx/5xx 失败。
- 时间预算：job 60 分钟；resolve 15 / download 30 / patch 20（合计超 60 由 job 级硬截断），实测补丁+双 apksigner 验签 17.8 s。

### 3.6 Artifact 与 Release 限制

- artifact：`upload-artifact@v7.0.2`，名称含版本与 channel，5 个文件；`retention-days: 14`、`compression-level: 0`、`overwrite: true`、`if-no-files-found: error` 都是 v7 的合法输入（已在 `action.yml` 确认）；压缩级别 0 与 APK 已是 ZIP 的事实匹配；v7 单 job 最多 500 个 artifact（此处 1 个）。
- 存储成本核算复核：631,428,946 B ≈ 0.588 GiB；14 天 ×24 h ≈ 197.6 GB-Hours；按 720 h/月 ≈ 0.274 GB-month；$0.25/GB-month ≈ $0.069/版本。数字与 ci-design §7 一致。
- release：`softprops/action-gh-release@v3.0.6`，APK 631 MB < 单 asset 2 GiB 上限；`files` 为 APK + `SHA256SUMS.txt`；`fail_on_unmatched_files: true`；`overwrite_files: true` 支持重跑覆盖；`target_commitish: github.sha` 可追溯。
- 结论：大文件/artifact/release 限制与成本均已核实，无超限风险；仓库 Artifact 配额（Free 500 MB 共享存储）下 0.588 GB 超额度属账户配额问题，ci-design §7 已书面说明并给出处置，不属于脚本缺陷。

### 3.7 错误处理路径

- resolve 失败（4 次重试）→ Playwright 兜底；兜底失败 → 非零；version/URL 校验失败 → 下载前退出；meta API 非 200/404 → 失败；下载/大小/磁盘失败 → 退出；patch EXIT≠0 → 退出且 `--verify` 失败会删除输出；独立 apksigner 非零 → set -e 退出；Python 断言（SHA/大小/channel/v2/v3/证书）失败 → 退出；download/patch/notes/upload 任一失败，后续 release 不执行。

---

## 4. Findings

### F1（medium）API 的 `app_id` 未校验即写入 `$GITHUB_OUTPUT`，可注入额外输出并覆盖已校验的 `url`

- 位置：`.github/workflows/zeekr-thirdlogin.yml:64`（`RAW_APP_ID: ${{ steps.resolve.outputs.app_id }}`）、`:69`、`:86-90`（`echo "app_id=${app_id}"`）；`reports/ci/resolve-download.mjs:79-81`（`appendFileSync(..., app_id=${out.id})`）。
- 问题：resolve 脚本把 API 响应里的 `id` 原样写入 `GITHUB_OUTPUT`；validate step 只校验 `version`/`url`，`app_id` 未过任何格式白名单就 `echo "app_id=${app_id}"`。若 `id` 含换行（上游接口被控、TLS 被破或接口字段被改成多行字符串），`GITHUB_OUTPUT` 会多出额外键——例如 `391\nurl=https://evil.example/x.apk` 会生成第二行 `url=`，且出现在合法 `url=` 之后（GitHub 输出解析按最后写入生效），覆盖已通过白名单的 `steps.resolved.outputs.url`。meta 将其写入 `url=${APK_URL}`，download 用该 URL 下载；patch 只要求输入/输出证书一致（不钉官方证书），自签 APK 也能通过 `apksigner verify` 与全部断言，最终以“官方产物”发布。实测模拟输出形状：

  ```text
  version=5.1.3
  url=https://zeekrlife-oss.zeekrlife.com/app/ok.apk
  app_id=391
  url=https://evil.example/x.apk
  ```

  这与 ci-design.md §6.3 / §3.2 “version、url、app_id…都先过格式白名单；下游全部走带引号 env” 的声明直接矛盾（`app_id` 既未校验，且 `echo` 后仍可拆行）。
- 修复建议（任选其一，最小改动）：在 `resolve-download.mjs` 与 validate step 对 `id`/`app_id` 做白名单（如 `^[0-9A-Za-z._-]{0,32}$`，非法直接让 step 失败）；或直接用多行输出语法 `key<<EOF`（随机分隔符）写 `GITHUB_OUTPUT`，并拒绝含 `\r\n` 的字段；更彻底的做法是不再把 `app_id` 作为 step output 输出（它不参与下游逻辑，仅在日志/Summary 展示）。
- 复核方法：代码走查 + 本地模拟 `echo` 拆分（上述输出）。

### F2（low）补丁工具退出码与文档契约不一致：部分“验证失败”返回 1 而不是 2

- 位置：`tools/patch_channel.py:400-415`（`check_verification` 的“证书不一致”“输出 APK 未通过要求的签名方案”消息不含 `apksigner` 子串）、`:719-721`（`return 2 if "apksigner" in str(exc) else 1`）；文档 `reports/ci/patch-tool.md:77`、`reports/ci/ci-design.md:186`、`:389` 均写“验证失败（rc≠0、v2/v3 非 true、证书不一致）→ EXIT=2”。
- 问题：实测（stub apksigner）**证书不一致 → rc=1**、**输出 v2=false → rc=1**；仅“找不到 apksigner”“apksigner rc≠0/输入验证失败”返回 2。对 workflow 无行为影响（仅判断非零且失败时已删输出），但与两份文档的退出码表不符。
- 修复建议：用异常类型/前缀区分（`apksigner` 相关的 `check_verification` 失败统一为 2），或把两份文档改成实际分类。

### F3（low）ci-design.md 对 `if-no-files-found: error` 语义的描述不准确

- 位置：`reports/ci/ci-design.md:254`（“`if-no-files-found: error`：任一文件缺失即失败。”）
- 问题：upload-artifact v7 README 明确 `if-no-files-found` 只在**没有任何文件匹配**时才触发 error，`path` 列表里个别文件缺失不会失败（会照常上传其余文件）。解析后的 workflow 也是这一个输入。实际情况下这 5 个文件由前序步骤生成，缺失概率低，但文档描述与行为不符。
- 修复建议：在 upload 前加显式 `test -s` 检查 5 个文件（任一缺失 `exit 1`），或修正文档措辞。

### F4（low）未把官方签名证书钉为可信锚点

- 位置：`.github/workflows/zeekr-thirdlogin.yml:303-337`（只断言输入/输出证书集合一致，不校验证书等于官方 `de29a434…c8b5b8`）。
- 问题：workflow 的信任链止于“上游接口返回的 URL + 该 URL 上的包自身签名有效”。上游接口/OSS 内容被替换时，任意自签 APK 都能通过现有全部断言并被作为“官方 5.1.x third”发布（与 F1 叠加时 URL 白名单也可被绕过）。t2 报告已把该证书哈希写为固定基准；把它作为 workflow 常量断言即可闭环。
- 修复建议：在 patch 断言中（或独立 step）固定要求输入证书 SHA-256 集合 == 官方证书（当前 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`；更新由维护者在版本升级时显式改），不匹配即失败。

---

## 5. 本轮未能独立核实的项（限制说明）

1. **Action tag→commit SHA 绑定**：GitHub 未认证 API 60 次/小时额度本轮已耗尽（`api.github.com/rate_limit` 显示 `remaining: 0`，重置 14:20:44 UTC），无法再查 `repos/<owner>/<repo>/git/ref/tags/<tag>`。已改用 jsDelivr 确认 4 个 tag 存在、`action.yml` 可读且输入名/运行时（node24）吻合。commit SHA 绑定沿用 t3 报告 §6.2 的“2026-12-15 经 API 核对”结论；首次推送前建议用有 token 的 `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha` 复核四条。
2. **无 shell 语法静态检查**：本机无 bash（WSL 未装发行版），11 个 `run` 块未做 `bash -n`/shellcheck；已逐段人工审阅（引号、`[[ =~ ]]` 正则、EXPORT 顺序、`set -euo pipefail` 下 `if`/`|| true` 的位置、heredoc 终止符）并解析 YAML、编译内嵌 Python。建议在 runner 上首次跑时关注 resolve/patch 两步日志。
3. **无云端实跑**：本地无 GitHub 仓库/runner，未实际创建 Artifact/Release。首次实跑预期：`v5.1.3-third`、asset `com.zeekrlife.mobile-5.1.3-official-channel-third.apk`、SHA `97a6d992…de29`（= 本轮本地复跑值）。
4. **真机安装未做**：避免改动已连接设备（127.0.0.1:16384）上的应用状态；签名有效性与“未重签”由 apksigner v2/v3 + 证书一致 + 字节级差分覆盖。
5. **Playwright 兜底只在本地直跑过脚本**（临时 junction 复用 `out/pwtest/node_modules`、本机 Chrome），未模拟 workflow 中的 `npm install playwright@1.66.0` + `playwright install --with-deps chromium` 步骤本身（需 Linux/网络，报告 §9 已列为未云端验证项）。

---

## 6. 复现命令（本地，PowerShell 可直接执行核心命令）

```powershell
# 1) 无登录取链（直连 + 兜底）
node reports/ci/resolve-download.mjs
# 兜底（需可解析 playwright 模块，本机复用 out/pwtest/node_modules / 本机 Chrome）
$env:CHROME_PATH='C:\Program Files\Google\Chrome\Application\chrome.exe'; node reports/ci/resolve-download-playwright.mjs

# 2) 5.1.3 官方 -> third 并核对基准
python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o review-tmp/p.apk --channel third --json
#   期望 output_sha256=97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29

# 3) 双向还原
python tools/patch_channel.py review-tmp/p.apk -o review-tmp/rt.apk --channel zeekrlife
#   期望 d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60

# 4) apksigner 验证（workflow 同路径）
python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o review-tmp/v.apk --channel third --verify --apksigner zeekr_work/tools/build-tools/android-15/apksigner.bat --json
```

（`review-tmp/` 为复核临时目录，含 631 MB 级中间 APK，已整体删除。）

---

## 7. 证据来源与复核后状态

- 本次复核新增文件：仅本报告 `reports/ci/review.md`；临时目录 `review-tmp/`（含 `patched-5.1.3.apk`、roundtrip 包、合成测试脚本、stub apksigner）与仓库根临时 `node_modules` junction 均已删除。
- 未修改 t1/t2/t3 任何交付物（复核前后哈希：workflow `67caeb62…8d78`、patch_channel.py `6930e898…5c8b`、resolve-download.mjs `4e129dae…fe6b`、resolve-download-playwright.mjs `17539112…8899` 一致）。
- 关键实测哈希/大小：5.1.3 官方 `d36560d7…1c60`（631,428,950 B，HEAD 同值）；5.1.3 third `97a6d992…de29`（631,428,946 B）；5.1.2 third `5e862cf1…4a7c`（629,568,153 B）；5.1.2 官方 `89c5ee5e…016986`（629,568,157 B）；证书 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`。
