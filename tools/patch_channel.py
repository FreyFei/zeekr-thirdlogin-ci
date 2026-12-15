#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APK Walle channel 补丁工具（不改证书、不重签）。

解析 APK 的 APK Signing Block（尾随 Central Directory 之前、带 "APK Sig Block 42"
magic 的块），枚举其中的 ID-value pair，定位 id == 0x71777777 的 Walle channel
block（value 为 UTF-8 JSON，例如 {"channel":"zeekrlife"}），仅把其中 channel
字段替换为目标值（默认 third），然后重新拼装整个 Signing Block：

  * 任意长度差（正/负/零）都会重算 leading size、footer size 与总长；
  * Central Directory 与其后的 EOCD 整体后移/前移 delta，并同步修正 EOCD 中的
    Central Directory offset；
  * v2 / v3 / v3.1 签名 pair、padding pair、source stamp 等全部原样保留，
    因此不需要改证书也不需要重新签名。

用法示例：
  python tools/patch_channel.py official.apk -o out.apk --channel third --verify

退出码：0 成功；1 参数/结构/校验失败；2 apksigner 不可用或验证失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

EOCD_SIG = b"PK\x05\x06"
EOCD_MIN = 22
MAX_COMMENT = 0xFFFF
EOCD_SEARCH_MAX = EOCD_MIN + MAX_COMMENT
ZIP64_LOCATOR_SIG = b"PK\x06\x07"
APK_SIG_BLOCK_MAGIC = b"APK Sig Block 42"
WALLE_ID = 0x71777777
WALLE_DEFAULT_CHANNEL = "third"

# 常见 ID 仅用于可读输出，不参与逻辑判断。
PAIR_NAMES = {
    0x7109871A: "v2 signature",
    0xF05368C0: "v3 signature",
    0x1B93AD61: "v3.1 signature",
    0x71777777: "Walle channel",
    0x42726577: "padding",
    0x504B4453: "dependency metadata",
    0x6DFF800D: "source stamp",
}


class PatchError(Exception):
    """结构错误、参数错误或验证失败。"""


class VerificationError(PatchError):
    """apksigner 无法运行/验签失败/证书不一致/签名方案不满足（CLI EXIT=2）。"""


# ---------------------------------------------------------------------------
# 结构解析
# ---------------------------------------------------------------------------

def _find_eocd(f, file_size: int) -> tuple[int, bytes]:
    """返回 (eocd_offset, 22 字节 EOCD 记录)。从文件尾部向前查找并校验注释长度。"""
    if file_size < EOCD_MIN:
        raise PatchError("文件太小，缺少 ZIP EOCD")
    search = min(file_size, EOCD_SEARCH_MAX)
    base = file_size - search
    f.seek(base)
    buf = f.read(search)

    pos = len(buf)
    while True:
        i = buf.rfind(EOCD_SIG, 0, pos)
        if i < 0:
            break
        abs_off = base + i
        if abs_off + EOCD_MIN <= file_size:
            f.seek(abs_off)
            rec = f.read(EOCD_MIN)
            if len(rec) == EOCD_MIN:
                comment_len = struct.unpack_from("<H", rec, 20)[0]
                # EOCD 注释必须正好延伸到文件末尾（否则是注释里的伪签名）
                if abs_off + EOCD_MIN + comment_len == file_size:
                    return abs_off, rec
        pos = i
    raise PatchError("未找到有效的 ZIP EOCD（PK\\x05\\x06）")


