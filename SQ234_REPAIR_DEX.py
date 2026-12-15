#!/usr/bin/env python3
"""Repair the V232 DEX method stub without corrupting DEX code-item boundaries.

Uses the known-good V231 classes.dex layout, replaces only the device-ID method
body and an equal-length string literal, and preserves the original try/catch
records and code-item size.
"""
from __future__ import annotations
import argparse
import hashlib
import struct
import tempfile
import zipfile
import zlib
from pathlib import Path

TARGET_CLASS = "Lcom/surveyquant/app/MainActivity$AndroidBridge;"
TARGET_METHOD = "getDeviceId"

class Dex:
    def __init__(self, data: bytes):
        self.b = bytearray(data)
        if self.b[:4] != b"dex\n":
            raise ValueError("Invalid DEX magic")
        if len(self.b) < 112:
            raise ValueError("DEX is too short")
        if struct.unpack_from("<I", self.b, 32)[0] != len(self.b):
            raise ValueError("DEX file_size does not match actual length")
        if struct.unpack_from("<I", self.b, 36)[0] != 112:
            raise ValueError("Unsupported DEX header size")
        if struct.unpack_from("<I", self.b, 40)[0] != 0x12345678:
            raise ValueError("Unsupported DEX endian tag")

    def u16(self, off: int) -> int:
        return struct.unpack_from("<H", self.b, off)[0]

    def u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.b, off)[0]

    def uleb(self, off: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            byte = self.b[off]
            off += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value, off
            shift += 7
            if shift > 35:
                raise ValueError("Invalid ULEB128")

    def string(self, index: int) -> str:
        string_off = self.u32(60)
        data_off = self.u32(string_off + index * 4)
        _, pos = self.uleb(data_off)
        end = self.b.index(0, pos)
        return bytes(self.b[pos:end]).decode("utf-8", errors="replace")

    def type_desc(self, index: int) -> str:
        type_off = self.u32(68)
        return self.string(self.u32(type_off + index * 4))

    def method_info(self, index: int) -> tuple[str, str, int]:
        method_off = self.u32(92)
        off = method_off + index * 8
        class_idx, proto_idx = struct.unpack_from("<HH", self.b, off)
        name_idx = self.u32(off + 4)
        return self.type_desc(class_idx), self.string(name_idx), proto_idx

    def find_target_code(self) -> int:
        class_count = self.u32(96)
        class_off = self.u32(100)
        found = []
        for ci in range(class_count):
            off = class_off + ci * 32
            class_idx = self.u32(off)
            class_data_off = self.u32(off + 24)
            if not class_data_off:
                continue
            pos = class_data_off
            static_fields, pos = self.uleb(pos)
            instance_fields, pos = self.uleb(pos)
            direct_methods, pos = self.uleb(pos)
            virtual_methods, pos = self.uleb(pos)
            for _ in range(static_fields + instance_fields):
                _, pos = self.uleb(pos)
                _, pos = self.uleb(pos)
            for count in (direct_methods, virtual_methods):
                method_idx = 0
                for _ in range(count):
                    delta, pos = self.uleb(pos)
                    method_idx += delta
                    _, pos = self.uleb(pos)  # access_flags
                    code_off, pos = self.uleb(pos)
                    if not code_off:
                        continue
                    cls, name, _ = self.method_info(method_idx)
                    if cls == TARGET_CLASS and name == TARGET_METHOD:
                        found.append(code_off)
        if len(found) != 1:
            raise ValueError(f"Expected one {TARGET_CLASS}->{TARGET_METHOD}, found {len(found)}")
        return found[0]

    def handler_addresses(self, code_off: int, tries_size: int, insns_size: int) -> list[int]:
        if tries_size <= 0:
            return []
        insns_off = code_off + 16
        after_insns = insns_off + insns_size * 2
        tries_off = (after_insns + 3) & ~3
        handlers_off = tries_off + tries_size * 8
        handler_count, pos = self.uleb(handlers_off)
        if handler_count <= 0:
            raise ValueError("Try block has no catch handlers")
        handlers = {}
        for _ in range(handler_count):
            start = pos
            size, pos = self.sleb(pos)
            typed_count = abs(size)
            targets = []
            for _ in range(typed_count):
                _, pos = self.uleb(pos)  # type_idx
                addr, pos = self.uleb(pos)
                targets.append(addr)
            if size <= 0:
                addr, pos = self.uleb(pos)
                targets.append(addr)
            handlers[start - handlers_off] = targets
        result = []
        for i in range(tries_size):
            try_item = tries_off + i * 8
            handler_off = self.u16(try_item + 6)
            if handler_off not in handlers:
                raise ValueError(f"Try item refers to unknown handler offset {handler_off}")
            result.extend(handlers[handler_off])
        return sorted(set(result))

    def sleb(self, off: int) -> tuple[int, int]:
        value = 0
        shift = 0
        while True:
            byte = self.b[off]
            off += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                if shift < 32 and (byte & 0x40):
                    value |= -(1 << shift)
                return value, off
            if shift > 35:
                raise ValueError("Invalid SLEB128")

    def repair(self) -> bytes:
        code_off = self.find_target_code()
        regs, ins, outs, tries, debug, insns = struct.unpack_from("<HHHHII", self.b, code_off)
        if (regs, ins, outs, tries, insns) != (4, 1, 2, 1, 60):
            raise ValueError(
                "Unexpected getDeviceId code-item layout: "
                f"registers={regs}, ins={ins}, outs={outs}, tries={tries}, insns={insns}"
            )
        handlers = self.handler_addresses(code_off, tries, insns)
        if not handlers or any(pc < 0 or pc + 2 >= insns for pc in handlers):
            raise ValueError(f"Unexpected exception-handler target(s): {handlers}")
        # Keep the complete original code-item header, try_item, and catch handler
        # data. Only replace the instruction array. This prevents the orphaned
        # try/catch bytes that the old patcher left after setting tries_size=0.
        insns_off = code_off + 16
        struct.pack_into("<" + "H" * insns, self.b, insns_off, *([0] * insns))
        # getDeviceId(): return null
        struct.pack_into("<HH", self.b, insns_off, 0x0012, 0x0011)  # const/4 v0,0; return-object v0
        # Every catch handler must begin with move-exception. Then return null.
        for pc in handlers:
            struct.pack_into("<HHH", self.b, insns_off + pc * 2,
                             0x010D, 0x0012, 0x0011)  # move-exception v1; const/4 v0,0; return-object v0
        # Same-length MUTF-8 string replacement. No offsets change.
        old = b"\x0aandroid_id\x00"
        new = b"\x0aremoved_id\x00"
        if self.b.count(old) != 1:
            raise ValueError(f"Expected one android_id DEX string, found {self.b.count(old)}")
        at = self.b.index(old)
        self.b[at:at + len(old)] = new
        # DEX header signature and Adler-32 must be recalculated after edits.
        self.b[12:32] = hashlib.sha1(self.b[32:]).digest()
        struct.pack_into("<I", self.b, 8, zlib.adler32(self.b[12:]) & 0xFFFFFFFF)
        # Re-open the patched bytes and validate the exact target code metadata.
        check = Dex(bytes(self.b))
        new_off = check.find_target_code()
        r2, i2, o2, t2, d2, n2 = struct.unpack_from("<HHHHII", check.b, new_off)
        if (r2, i2, o2, t2, n2) != (4, 1, 2, 1, 60):
            raise ValueError("Repaired getDeviceId code-item structure changed unexpectedly")
        expected_sig = hashlib.sha1(check.b[32:]).digest()
        if check.b[12:32] != expected_sig:
            raise ValueError("DEX SHA-1 signature validation failed")
        expected_sum = zlib.adler32(check.b[12:]) & 0xFFFFFFFF
        if check.u32(8) != expected_sum:
            raise ValueError("DEX Adler-32 checksum validation failed")
        return bytes(self.b)


def replace_apk_dex(stable_apk: Path, candidate_apk: Path) -> None:
    with zipfile.ZipFile(stable_apk, "r") as base:
        if base.testzip():
            raise ValueError("Known-good V231 base APK has ZIP CRC errors")
        stable_dex = base.read("classes.dex")
        stable_classes2 = base.read("classes2.dex") if "classes2.dex" in base.namelist() else None
    repaired_dex = Dex(stable_dex).repair()

    temp = candidate_apk.with_suffix(candidate_apk.suffix + ".dexfix")
    try:
        with zipfile.ZipFile(candidate_apk, "r") as src:
            bad = src.testzip()
            if bad:
                raise ValueError(f"Candidate APK has ZIP CRC errors: {bad}")
            names = set(src.namelist())
            if "classes.dex" not in names:
                raise ValueError("Candidate APK does not contain classes.dex")
            if stable_classes2 is not None:
                if "classes2.dex" not in names or src.read("classes2.dex") != stable_classes2:
                    raise ValueError("Candidate classes2.dex differs from known-good V231")
            with zipfile.ZipFile(temp, "w", allowZip64=True) as dst:
                dst.comment = src.comment
                for info in src.infolist():
                    if info.filename == "classes.dex":
                        data = repaired_dex
                    else:
                        data = src.read(info.filename)
                    clone = zipfile.ZipInfo(info.filename, info.date_time)
                    clone.compress_type = info.compress_type
                    clone.comment = info.comment
                    clone.extra = info.extra
                    clone.internal_attr = info.internal_attr
                    clone.external_attr = info.external_attr
                    clone.create_system = info.create_system
                    dst.writestr(
                        clone,
                        data,
                        compress_type=info.compress_type,
                        compresslevel=6 if info.compress_type == zipfile.ZIP_DEFLATED else None,
                    )
        temp.replace(candidate_apk)
    finally:
        if temp.exists():
            temp.unlink()
    with zipfile.ZipFile(candidate_apk, "r") as z:
        bad = z.testzip()
        if bad:
            raise ValueError(f"Repaired APK ZIP CRC error: {bad}")
        actual = z.read("classes.dex")
        if actual != repaired_dex:
            raise ValueError("Repaired DEX was not saved byte-for-byte")
    print(f"PASS: repaired DEX in {candidate_apk.name}; method={TARGET_CLASS}->{TARGET_METHOD}")
    print("PASS: original try/catch records preserved; device ID bridge returns null safely.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stable-apk", required=True, type=Path)
    ap.add_argument("--candidate-apk", required=True, type=Path)
    a = ap.parse_args()
    if not a.stable_apk.is_file() or not a.candidate_apk.is_file():
        raise SystemExit("Missing V231 stable APK or V234 candidate APK")
    replace_apk_dex(a.stable_apk, a.candidate_apk)

if __name__ == "__main__":
    main()
