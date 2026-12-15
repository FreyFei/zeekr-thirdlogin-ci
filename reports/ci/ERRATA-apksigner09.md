# ERRATA — apksigner 0.9（build-tools 37.0.0）证书输出格式兼容

时间：2026-12-15
触发：GitHub Actions run 49583375963（首次云端实跑）在 step 8 `Patch Walle channel and verify signatures` 失败：

```
Using apksigner: /usr/local/lib/android/sdk/build-tools/37.0.0/apksigner (0.9)
error: apksigner 未输出证书 SHA-256，无法比较证书
Process completed with exit code 2.
```

## 原因

`ubuntu-26.04` runner 自带最新 Android build-tools 37.0.0（apksigner 0.9），`--print-certs` 输出格式变了：

| 版本 | 行格式 |
|---|---|
| apksigner 0.8 及之前（我们本地 35.x 验证用） | `Signer #1 certificate SHA-256 digest: <64hex>` |
| apksigner 0.9（build-tools 37.0.0） | `V3.0 Signer: certificate SHA-256 digest: <64hex>`（同时还有 V3.1 等） |

`patch_channel.py` 的 `_run_apksigner()` 与 workflow 内嵌 Python 的独立证书锚点校验都用 `Signer #\d+ certificate SHA-256 digest:` 正则，匹配不到 0.9 输出 → `cert_sha256=[]` → VerificationError EXIT=2。

## 修复

两处正则统一改为只锚定 `certificate SHA-256 digest:`，两种格式都匹配（且不会匹配 `public key SHA-256 digest:`）：

- `tools/patch_channel.py` `_run_apksigner()`：`re.findall(r"certificate SHA-256 digest:\s*([0-9a-fA-F:]+)", output)`，结果去重排序
- `.github/workflows/zeekr-thirdlogin.yml` step 8 独立校验：`re.findall(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})", verify_text)`

## 本地实测（apksigner 0.9，build-tools 37.0.0 解包 java -jar）

- 官方 5.1.3（631,428,950 B，`d36560d7…7df1c60`）→ `--channel third --verify --apksigner <0.9>`：`rc=0`，输出 **631,428,946 B / SHA-256 `97a6d992811e88b4ae6ec78be9fff932a51fad1081cfea5dadd3f5ed77a7de29`**，`old_channel=zeekrlife`、`delta=-4`
- apksigner 0.9 对输出 verify：v2=true、v3=true、`V3.0 Signer: certificate SHA-256 digest: de29a434…c8b5b8`（锚点匹配）
- workflow 的独立正则对该文本提取 `standalone_certs=['de29a434…c8b5b8']` → match=True

原始 t4/t6/t7 报告与 `reports/ci/ERRATA.md` 不重写，本文件追加记录。