def _read_signing_block(f, cd_off: int) -> dict:
    """解析 APK Signing Block，返回 block 元数据与全部 pair。"""
    if cd_off < 32:
        raise PatchError("Central Directory offset 过小，缺少 APK Signing Block")

    f.seek(cd_off - 24)
    footer = f.read(24)
    if len(footer) != 24 or footer[8:24] != APK_SIG_BLOCK_MAGIC:
        raise PatchError(
            "APK Signing Block magic（APK Sig Block 42）未在 Central Directory 前找到"
        )
    size_footer = struct.unpack_from("<Q", footer, 0)[0]
    if size_footer < 24:
        raise PatchError(f"APK Signing Block size 异常: {size_footer}")

    blk_start = cd_off - (size_footer + 8)
    if blk_start < 0:
        raise PatchError("APK Signing Block 起点越界")

    f.seek(blk_start)
    lead = f.read(8)
    if len(lead) != 8:
        raise PatchError("读取 APK Signing Block leading size 失败")
    size_lead = struct.unpack_from("<Q", lead, 0)[0]
    if size_lead != size_footer:
        raise PatchError(
            f"APK Signing Block 首尾 size 不一致: lead={size_lead} footer={size_footer}"
        )

    pairs_start = blk_start + 8
    pairs_end = cd_off - 24
    blob_len = pairs_end - pairs_start
    if blob_len < 0:
        raise PatchError("APK Signing Block 内部长度异常")
    f.seek(pairs_start)
    blob = f.read(blob_len)
    if len(blob) != blob_len:
        raise PatchError("读取 APK Signing Block pair 区域失败（文件截断？）")

    pairs = []
    pos = 0
    while pos < blob_len:
        if pos + 8 > blob_len:
            raise PatchError(f"pair 头部越界: rel={pos}")
        plen = struct.unpack_from("<Q", blob, pos)[0]
        if plen < 4:
            raise PatchError(f"pair length 非法: {plen} (rel={pos})")
        if pos + 8 + plen > blob_len:
            raise PatchError(f"pair 长度越界: len={plen} rel={pos} blob={blob_len}")
        pid = struct.unpack_from("<I", blob, pos + 8)[0]
        value = blob[pos + 12 : pos + 8 + plen]
        pairs.append(
            {
                "id": pid,
                "name": PAIR_NAMES.get(pid, f"unknown id 0x{pid:08x}"),
                "offset": pairs_start + pos,   # 文件内绝对偏移
                "rel": pos,                    # pair 区域内的相对偏移
                "len": plen,                   # value 长度 + 4
                "pair_len": 8 + plen,          # 整个 pair 的字节数
                "value": value,
            }
        )
        pos += 8 + plen
    if pos != blob_len:
        raise PatchError(f"pair 区域未精确耗尽: pos={pos} blob={blob_len}")

    return {
        "start": blk_start,
        "size": size_footer,          # size 字段值（不含 leading 8 字节）
        "total": size_footer + 8,     # 整块字节数
        "pairs_start": pairs_start,
        "pairs_end": pairs_end,
        "pairs": pairs,
        "blob": blob,
    }


