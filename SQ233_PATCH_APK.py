#!/usr/bin/env python3
"""Patch the signed V232 application into an unsigned V233 APK.

The final APK must be aligned and signed in GitHub Actions with the same
release keystore as V232. Existing ZIP signature files are deliberately removed.
"""
from __future__ import annotations

import argparse
import re
import struct
import zipfile
from pathlib import Path


def _u16(data: bytes, off: int) -> int:
    return struct.unpack_from('<H', data, off)[0]


def _u32(data: bytes, off: int) -> int:
    return struct.unpack_from('<I', data, off)[0]


def _put_u32(data: bytearray, off: int, value: int) -> None:
    struct.pack_into('<I', data, off, value)


def _length8(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    if first & 0x80:
        return ((first & 0x7F) << 8) | data[pos + 1], pos + 2
    return first, pos + 1


def _length16(data: bytes, pos: int) -> tuple[int, int]:
    first = _u16(data, pos)
    if first & 0x8000:
        return ((first & 0x7FFF) << 16) | _u16(data, pos + 2), pos + 4
    return first, pos + 2


def read_string_pool(data: bytes, chunk_off: int) -> list[str]:
    string_count = _u32(data, chunk_off + 8)
    flags = _u32(data, chunk_off + 16)
    strings_start = _u32(data, chunk_off + 20)
    utf8 = bool(flags & 0x100)
    offsets_start = chunk_off + 28
    out: list[str] = []
    for idx in range(string_count):
        rel = _u32(data, offsets_start + idx * 4)
        pos = chunk_off + strings_start + rel
        if utf8:
            _, pos = _length8(data, pos)
            byte_len, pos = _length8(data, pos)
            out.append(data[pos:pos + byte_len].decode('utf-8', errors='replace'))
        else:
            char_len, pos = _length16(data, pos)
            out.append(data[pos:pos + char_len * 2].decode('utf-16le', errors='replace'))
    return out


def patch_manifest(manifest: bytes) -> bytes:
    if len(manifest) < 8 or _u16(manifest, 0) != 0x0003:
        raise ValueError('AndroidManifest.xml is not binary Android XML')
    data = bytearray(manifest)
    total_size = _u32(data, 4)
    if total_size > len(data):
        raise ValueError('AndroidManifest.xml chunk size exceeds file length')
    strings: list[str] = []
    string_pool_off = None
    pos = _u16(data, 2)
    while pos + 8 <= total_size:
        typ = _u16(data, pos)
        header_size = _u16(data, pos + 2)
        chunk_size = _u32(data, pos + 4)
        if chunk_size < 8 or pos + chunk_size > total_size:
            raise ValueError(f'Invalid manifest chunk at {pos}')
        if typ == 0x0001:
            strings = read_string_pool(bytes(data), pos)
            string_pool_off = pos
        pos += chunk_size
    if string_pool_off is None:
        raise ValueError('Manifest string pool not found')

    changed_code = False
    pos = _u16(data, 2)
    while pos + 8 <= total_size:
        typ = _u16(data, pos)
        header_size = _u16(data, pos + 2)
        chunk_size = _u32(data, pos + 4)
        if typ == 0x0102:  # RES_XML_START_ELEMENT_TYPE
            if header_size < 16 or chunk_size < header_size + 20:
                raise ValueError('Malformed start-element manifest chunk')
            attr_ext = pos + 16
            attr_start = _u16(data, attr_ext + 8)
            attr_size = _u16(data, attr_ext + 10)
            attr_count = _u16(data, attr_ext + 12)
            if attr_size < 20:
                raise ValueError('Unsupported Android XML attribute size')
            attrs = attr_ext + attr_start
            for i in range(attr_count):
                off = attrs + i * attr_size
                name_idx = _u32(data, off + 4)
                name = strings[name_idx] if name_idx < len(strings) else ''
                if name == 'versionCode':
                    value_type = data[off + 15]
                    if value_type not in (0x10, 0x11):
                        raise ValueError('versionCode is not an integer typed value')
                    _put_u32(data, off + 16, 233)
                    changed_code = True
        pos += chunk_size

    if not changed_code:
        raise ValueError('Could not locate android:versionCode in manifest')
    # versionName is a fixed-length replacement (1.0.232 -> 1.0.233).
    old = '1.0.232'.encode('utf-16le')
    new = '1.0.233'.encode('utf-16le')
    if data.count(old) != 1:
        raise ValueError(f'Expected one UTF-16 versionName string, found {data.count(old)}')
    at = data.index(old)
    data[at:at + len(old)] = new
    return bytes(data)


def patch_html(html: str, runtime_js: str) -> str:
    replacements = [
        (
            'if(supplied instanceof Uint8Array)buffer=supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength);',
            'if(supplied instanceof Uint8Array)buffer=options.sq233TransferInput&&supplied.byteOffset===0&&supplied.byteLength===supplied.buffer.byteLength?supplied.buffer:supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength);'
        ),
        (
            'else if(supplied instanceof ArrayBuffer)buffer=supplied.slice(0);',
            'else if(supplied instanceof ArrayBuffer)buffer=options.sq233TransferInput?supplied:supplied.slice(0);'
        ),
        (
            'else if(ArrayBuffer.isView(supplied))buffer=supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength);',
            'else if(ArrayBuffer.isView(supplied))buffer=options.sq233TransferInput&&supplied.byteOffset===0&&supplied.byteLength===supplied.buffer.byteLength?supplied.buffer:supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength);'
        ),
        (
            'if(supplied instanceof Uint8Array)sourceBytes=supplied.slice();',
            'if(supplied instanceof Uint8Array)sourceBytes=options.sq233TransferInput&&supplied.byteOffset===0&&supplied.byteLength===supplied.buffer.byteLength?supplied:supplied.slice();'
        ),
        (
            'else if(supplied instanceof ArrayBuffer)sourceBytes=new Uint8Array(supplied.slice(0));',
            'else if(supplied instanceof ArrayBuffer)sourceBytes=new Uint8Array(options.sq233TransferInput?supplied:supplied.slice(0));'
        ),
        (
            'else if(ArrayBuffer.isView(supplied))sourceBytes=new Uint8Array(supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength));',
            'else if(ArrayBuffer.isView(supplied))sourceBytes=options.sq233TransferInput&&supplied.byteOffset===0&&supplied.byteLength===supplied.buffer.byteLength?new Uint8Array(supplied.buffer):new Uint8Array(supplied.buffer.slice(supplied.byteOffset,supplied.byteOffset+supplied.byteLength));'
        ),
        (
            '  const workerModel=await sqParseDwgInWorker(file,options.unlimitedCadRead?0:90000,options);\n  if(workerModel)return workerModel;',
            '  const workerTimeoutMs=Number(options.dwgTimeoutMs)>0?Number(options.dwgTimeoutMs):Math.max(120000,Math.min(600000,120000+Math.ceil(((Number(file.size)||sourceBytes.byteLength)/1048576)*9000)));\n  const workerModel=await sqParseDwgInWorker(file,workerTimeoutMs,options);\n  if(workerModel)return workerModel;\n  if(options.sq233RequireWorker)throw new Error("لم يتمكن Android WebView من تشغيل عامل قراءة DWG. تم إيقاف المعالجة بدل تجميد الواجهة؛ حدّث Android System WebView ثم أعد المحاولة.");\n  if(options.sq233TransferInput&&sourceBytes.byteLength===0)sourceBytes=new Uint8Array(await file.arrayBuffer());'
        ),
    ]
    for old, new in replacements:
        count = html.count(old)
        if count != 1:
            raise ValueError(f'HTML anchor must occur exactly once, found {count}: {old[:100]}')
        html = html.replace(old, new, 1)

    # The router is delegated at document level. Give Traverse an explicit,
    # stable route instead of depending only on its inline click listener.
    old = " 'sq177-home-data-export':'sq177DataExportCard'\n};"
    new = " 'sq177-home-data-export':'sq177DataExportCard',\n 'sq232-home-traverse':'traverseCard'\n};"
    if html.count(old) != 1:
        raise ValueError('Could not locate V230 BUTTON_TARGETS map')
    html = html.replace(old, new, 1)
    old = " 'sq177DataExportCard':'id-point'\n};"
    new = " 'sq177DataExportCard':'id-point',\n 'traverseCard':'traverse'\n};"
    if html.count(old) != 1:
        raise ValueError('Could not locate V230 EXPECTED route map')
    html = html.replace(old, new, 1)

    # Inject the retryable Traverse registration logic into the original project
    # source, preserving the rest of the calculation/export implementation.
    marker = '<script id="sq232-traverse-project">'
    if html.count(marker) != 1:
        raise ValueError('Could not locate the embedded Traverse project script')
    start = html.index(marker) + len(marker)
    end = html.index('</script>', start)
    traverse = html[start:end]
    traverse = traverse.replace('const CURRENT_VERSION_CODE = 1000232;', 'const CURRENT_VERSION_CODE = 1000233;', 1)
    if 'const CURRENT_VERSION_CODE = 1000233;' not in traverse:
        raise ValueError('Traverse version marker not updated')
    insert_start = traverse.index('  function insertProject() {')
    insert_end = traverse.index('  function bindControls() {', insert_start)
    new_insert = '''  let sq233ProjectInsertObserver = null;
  let sq233ProjectInsertTimer = null;
  let sq233ProjectInsertAttempts = 0;

  function insertProject() {
    const container = doc.querySelector('.container');
    const menu = doc.querySelector('#homeMenu .home-menu');
    if (!container || !menu) return false;

    let button = $('sq232-home-traverse');
    if (!button) {
      button = doc.createElement('button');
      button.type = 'button'; button.id = 'sq232-home-traverse';
      button.className = 'menu-btn sq232-traverse-btn';
      button.setAttribute('aria-label', 'مشروع الترافيرس'); button.title = 'مشروع الترافيرس';
      const img = doc.createElement('img'); img.src = './project-icons/TRAVERSE.jpg';
      img.alt = 'مشروع الترافيرس'; img.className = 'sq232-home-icon';
      img.loading = 'lazy'; img.decoding = 'async'; button.appendChild(img);
    }
    if (button.parentElement !== menu) menu.appendChild(button);
    if (!button.dataset.sq233Bound) {
      button.addEventListener('click', () => {
        if (typeof root.openProjectPage === 'function') root.openProjectPage('traverseCard');
      });
      button.dataset.sq233Bound = '1';
    }

    let card = $('traverseCard');
    if (!card) {
      card = doc.createElement('div');
      card.className = 'card project-card'; card.id = 'traverseCard';
      card.innerHTML = cardMarkup();
    }
    if (card.parentElement !== container) container.appendChild(card);
    const heading = card.querySelector('h3');
    if (heading && !heading.querySelector('.sq233-title-icon')) {
      const hIcon = doc.createElement('img'); hIcon.src = './project-icons/TRAVERSE.jpg';
      hIcon.alt = ''; hIcon.className = 'sq233-title-icon'; hIcon.loading = 'lazy';
      hIcon.style.cssText = 'width:62px;height:62px;object-fit:contain;border-radius:10px';
      heading.insertBefore(hIcon, heading.firstChild);
    }
    bindControls(); loadProjectSettings();
    return !!heading;
  }

  function ensureProjectInserted() {
    if (insertProject()) return true;
    if (sq233ProjectInsertObserver || sq233ProjectInsertTimer) return false;
    const retry = () => {
      sq233ProjectInsertAttempts++;
      if (insertProject() || sq233ProjectInsertAttempts >= 240) {
        if (sq233ProjectInsertTimer) root.clearInterval(sq233ProjectInsertTimer);
        sq233ProjectInsertTimer = null;
        if (sq233ProjectInsertObserver) sq233ProjectInsertObserver.disconnect();
        sq233ProjectInsertObserver = null;
      }
    };
    const observedRoot = doc.documentElement || doc.body;
    if (observedRoot && typeof root.MutationObserver === 'function') {
      sq233ProjectInsertObserver = new root.MutationObserver(retry);
      sq233ProjectInsertObserver.observe(observedRoot, { childList: true, subtree: true });
    }
    sq233ProjectInsertTimer = root.setInterval(retry, 250);
    retry();
    return false;
  }

'''
    traverse = traverse[:insert_start] + new_insert + traverse[insert_end:]
    old_init = '  function init() {\n    addStyles();insertProject();installLevelByLayerButton();'
    new_init = '  function init() {\n    addStyles();ensureProjectInserted();installLevelByLayerButton();'
    if traverse.count(old_init) != 1:
        raise ValueError('Could not patch Traverse init() to retry insertion')
    traverse = traverse.replace(old_init, new_init, 1)
    old_api = '  root.SurveyQuantV232 = {'
    if traverse.count(old_api) != 1:
        raise ValueError('Could not locate Traverse API export')
    traverse = traverse.replace(old_api, '  root.SurveyQuantV232 = root.SurveyQuantV233 = {', 1)
    traverse = traverse.replace('marker:\'SQ232_TRAVERSE_PROJECT_BOWDITCH_LEVEL_BY_LAYER\'', 'marker:\'SQ233_TRAVERSE_PROJECT_RETRY_INSERTION_BOWDITCH_LEVEL_BY_LAYER\'', 1)
    html = html[:start] + traverse + html[end:]

    # Add off-main-thread merge runtime once, after all V232 engine/router scripts.
    inject = '\n<script id="sq233-runtime-hardening">\n' + runtime_js + '\n</script>\n'
    if 'SQ233_RUNTIME_PATCH' in html:
        raise ValueError('SQ233 runtime patch is already present')
    body_end = html.lower().rfind('</body>')
    if body_end < 0:
        raise ValueError('APK HTML has no closing body tag')
    html = html[:body_end] + inject + html[body_end:]
    return html


def is_signature_file(name: str) -> bool:
    upper = name.upper()
    return upper.startswith('META-INF/') and upper.endswith(('.RSA', '.DSA', '.EC', '.SF', 'MANIFEST.MF'))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--input-apk', required=True, type=Path)
    parser.add_argument('--output-apk', required=True, type=Path)
    parser.add_argument('--runtime-js', required=True, type=Path)
    args = parser.parse_args()
    if not args.input_apk.is_file() or not args.runtime_js.is_file():
        raise SystemExit('Missing input APK or runtime JS')

    args.output_apk.parent.mkdir(parents=True, exist_ok=True)
    runtime = args.runtime_js.read_text(encoding='utf-8')
    if 'SQ233_RUNTIME_PATCH' not in runtime:
        raise SystemExit('Runtime patch marker is missing')

    with zipfile.ZipFile(args.input_apk, 'r') as src:
        bad = src.testzip()
        if bad:
            raise SystemExit(f'Input APK ZIP integrity failure: {bad}')
        names = set(src.namelist())
        required = {'assets/index.html', 'assets/xlsx.full.min.js', 'assets/project-icons/TRAVERSE.jpg', 'AndroidManifest.xml'}
        missing = required - names
        if missing:
            raise SystemExit('V232 base APK is missing required files: ' + ', '.join(sorted(missing)))

        html = src.read('assets/index.html').decode('utf-8')
        patched_html = patch_html(html, runtime)
        original_manifest = src.read('AndroidManifest.xml')
        manifest = patch_manifest(original_manifest)

        with zipfile.ZipFile(args.output_apk, 'w', allowZip64=True) as dst:
            dst.comment = src.comment
            for info in src.infolist():
                if is_signature_file(info.filename):
                    continue
                if info.filename == 'assets/index.html':
                    data = patched_html.encode('utf-8')
                elif info.filename == 'AndroidManifest.xml':
                    data = manifest
                else:
                    data = src.read(info.filename)
                clone = zipfile.ZipInfo(info.filename, info.date_time)
                clone.compress_type = info.compress_type
                clone.comment = info.comment
                clone.extra = info.extra
                clone.internal_attr = info.internal_attr
                clone.external_attr = info.external_attr
                clone.create_system = info.create_system
                dst.writestr(clone, data, compress_type=info.compress_type, compresslevel=6 if info.compress_type == zipfile.ZIP_DEFLATED else None)

    with zipfile.ZipFile(args.output_apk, 'r') as check:
        bad = check.testzip()
        if bad:
            raise SystemExit(f'Patched APK ZIP integrity failure: {bad}')
        html2 = check.read('assets/index.html').decode('utf-8')
        manifest2 = check.read('AndroidManifest.xml')
        if 'SQ233_RUNTIME_PATCH' not in html2 or '1000233' not in html2:
            raise SystemExit('V233 runtime/version marker missing after APK patch')
        if manifest2 == original_manifest:
            raise SystemExit('Manifest unexpectedly unchanged')
    print(f'PASS: created unsigned V233 APK: {args.output_apk} ({args.output_apk.stat().st_size:,} bytes)')
    print('NOTE: final APK must be zipaligned and signed with the existing SurveyQuant release keystore in GitHub Actions.')


if __name__ == '__main__':
    main()
