# APK Walle channel 补丁工具（tools/patch_channel.py）

任务：t2 — 通用 APK Walle channel 补丁脚本与验证
交付物：`tools/patch_channel.py`、本报告
新增基准：**5.1.3 third 变体 SHA-256 = `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**
（5.1.2 基准回归仍为 `5e862cf16916fbba6dc646eb2cc9a1372a5c619060afb184f0ce2c4d636b4a7c`，与原基准一致）

---

## 1. 做完的事

`tools/patch_channel.py`（纯标准库，Python 3.9+）从 ZIP 尾部一路向上解析：

```
[ ZIP entries / local headers ]
[ APK Signing Block ]              <- 修改目标
    uint64 size (leading)
    pair* : uint64 pair_len | uint32 id | value
        id 0x7109871a  v2 签名      原样保留
        id 0xf05368c0  v3 签名      原样保留
        id 0x71777777  Walle JSON   <- 只改这一个 value 的 "channel"
        id 0x42726577  padding      原样保留
    uint64 size (footer)
    "APK Sig Block 42" (16B)
[ Central Directory ]              <- 原样，整体平移 delta
[ EOCD ]                           <- 只改 CD offset 字段（其余原样）
```

流程：

1. 从文件尾回溯查找 EOCD（`PK\x05\x06`，校验注释长度恰好到文件末尾，避免误命中注释里的伪签名）；
2. 读 EOCD 的 CD size/offset，校验 `cd_off + cd_size == eocd_off`；
3. 读 CD 前的 Signing Block footer（24B），校验 magic，读 leading size 并校验首尾 size 相等；
4. 顺序枚举 pair（校验 `pair_len` 边界、pair 区域精确耗尽），定位唯一的 `0x71777777`；
5. 把 Walle value（UTF-8 JSON，如 `{"channel":"zeekrlife"}`）解析后只替换 `channel`，其余 key 与顺序保留，按紧凑 JSON 编码（`ensure_ascii=False`，与基准产物字节一致）；
6. 重拼整个 Signing Block：重算 leading/footer size（任意 delta，正/负/零均可），`new_cd_off = old_cd_off + delta`，CD 平移后原样写出，EOCD 仅回填 CD offset；
7. 流式复制（4 MiB 分块，不整文件读入内存），先写同目录临时文件再 `os.replace` 原子替换；
8. 可选 `--verify`：对输入、输出各跑一次 `apksigner verify --verbose --print-certs`，要求两者 rc=0、v2=true、v3=true、证书 SHA-256 集合一致；
9. `--expect-sha256` 可锁定输出哈希。

## 2. 用法与参数

```bash
# 基本补丁（默认 channel=third，默认输出 <输入名>-channel-third.apk）
python tools/patch_channel.py official.apk -o third.apk

# 推荐：带 apksigner 校验 + 哈希锁定
python tools/patch_channel.py official.apk -o third.apk --channel third \
    --verify --apksigner /path/to/android-sdk/build-tools/34.0.0/apksigner \
    --expect-sha256 <HEX>

# 只看结构，不写文件
python tools/patch_channel.py official.apk --inspect        # 加 --json 便于机器解析
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `input` | — | 原始 APK 路径 |
| `-o, --output` | `<输入名>-channel-<channel>.apk`（同目录） | 输出路径；可与输入相同（原地改写：写临时文件后原子替换，校验先对输入做） |
| `--channel` | `third` | 目标 channel 值（非空、无 `\r\n\0`） |
| `--verify` | 关 | apksigner 校验：输入/输出都通过、证书一致、输出 v2/v3=true |
| `--apksigner PATH` | 自动查找 | 显式指定 apksigner；否则 `APKSIGNER` 环境变量 → `PATH` → `ANDROID_HOME`/`ANDROID_SDK_ROOT/build-tools/*/`（Windows 自动处理 `.bat`） |
| `--require-schemes` | `v2,v3` | `--verify` 时必须为 true 的方案，逗号分隔 |
| `--expect-sha256 HEX` | 无 | 输出（no-op 时为结果文件）SHA-256 不等于该值则失败 |
| `--inspect` | 关 | 打印文件大小、EOCD/CD offset、block 范围、全部 pair 及 Walle 当前 JSON，不写文件 |
| `--json` | 关 | 结构化 JSON 输出（含 sha256、delta、各 offset、verification 详情） |
| `--quiet` | 关 | 只在出错时输出 |

也可在 Python 里 `patch_channel(src=..., dst=..., channel="third", verify=True, apksigner=..., required_schemes=("v2","v3"), expect_sha256=...)`，返回 dict（字段同 `--json`）。

### 退出码与失败语义