def inspect_apk(path: Path) -> dict:
    """解析 APK 的 ZIP 尾部结构并返回可序列化的结构信息（不修改文件）。"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        file_size = f.tell()
        eocd_off, eocd = _find_eocd(f, file_size)
        cd_size, cd_off = struct.unpack_from("<II", eocd, 12)

        if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            raise PatchError("ZIP64 EOCD 暂不支持")
        if eocd_off >= 20:
            f.seek(eocd_off - 20)
            if f.read(4) == ZIP64_LOCATOR_SIG:
                raise PatchError("ZIP64 EOCD locator 暂不支持")
        if cd_off + cd_size != eocd_off:
            raise PatchError(
                f"Central Directory 与 EOCD 之间存在异常间隙: cd_end={cd_off + cd_size} eocd={eocd_off}"
            )

        block = _read_signing_block(f, cd_off)

    return {
        "path": str(path),
        "file_size": file_size,
        "eocd_offset": eocd_off,
        "eocd": eocd,
        "cd_offset": cd_off,
        "cd_size": cd_size,
        "block": block,
    }


def find_walle(block: dict) -> dict:
    """返回唯一的 Walle pair；缺失或重复均报错。"""
    hits = [p for p in block["pairs"] if p["id"] == WALLE_ID]
    if not hits:
        ids = ", ".join(f"0x{p['id']:08x}" for p in block["pairs"]) or "(none)"
        raise PatchError(f"未找到 Walle block（id 0x{WALLE_ID:08X}）；现有 pair: {ids}")
    if len(hits) > 1:
        raise PatchError(f"发现 {len(hits)} 个 Walle block（id 0x{WALLE_ID:08X}），无法确定目标")
    return hits[0]


def parse_walle_json(value: bytes) -> dict:
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PatchError(f"Walle value 不是合法 UTF-8: {exc}") from exc
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PatchError(f"Walle value 不是合法 JSON: {exc}; value={value[:120]!r}") from exc
    if not isinstance(obj, dict):
        raise PatchError(f"Walle value 必须是 JSON 对象，实际为 {type(obj).__name__}")
    if "channel" not in obj:
        raise PatchError(f"Walle JSON 缺少 channel 字段: {text[:160]}")
    if not isinstance(obj["channel"], str):
        raise PatchError("Walle JSON 的 channel 字段必须是字符串")
    return obj


def encode_walle_json(obj: dict) -> bytes:
    """紧凑 UTF-8 JSON（与基准补丁 `{"channel":"third"}` 的字节完全一致）。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def build_new_block(block: dict, walle: dict, new_value: bytes) -> bytes:
    """重新拼装整个 APK Signing Block（leading size + pairs + footer + magic）。"""
    blob = block["blob"]
    new_pair = (
        struct.pack("<Q", 4 + len(new_value))
        + struct.pack("<I", WALLE_ID)
        + new_value
    )
    rel = walle["rel"]
    pairs_blob = blob[:rel] + new_pair + blob[rel + walle["pair_len"] :]
    new_size = len(pairs_blob) + 24  # pairs + footer size(8) + magic(16)
    new_block = (
        struct.pack("<Q", new_size)
        + pairs_blob
        + struct.pack("<Q", new_size)
        + APK_SIG_BLOCK_MAGIC
    )
    if len(new_block) != new_size + 8:
        raise PatchError("内部错误：APK Signing Block 重拼长度不一致")
    return new_block


# ---------------------------------------------------------------------------
# 写文件（流式，避免整文件 bytearray 双份内存）
# ---------------------------------------------------------------------------

CHUNK = 4 * 1024 * 1024


def _copy_range(src_f, dst_f, offset: int, length: int) -> None:
    src_f.seek(offset)
    remaining = length
    while remaining > 0:
        buf = src_f.read(min(CHUNK, remaining))
        if not buf:
            raise PatchError("复制数据时遇到意外 EOF")
        dst_f.write(buf)
        remaining -= len(buf)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(CHUNK)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _write_patched(src: Path, dst: Path, info: dict, block_meta: dict, new_block: bytes,
                   new_block_size: int) -> dict:
    """写出补丁 APK：前半段原样、替换新 Signing Block、CD 与 EOCD 平移并修正 CD offset。"""
    old_total = block_meta["total"]
    delta = len(new_block) - old_total
    old_cd_off = info["cd_offset"]
    new_cd_off = old_cd_off + delta
    new_eocd_off = info["eocd_offset"] + delta
    if new_cd_off > 0xFFFFFFFF:
        raise PatchError(f"新的 Central Directory offset 超出 32 位: {new_cd_off}")

    new_eocd = bytearray(info["eocd"])
    struct.pack_into("<I", new_eocd, 16, new_cd_off)
    comment_len = struct.unpack_from("<H", new_eocd, 20)[0]

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=dst.name + ".", suffix=".tmp", dir=str(dst.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as out_f, open(src, "rb") as in_f:
            # 1) Signing Block 之前的原始字节（ZIP entries / local headers）
            _copy_range(in_f, out_f, 0, block_meta["start"])
            # 2) 新的 APK Signing Block
            out_f.write(new_block)
            # 3) Central Directory（原样，整体平移 delta）
            _copy_range(in_f, out_f, old_cd_off, info["cd_size"])
            # 4) 修正过 CD offset 的 EOCD + 原始注释
            out_f.write(new_eocd)
            if comment_len:
                _copy_range(in_f, out_f, info["eocd_offset"] + EOCD_MIN, comment_len)
        os.replace(tmp_path, dst)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "delta": delta,
        "new_block_size": new_block_size,
        "new_block_total": len(new_block),
        "new_cd_offset": new_cd_off,
        "new_eocd_offset": new_eocd_off,
    }


