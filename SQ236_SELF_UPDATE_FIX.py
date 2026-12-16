#!/usr/bin/env python3
"""Create SurveyQuant 1.0.236 from the accepted 1.0.235 APK.

Only two runtime/version values are changed:
  * AndroidManifest versionCode/versionName: 235 / 1.0.235 -> 236 / 1.0.236
  * Embedded update guard: 1000234 -> 1000236
All other APK entries are copied byte-for-byte at the uncompressed-entry level.
The resulting APK is unsigned and must be zipaligned and signed by CI.
"""
from __future__ import annotations
import argparse
import struct
import zipfile
from pathlib import Path

OLD_CODE = 235
NEW_CODE = 236
OLD_NAME = "1.0.235"
NEW_NAME = "1.0.236"
OLD_GUARD = "const CURRENT_VERSION_CODE = 1000234;"
NEW_GUARD = "const CURRENT_VERSION_CODE = 1000236;"


def u16(data: bytes | bytearray, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0]


def u32(data: bytes | bytearray, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def put_u32(data: bytearray, off: int, value: int) -> None:
    struct.pack_into("<I", data, off, value)


def read_length8(data: bytes | bytearray, pos: int) -> tuple[int, int]:
    first = data[pos]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos + 1], pos + 2
    return first, pos + 1


def read_length16(data: bytes | bytearray, pos: int) -> tuple[int, int]:
    first = u16(data, pos)
    if first & 0x8000:
        return ((first & 0x7FFF) << 16) | u16(data, pos + 2), pos + 4
    return first, pos + 2


def read_string_pool(data: bytes | bytearray, chunk_off: int) -> list[str]:
    string_count = u32(data, chunk_off + 8)
    flags = u32(data, chunk_off + 16)
    strings_start = u32(data, chunk_off + 20)
    utf8 = bool(flags & 0x100)
    offsets_start = chunk_off + 28
    out: list[str] = []
    for idx in range(string_count):
        rel = u32(data, offsets_start + idx * 4)
        pos = chunk_off + strings_start + rel
        if utf8:
            _, pos = read_length8(data, pos)
            byte_len, pos = read_length8(data, pos)
            out.append(bytes(data[pos:pos + byte_len]).decode("utf-8", errors="replace"))
        else:
            char_len, pos = read_length16(data, pos)
            out.append(bytes(data[pos:pos + char_len * 2]).decode("utf-16le", errors="replace"))
    return out


def patch_manifest(manifest: bytes) -> bytes:
    if len(manifest) < 8 or u16(manifest, 0) != 0x0003:
        raise ValueError("AndroidManifest.xml is not binary Android XML")
    data = bytearray(manifest)
    total_size = u32(data, 4)
    if total_size > len(data):
        raise ValueError("Manifest chunk size exceeds file length")

    strings: list[str] = []
    pos = u16(data, 2)
    while pos + 8 <= total_size:
        chunk_type = u16(data, pos)
        chunk_size = u32(data, pos + 4)
        if chunk_size < 8 or pos + chunk_size > total_size:
            raise ValueError(f"Invalid manifest chunk at offset {pos}")
        if chunk_type == 0x0001:
            strings = read_string_pool(data, pos)
        pos += chunk_size
    if not strings:
        raise ValueError("Manifest string pool was not found")

    code_count = 0
    pos = u16(data, 2)
    while pos + 8 <= total_size:
        chunk_type = u16(data, pos)
        header_size = u16(data, pos + 2)
        chunk_size = u32(data, pos + 4)
        if chunk_type == 0x0102:  # RES_XML_START_ELEMENT_TYPE
            if header_size < 16 or chunk_size < header_size + 20:
                raise ValueError("Malformed start-element manifest chunk")
            ext = pos + 16
            element_name_idx = u32(data, ext + 4)
            element_name = strings[element_name_idx] if element_name_idx < len(strings) else ""
            attr_start = u16(data, ext + 8)
            attr_size = u16(data, ext + 10)
            attr_count = u16(data, ext + 12)
            if attr_size < 20:
                raise ValueError("Unsupported Android XML attribute size")
            if element_name == "manifest":
                attrs = ext + attr_start
                for i in range(attr_count):
                    off = attrs + i * attr_size
                    name_idx = u32(data, off + 4)
                    name = strings[name_idx] if name_idx < len(strings) else ""
                    if name == "versionCode":
                        value_type = data[off + 15]
                        value = u32(data, off + 16)
                        if value_type not in (0x10, 0x11) or value != OLD_CODE:
                            raise ValueError(f"Expected manifest versionCode {OLD_CODE}; got type={value_type:#x}, value={value}")
                        put_u32(data, off + 16, NEW_CODE)
                        code_count += 1
        pos += chunk_size
    if code_count != 1:
        raise ValueError(f"Expected exactly one manifest versionCode; found {code_count}")

    old_utf16 = OLD_NAME.encode("utf-16le")
    new_utf16 = NEW_NAME.encode("utf-16le")
    occurrences = data.count(old_utf16)
    if occurrences != 1:
        raise ValueError(f"Expected one UTF-16 {OLD_NAME} manifest string; found {occurrences}")
    at = data.index(old_utf16)
    if len(old_utf16) != len(new_utf16):
        raise ValueError("Version name replacement must preserve binary string length")
    data[at:at + len(old_utf16)] = new_utf16
    return bytes(data)