| 退出码 | 含义 | 产物 |
|---|---|---|
| 0 | 成功（含已等于目标值的 no-op） | 有效 |
| 1 | 参数/结构错误：EOCD/Signing Block 找不到、size 不一致、Walle 缺失或重复、value 非 JSON/缺 `channel`、`--expect-sha256` 不匹配等 | 结构错误发生在写盘前，**不会产出文件**（不会静默输出原包）；写盘后校验失败时，非原地模式的输出会被删除 |
| 2 | apksigner 找不到或验证失败（rc≠0、v2/v3 非 true、证书不一致） | 同上：非原地输出删除；**原地模式校验失败不回滚**，原地改写前请自留副本 |

`stderr` 输出 `error: <具体原因>`（例如 `未找到 Walle block（id 0x71777777）；现有 pair: 0x7109871a, 0xf05368c0, 0x42726577`）。

## 3. 基准验证结果

apksigner：`zeekr_work/tools/build-tools/android-15/apksigner.bat`（本地也可用 `zeekr_app/toolchain/build-tools/34.0.0/apksigner.bat`）。

### 3.1 5.1.2 回归（要求产出原基准哈希）

- 输入：官方 5.1.2 变体，大小 629,568,157 B，SHA-256 `89c5ee5ec9f28aa3368277d7b2a3d6f628a7403175f25875d63593ae93016986`
- 命令：`python tools/patch_channel.py <5.1.2.apk> -o <out.apk> --channel third --verify --apksigner <apksigner> --expect-sha256 5E862CF1…B4A7C`
- 结果：**EXIT=0，输出 629,568,153 B，SHA-256 `5e862cf16916fbba6dc646eb2cc9a1372a5c619060afb184f0ce2c4d636b4a7c`**，与已知基准（`out/channel-third/com.zeekrlife.mobile-5.1.2-official-channel-third.apk`）逐字节相等
- 结构变化：Signing Block `start 0x25768000, size 4088 → 4084`；CD offset `0x25769000 → 0x25768ffc`；EOCD offset `0x25867287 → 0x25867283`；delta = **-4**
- Walle：`{"channel":"zeekrlife"}` → `{"channel":"third"}`（23 → 19 B）
- apksigner：输入 v2=true v3=true；输出 **v2=true v3=true**（v3.1=false、v4=false，与输入相同）；证书 SHA-256 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`（DN `CN=zeerk, OU=zeerk, O=zeerk, L=HangZhou, ST=ZheJiang, C=86`），输入/输出一致
- 其余 pair 未变：`0x7109871a` v2 value 1531 B、`0xf05368c0` v3 value 1531 B、`0x42726577` padding value 931 B

### 3.2 5.1.3 新基准（captain 通知的上游最新版）

- 输入：[apk-5.1.3.apk](../../out/t1-evidence/apk-5.1.3.apk)（t1 下载原件），大小 631,428,950 B，SHA-256 `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60`（与 t1 提供值一致）
- 结构：**与 5.1.2 同构**，Signing Block `start 0x2592e000, size 4088（total 4096）`，pair 集合完全一致：
  - `0x7109871a` v2 signature，value 1531 B
  - `0xf05368c0` v3 signature，value 1531 B
  - `0x71777777` Walle channel，value 23 B = **`{"channel":"zeekrlife"}`**（当前值仍是 `zeekrlife`，脚本无需特判）
  - `0x42726577` padding，value 931 B
- 命令：`python tools/patch_channel.py out/t1-evidence/apk-5.1.3.apk -o out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk --channel third --verify --apksigner <apksigner>`
- 结果：**EXIT=0**
  - 输出文件：[com.zeekrlife.mobile-5.1.3-official-channel-third.apk](../../out/channel-third/com.zeekrlife.mobile-5.1.3-official-channel-third.apk)，大小 **631,428,946 B**
  - **输出 SHA-256 = `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**
  - Signing Block：`size 4088 → 4084`；CD offset `0x2592f000 → 0x2592effc`；EOCD offset `0x25a2d740 → 0x25a2d73c`；delta = **-4**
  - Walle：`{"channel":"zeekrlife"}` → `{"channel":"third"}`（23 → 19 B）
  - apksigner：输入 v2=true v3=true；输出 **v2=true v3=true**；证书 SHA-256 `de29a434d033c33b766ecd53147a24271d595a9fd2a2c23dde5b418633c8b5b8`，与官方一致
- 5.1.3 结构/字节差异自检（原包 vs 补丁包）：entry 前缀（local headers）SHA-256 相同；Central Directory 整段 SHA-256 相同；EOCD 除 CD offset 字段外全同；无 ZIP 注释；pair 集合中**仅 `0x71777777` 的 value 变化**。

### 3.3 汇总表

| 版本 | 输入 SHA-256 | 输入 B | 输出 SHA-256 | 输出 B | delta | v2/v3 (out) | 证书一致 |
|---|---|---|---|---|---|---|---|
| 5.1.2 | `89c5ee5e…016986` | 629,568,157 | `5e862cf16916fbba6dc646eb2cc9a1372a5c619060afb184f0ce2c4d636b4a7c` | 629,568,153 | -4 | true / true | 是（`de29a434…c8b5b8`） |
| 5.1.3 | `d36560d757a8ee771ae5be8e89b4d34e4e4d658c5d3a89f399343cbab7df1c60` | 631,428,950 | `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29` | 631,428,946 | -4 | true / true | 是（`de29a434…c8b5b8`） |