# ---------------------------------------------------------------------------
# apksigner 验证
# ---------------------------------------------------------------------------

def find_apksigner(explicit: str | None = None) -> str:
    """按 显式参数 → 环境变量 APKSIGNER → PATH → ANDROID_HOME/SDK_ROOT 顺序查找。"""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("APKSIGNER"):
        candidates.append(os.environ["APKSIGNER"])
    for name in ("apksigner", "apksigner.bat", "apksigner.cmd"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        root = os.environ.get(env_key)
        if root:
            bt = Path(root) / "build-tools"
            if bt.is_dir():
                # 版本目录倒序（3x.0.0 优先）
                for ver in sorted(bt.iterdir(), key=lambda p: p.name, reverse=True):
                    for name in ("apksigner.bat", "apksigner"):
                        p = ver / name
                        if p.is_file():
                            candidates.append(str(p))

    for cand in candidates:
        p = Path(cand).expanduser()
        if p.is_file():
            return str(p)
    raise PatchError(
        "找不到 apksigner：请用 --apksigner 指定，或设置环境变量 APKSIGNER，"
        "或将其所在 build-tools 目录接入 PATH / ANDROID_HOME"
    )


def _run_apksigner(apksigner: str, apk: Path) -> dict:
    cmd = [apksigner, "verify", "--verbose", "--print-certs", str(apk)]
    if os.name == "nt" and apksigner.lower().endswith((".bat", ".cmd")):
        cmd = ["cmd", "/c"] + cmd
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=1800
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise VerificationError(f"apksigner 执行失败: {type(exc).__name__}: {exc}") from exc
    output = (proc.stdout or "") + (proc.stderr or "")

    def scheme_true(tag: str) -> bool:
        m = re.search(rf"Verified using {tag} scheme[^\n]*:\s*(true|false)", output)
        return bool(m and m.group(1) == "true")

    # apksigner 0.8 及以前: "Signer #1 certificate SHA-256 digest: ..."
    # build-tools 37 / apksigner 0.9: "V3.0 Signer: certificate SHA-256 digest: ..."
    # 这里只锚定 "certificate SHA-256 digest:" 前缀，两种格式都兼容。
    certs = sorted({
        c.lower().replace(":", "")
        for c in re.findall(
            r"certificate SHA-256 digest:\s*([0-9a-fA-F:]+)", output
        )
    })
    return {
        "returncode": proc.returncode,
        "v1": scheme_true("v1"),
        "v2": scheme_true("v2"),
        "v3": scheme_true("v3"),
        "v3_1": scheme_true("v3\\.1"),
        "cert_sha256": certs,
        "output": output,
        "verified": proc.returncode == 0,
    }


def check_verification(in_res: dict, out_res: dict, required=("v2", "v3")) -> None:
    """要求：输入/输出都通过 apksigner 验证、证书一致、输出满足 required scheme。

    本函数的所有失败都属于“验证失败”，统一抛 VerificationError（CLI EXIT=2），
    与 find_apksigner 找不到/apksigner 进程失败保持同一退出码契约。
    """
    if not in_res["verified"]:
        raise VerificationError(f"apksigner 验证输入 APK 失败（rc={in_res['returncode']}）\n{in_res['output']}")
    if not out_res["verified"]:
        raise VerificationError(f"apksigner 验证输出 APK 失败（rc={out_res['returncode']}）\n{out_res['output']}")
    if not out_res["cert_sha256"]:
        raise VerificationError("apksigner 未输出证书 SHA-256，无法比较证书")
    if sorted(in_res["cert_sha256"]) != sorted(out_res["cert_sha256"]):
        raise VerificationError(
            "证书不一致: in=" + ",".join(in_res["cert_sha256"])
            + " out=" + ",".join(out_res["cert_sha256"])
        )
    for scheme in required:
        if not out_res.get(scheme):
            raise VerificationError(f"输出 APK 未通过要求的签名方案: {scheme}=false")


_VERIFY_KEYS = ("returncode", "v1", "v2", "v3", "v3_1", "cert_sha256", "verified")


def verify_pair(src: Path, dst: Path, apksigner: str, required=("v2", "v3")) -> dict:
    """对输入、输出各跑一次 apksigner 并校验（用于非原地补丁）。"""
    in_res = _run_apksigner(apksigner, src)
    out_res = _run_apksigner(apksigner, dst)
    check_verification(in_res, out_res, required)
    return {"input": in_res, "output": out_res}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def default_output_path(src: Path, channel: str) -> Path:
    stem = src.stem
    suffix = src.suffix or ".apk"
    return src.with_name(f"{stem}-channel-{channel}{suffix}")


def patch_channel(
    src: Path,
    dst: Path | None = None,
    channel: str = WALLE_DEFAULT_CHANNEL,
    verify: bool = False,
    apksigner: str | None = None,
    required_schemes=("v2", "v3"),
    expect_sha256: str | None = None,
) -> dict:
    """执行 channel 补丁；返回结构化结果（不打印、不 sys.exit）。"""
    src = Path(src)
    if not src.is_file():
        raise PatchError(f"输入 APK 不存在: {src}")
    if not isinstance(channel, str) or not channel:
        raise PatchError("--channel 不能为空")
    if any(ch in channel for ch in "\r\n\x00"):
        raise PatchError("--channel 不能包含控制字符")
    if dst is None:
        dst = default_output_path(src, channel)
    dst = Path(dst)

    info = inspect_apk(src)
    block = info["block"]
    walle = find_walle(block)
    old_obj = parse_walle_json(walle["value"])
    old_channel = old_obj["channel"]
    same_path = src.resolve() == dst.resolve()

    result: dict = {
        "input": str(src),
        "output": str(dst),
        "channel": channel,
        "old_channel": old_channel,
        "changed": False,
        "delta": 0,
        "input_size": info["file_size"],
        "output_size": info["file_size"],
        "signing_block": {
            "start": block["start"],
            "size": block["size"],
            "total": block["total"],
            "cd_offset": info["cd_offset"],
            "eocd_offset": info["eocd_offset"],
            "pairs": [
                {
                    "id": f"0x{p['id']:08x}",
                    "name": p["name"],
                    "value_len": len(p["value"]),
                    "pair_len": p["pair_len"],
                }
                for p in block["pairs"]
            ],
        },
        "walle": {
            "pair_offset": walle["offset"],
            "old_value_len": len(walle["value"]),
            "old_value": walle["value"].decode("utf-8", "replace"),
        },
        "verification": None,
    }

    # --verify：先验证输入（原地改写时输出就是输入本身，写入后无法再取原始输入）
    verify_apk = None
    in_res = None
    if verify:
        verify_apk = find_apksigner(apksigner)
        in_res = _run_apksigner(verify_apk, src)

    if old_channel == channel:
        # ---- no-op：channel 已是目标值，不改一个字节 ----
        if not same_path:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        out_apk = src if same_path else dst
        result["noop"] = True
        result["output_sha256"] = _sha256_file(out_apk)
        result["output_size"] = out_apk.stat().st_size
    else:
        # ---- 替换 channel，重拼 Signing Block ----
        new_obj = dict(old_obj)
        new_obj["channel"] = channel
        new_value = encode_walle_json(new_obj)
        new_block = build_new_block(block, walle, new_value)

        meta = _write_patched(src, dst, info, block, new_block, struct.unpack_from("<Q", new_block, 0)[0])
        out_apk = dst
        result.update(
            {
                "noop": False,
                "changed": True,
                "delta": meta["delta"],
                "output_size": dst.stat().st_size,
                "output_sha256": _sha256_file(dst),
                "signing_block": dict(
                    result["signing_block"],
                    new_size=meta["new_block_size"],
                    new_total=meta["new_block_total"],
                    new_cd_offset=meta["new_cd_offset"],
                    new_eocd_offset=meta["new_eocd_offset"],
                ),
                "walle": dict(
                    result["walle"],
                    new_value_len=len(new_value),
                    new_value=new_value.decode("utf-8"),
                ),
            }
        )

    # 写盘后的校验（expect-sha256 / apksigner）：任一项失败就让本次调用失败。
    # 非原地模式下顺手删除已写出的产物，避免把校验不过的 APK 误当成功品带走。
    written_new = bool(result["changed"])
    try:
        if expect_sha256:
            want = expect_sha256.strip().lower().replace(" ", "")
            got = result["output_sha256"].lower()
            result["expect_sha256"] = want
            if want != got:
                raise PatchError(f"SHA-256 不匹配: expected={want} actual={got}")

        if verify:
            if result["noop"] and same_path:
                out_res = in_res  # 同一文件且未改动，复用输入验证结果
            else:
                out_res = _run_apksigner(verify_apk, out_apk)
            check_verification(in_res, out_res, tuple(required_schemes))
            result["verification"] = {
                "apksigner": verify_apk,
                "required_schemes": list(required_schemes),
                "input": {k: in_res[k] for k in _VERIFY_KEYS},
                "output": {k: out_res[k] for k in _VERIFY_KEYS},
                "cert_same": True,
            }
    except PatchError:
        if written_new and not same_path:
            try:
                dst.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    return result


def _print_human(result: dict) -> None:
    print(f"input : {result['input']}")
    print(f"output: {result['output']}")
    if result.get("noop"):
        print(f"no-op : channel 已是 '{result['channel']}'，未改动任何字节")
    else:
        sb = result["signing_block"]
        print(
            "channel: {old} -> {new}  (delta {delta:+d} bytes)".format(
                old=result["old_channel"], new=result["channel"], delta=result["delta"]
            )
        )
        print(
            "signing block: start={start:#x} size={size} -> {nsize}; "
            "cd_offset={cd:#x} -> {ncd:#x}; eocd_offset={eo:#x} -> {neo:#x}".format(
                start=sb["start"], size=sb["size"], nsize=sb.get("new_size", sb["size"]),
                cd=sb["cd_offset"], ncd=sb.get("new_cd_offset", sb["cd_offset"]),
                eo=sb["eocd_offset"], neo=sb.get("new_eocd_offset", sb["eocd_offset"]),
            )
        )
        for p in sb["pairs"]:
            flag = "  <-- patched" if p["id"] == f"0x{WALLE_ID:08x}" else ""
            print(f"  pair {p['id']} {p['name']} value_len={p['value_len']}{flag}")
    print(f"size  : {result['output_size']}")
    print(f"sha256: {result['output_sha256']}")
    v = result.get("verification")
    if v:
        o, i = v["output"], v["input"]
        print(
            "verify: v2={} v3={} v3.1={} cert_same={} (input v2={} v3={})".format(
                o["v2"], o["v3"], o["v3_1"], v["cert_same"], i["v2"], i["v3"]
            )
        )
        print("cert  : " + ",".join(o["cert_sha256"]))


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="patch_channel.py",
        description="改写 APK Signing Block 中的 Walle channel（不重签、证书不变）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python tools/patch_channel.py official.apk -o third.apk --verify\n"
            "  python tools/patch_channel.py official.apk -o third.apk --channel third \\\n"
            "      --verify --apksigner /path/to/build-tools/34.0.0/apksigner\n"
            "  python tools/patch_channel.py third.apk --channel third -o same.apk\n"
            "  python tools/patch_channel.py official.apk --inspect\n"
            "  python tools/patch_channel.py official.apk -o third.apk --expect-sha256 <HEX>\n"
        ),
    )
    p.add_argument("input", help="原始 APK 路径")
    p.add_argument("-o", "--output", help="输出 APK 路径（默认 <输入名>-channel-<值>.apk）")
    p.add_argument("--channel", default=WALLE_DEFAULT_CHANNEL,
                   help=f"目标 channel 值（默认 {WALLE_DEFAULT_CHANNEL}）")
    p.add_argument("--verify", action="store_true",
                   help="用 apksigner verify 校验输入/输出，要求证书一致且 v2/v3=true")
    p.add_argument("--apksigner", default=None,
                   help="apksigner 可执行文件（默认读 APKSIGNER 环境变量 / PATH / ANDROID_HOME）")
    p.add_argument("--require-schemes", default="v2,v3",
                   help="--verify 时要求输出通过的方案，逗号分隔，默认 v2,v3")
    p.add_argument("--expect-sha256", default=None,
                   help="要求输出 APK 的 SHA-256 等于该值，否则失败")
    p.add_argument("--inspect", action="store_true",
                   help="只打印 APK Signing Block / pair / Walle 信息，不写文件")
    p.add_argument("--json", action="store_true", help="以 JSON 输出结果（便于 CI 解析）")
    p.add_argument("--quiet", action="store_true", help="仅在出错时输出")
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # Windows 重定向时 locale 编码可能无法输出中文 / 任意 channel 值
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_arg_parser().parse_args(argv)
    src = Path(args.input)
    try:
        if args.inspect:
            info = inspect_apk(src)
            block = info["block"]
            out = {
                "path": str(src),
                "file_size": info["file_size"],
                "eocd_offset": info["eocd_offset"],
                "cd_offset": info["cd_offset"],
                "cd_size": info["cd_size"],
                "signing_block": {
                    "start": block["start"],
                    "size": block["size"],
                    "total": block["total"],
                },
                "pairs": [
                    {
                        "id": f"0x{p['id']:08x}",
                        "name": p["name"],
                        "offset": p["offset"],
                        "value_len": len(p["value"]),
                        "pair_len": p["pair_len"],
                        "value_preview": (
                            p["value"][:200].decode("utf-8", "replace")
                            if p["id"] == WALLE_ID
                            else p["value"][:16].hex()
                        ),
                    }
                    for p in block["pairs"]
                ],
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                print(f"file: {out['path']} ({out['file_size']} bytes)")
                print(f"eocd_offset={out['eocd_offset']:#x} cd_offset={out['cd_offset']:#x} cd_size={out['cd_size']}")
                sb = out["signing_block"]
                print(f"signing_block: start={sb['start']:#x} size={sb['size']} total={sb['total']}")
                for pr in out["pairs"]:
                    print(f"  pair {pr['id']} {pr['name']} offset={pr['offset']:#x} "
                          f"value_len={pr['value_len']} value={pr['value_preview']!r}")
            return 0

        dst = Path(args.output) if args.output else None
        required = tuple(x.strip() for x in args.require_schemes.split(",") if x.strip())
        result = patch_channel(
            src=src,
            dst=dst,
            channel=args.channel,
            verify=args.verify,
            apksigner=args.apksigner,
            required_schemes=required,
            expect_sha256=args.expect_sha256,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif not args.quiet:
            _print_human(result)
        return 0
    except PatchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, VerificationError) or "apksigner" in str(exc) else 1
    except (OSError, struct.error) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