def patch_html(html: str) -> str:
    count = html.count(OLD_GUARD)
    if count != 1:
        raise ValueError(f"Expected exactly one old update-guard marker; found {count}")
    if "function parseVersion(tag)" not in html or "if(latest<=CURRENT_VERSION_CODE)return;" not in html:
        raise ValueError("Expected update-check logic was not found; refusing unsafe patch")
    patched = html.replace(OLD_GUARD, NEW_GUARD, 1)
    if patched.count(NEW_GUARD) != 1:
        raise ValueError("New update-guard marker failed verification")
    if OLD_GUARD in patched:
        raise ValueError("Old update-guard marker remains in HTML")
    return patched


def is_signature_file(name: str) -> bool:
    upper = name.upper()
    return upper.startswith("META-INF/") and upper.endswith((".RSA", ".DSA", ".EC", ".SF", "MANIFEST.MF"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-apk", required=True, type=Path)
    parser.add_argument("--output-apk", required=True, type=Path)
    args = parser.parse_args()
    if not args.input_apk.is_file():
        raise SystemExit(f"Input APK not found: {args.input_apk}")
    args.output_apk.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(args.input_apk, "r") as src:
        bad = src.testzip()
        if bad:
            raise SystemExit(f"Input APK ZIP integrity failure: {bad}")
        required = {"AndroidManifest.xml", "assets/index.html"}
        missing = required - set(src.namelist())
        if missing:
            raise SystemExit("V235 APK missing required entries: " + ", ".join(sorted(missing)))
        original_manifest = src.read("AndroidManifest.xml")
        original_html = src.read("assets/index.html").decode("utf-8")
        new_manifest = patch_manifest(original_manifest)
        new_html = patch_html(original_html)

        with zipfile.ZipFile(args.output_apk, "w", allowZip64=True) as dst:
            dst.comment = src.comment
            for info in src.infolist():
                if is_signature_file(info.filename):
                    continue
                if info.filename == "AndroidManifest.xml":
                    payload = new_manifest
                elif info.filename == "assets/index.html":
                    payload = new_html.encode("utf-8")
                else:
                    payload = src.read(info.filename)
                clone = zipfile.ZipInfo(info.filename, info.date_time)
                clone.compress_type = info.compress_type
                clone.comment = info.comment
                clone.extra = info.extra
                clone.internal_attr = info.internal_attr
                clone.external_attr = info.external_attr
                clone.create_system = info.create_system
                dst.writestr(clone, payload, compress_type=info.compress_type,
                             compresslevel=6 if info.compress_type == zipfile.ZIP_DEFLATED else None)

    with zipfile.ZipFile(args.output_apk, "r") as check:
        bad = check.testzip()
        if bad:
            raise SystemExit(f"Patched APK ZIP integrity failure: {bad}")
        html_check = check.read("assets/index.html").decode("utf-8")
        manifest_check = check.read("AndroidManifest.xml")
        if NEW_GUARD not in html_check or OLD_GUARD in html_check:
            raise SystemExit("Update guard verification failed")
        if manifest_check == original_manifest:
            raise SystemExit("Android manifest unexpectedly unchanged")
        if manifest_check.count(NEW_NAME.encode("utf-16le")) != 1:
            raise SystemExit("Manifest versionName verification failed")
    print(f"PASS: patched APK for v{NEW_NAME}: {args.output_apk} ({args.output_apk.stat().st_size:,} bytes)")
    print("PASS: embedded update guard and Android manifest version are synchronized.")
    print("NOTE: output is unsigned; CI must zipalign and sign with the existing release key.")

if __name__ == "__main__":
    main()