## 4. 其他回归用例（均通过）

| # | 用例 | 结果 |
|---|---|---|
| R1 | 5.1.2 third 变体 → 改回 `zeekrlife`（delta +4） | 还原出官方 5.1.2，逐字节哈希 = `89c5ee5e…016986`，v2/v3 true、证书一致（正负 delta 双向可逆） |
| R2 | 5.1.2 官方 → 长 channel `third_channel_long_2026`（delta +14） | 输出 629,568,171 B，v2/v3 true、证书一致；再改回 `zeekrlife` 又还原官方哈希 |
| R3 | 对已 `third` 的产物再 `--channel third` | **no-op**：`changed=false, delta=0`，输出与输入逐字节相同（`--verify` 仍通过） |
| R4 | 原地改写 `-o` 与输入同路径：no-op / `third→third_inplace`(+8) / 改回 `third` | 均 EXIT=0、v2/v3 true；改回后哈希回到 `5e862cf1…b4a7c` |
| R5 | `--expect-sha256` 给错值 | EXIT=1，stderr 报 `SHA-256 不匹配: expected=… actual=…`，非原地输出文件被清理（不残留） |
| R6 | 合成结构测试（小型假 APK + EOCD 注释）：多字段 JSON `{"channel":"zeekrlife","extra":1,"note":"x"}` | 输出 `{"channel":"third","extra":1,"note":"x"}`（key 顺序保留），注释保留，v2/padding value 不变，CD offset 正确 |
| R7 | 合成结构测试：缺 Walle / 重复 Walle / 非 JSON / JSON 缺 `channel` | 分别 EXIT=1，错误信息明确指出原因（"未找到 Walle block…" / "发现 2 个 Walle block…" / "不是合法 JSON…" / "缺少 channel 字段"） |
| R8 | 合成结构测试：等长替换 `abc→xyz` | delta=0，正确替换 |

## 5. 5.1.3 的 Walle/结构变化处理策略

- 当前 5.1.3 与 5.1.2 同构、Walle 仍为 `{"channel":"zeekrlife"}`，按普通流程直接得到 `third`；
- 若未来版本 Walle 已经是 `third`：脚本按解析结果判断，走 **no-op**（不改字节，EXIT=0，输出与输入相同）；
- 若 Walle 的 channel 变成别的值（如非 `zeekrlife`）：脚本**不做硬编码判断**，直接把该 JSON 的 `channel` 改成参数值（默认 `third`），并在输出/JSON 的 `old_channel` 里报告原值；CI 可据此记录或拦截；
- 若 Walle 块缺失、重复、value 非 UTF-8 JSON 或缺 `channel` 字段，或 Signing Block 结构异常（magic/size 不一致、CD 间隙、ZIP64）：**立即以 EXIT=1 失败并给出具体错误**，不写输出文件（不会静默输出原包）。

## 6. CI 接入建议

```yaml
# ubuntu-latest 示例：安装 Android build-tools 得到 apksigner
- uses: android-actions/setup-android@v3
- run: sdkmanager --install "build-tools;34.0.0"
- run: |
    APKSIGNER="$ANDROID_HOME/build-tools/34.0.0/apksigner"
    python tools/patch_channel.py upstream.apk -o com.zeekrlife.mobile-channel-third.apk \
      --channel third --verify --apksigner "$APKSIGNER" --json > patch-result.json
- run: test "$(python -c "import json;print(json.load(open('patch-result.json'))['output_sha256'])")" = "97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29"
```

- 上游版本升级后 `--expect-sha256` 不要写死旧值（新版本哈希会变）；如需版本基线比对，读 `patch-result.json` 的 `output_sha256` 并在 Release notes 里记录新基准（本次 5.1.3 新基准即 `97a6d992…7de29`）；
- 建议仅在脚本 EXIT=0 后上传 Artifact / 发 Release；
- v4 签名（`.idsig`）不会由本工具重算；官方输入本身无 v4（`v4 scheme: false`），`apksigner verify` 也不要求 v4。

## 7. 限制

- 仅支持 ZIP32 EOCD（遇到 ZIP64 标记、EOCD locator 或缺 EOCD 会报错退出）；
- Walle value 必须是 UTF-8 JSON 对象且含字符串 `channel`；重写后为紧凑 JSON（原始 JSON 里的空格/换行会被规范化掉），其余 key 顺序保留；
- 依赖 `apksigner` 才能做 `--verify`（纯结构修改不依赖外部工具）；
- 证书比较依据 `apksigner verify --print-certs` 输出的证书 SHA-256 集合；脚本本身不解析证书原始 DER，也不做 v1 签名验证（官方 APK 为 v1=false、v2/v3=true）。
