/* SQ233_RUNTIME_PATCH: SurveyQuant v1.0.233 runtime hardening.
 * This script is appended after the V232 application scripts by SQ233_PATCH_APK.py.
 */
(function (root) {
  'use strict';

  const doc = root.document;
  const oldDropFilesMerge = root.dropFilesMerge;
  const CAD_ENGINE_SCRIPT_ID = 'sq176-cad-engine';

  function showProgress(message) {
    const progress = doc && doc.getElementById('dropFilesProgress');
    if (progress) {
      progress.style.display = 'block';
      progress.textContent = message;
    }
  }

  function containsAscii(bytes, needle) {
    if (!(bytes instanceof Uint8Array) || !needle) return false;
    const first = needle.charCodeAt(0);
    let at = 0;
    while ((at = bytes.indexOf(first, at)) !== -1) {
      let match = true;
      for (let i = 1; i < needle.length; i++) {
        if (bytes[at + i] !== needle.charCodeAt(i)) { match = false; break; }
      }
      if (match) return true;
      at++;
    }
    return false;
  }

  function validateRawDxf(bytes, fileName) {
    if (!(bytes instanceof Uint8Array) || bytes.length < 32) {
      throw new Error('ملف DXF فارغ أو أقصر من أن يكون لوحة صالحة: ' + fileName);
    }
    if (!containsAscii(bytes, 'SECTION') || !containsAscii(bytes, 'ENTITIES')) {
      throw new Error('ملف DXF لا يحتوي على SECTION/ENTITIES: ' + fileName);
    }
    const tail = new TextDecoder('windows-1252').decode(bytes.subarray(Math.max(0, bytes.length - 128))).trim();
    if (!tail.endsWith('EOF')) throw new Error('ملف DXF لا ينتهي بعلامة EOF: ' + fileName);
    return bytes;
  }

  function timeoutForSize(file, baseMs) {
    const mb = Math.max(0, Number(file && file.size) || 0) / 1048576;
    return Math.max(baseMs || 120000, Math.min(600000, (baseMs || 120000) + Math.ceil(mb * 9000)));
  }

  async function readRawCad(file, label) {
    showProgress('⏳ قراءة ' + label + ': ' + file.name + ' ...');
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (!bytes.length) throw new Error('الملف فارغ أو تعذر قراءته: ' + file.name);
    if (/\.dxf$/i.test(file.name || '')) return { bytes: validateRawDxf(bytes, file.name), format: 'DXF' };
    if (!/\.dwg$/i.test(file.name || '')) throw new Error('الملف يجب أن يكون DWG أو DXF: ' + file.name);
    if (typeof root.parseFile !== 'function') throw new Error('محرك DWG غير متاح.');

    // The input ArrayBuffer is transferred to the existing DWG worker. V233's
    // parseFile patch avoids cloning it, and the worker returns only converted DXF.
    const model = await root.parseFile(file, {
      rawOnly: true,
      conversionOnly: true,
      retainRawDWG: false,
      projectionSource: true,
      sourceBytes: bytes,
      sq233TransferInput: true,
      sq233RequireWorker: true,
      dwgTimeoutMs: timeoutForSize(file, 120000)
    });
    const dxf = model && model.rawDXFBytes instanceof Uint8Array
      ? model.rawDXFBytes
      : model && model.rawDXFBytes ? new Uint8Array(model.rawDXFBytes) : null;
    if (!dxf || !dxf.length) throw new Error('لم ينتج تحويل DWG بيانات DXF صالحة: ' + file.name);
    return { bytes: validateRawDxf(dxf, file.name), format: 'DWG→DXF' };
  }

  function mergeWorkerSource(engineSource) {
    return engineSource + '\n;(()=>{\n' +
      'self.onmessage=function(event){\n' +
      ' const data=event.data||{};\n' +
      ' try{\n' +
      '  const engine=self.SurveyQuantCAD176||self.SurveyQuantCAD177;\n' +
      '  if(!engine||typeof engine.mergeRawDxfBoards!=="function")throw new Error("محرك الدمج الخام غير متاح داخل عامل المعالجة.");\n' +
      '  const target=new Uint8Array(data.targetBuffer),source=new Uint8Array(data.sourceBuffer);\n' +
      '  if(engine.fingerprintBytes&&engine.fingerprintBytes(target)===engine.fingerprintBytes(source))throw new Error("محتوى الملفين متطابق. اختر لوحتين مختلفتين.");\n' +
      '  const merged=engine.mergeRawDxfBoards(target,source);\n' +
      '  if(!merged||!merged.bytes||!merged.bytes.length||!merged.importedEntities)throw new Error("لم ينتج الدمج أي كيانات CAD.");\n' +
      '  const bytes=merged.bytes instanceof Uint8Array?merged.bytes:new Uint8Array(merged.bytes);\n' +
      '  const exact=bytes.byteOffset===0&&bytes.byteLength===bytes.buffer.byteLength?bytes:new Uint8Array(bytes);\n' +
      '  self.postMessage({ok:true,buffer:exact.buffer,importedEntities:merged.importedEntities,importedBlocks:merged.importedBlocks,importedLayers:merged.importedLayers,layerZeroConflict:!!merged.layerZeroConflict,droppedExternalReferences:merged.droppedExternalReferences||0,sourceEntitiesBytes:merged.sourceEntitiesBytes||0,outputAcadVersion:merged.outputAcadVersion||""},[exact.buffer]);\n' +
      ' }catch(error){self.postMessage({ok:false,error:String(error&&error.message||error||"فشل دمج اللوحتين.")});}\n' +
      '};\n' +
      '})();';
  }

  async function mergeOnWorker(targetBytes, sourceBytes) {
    const engineTag = doc.getElementById(CAD_ENGINE_SCRIPT_ID);
    const engineSource = engineTag && (engineTag.textContent || engineTag.innerText || '');
    if (!engineSource || engineSource.length < 10000) {
      throw new Error('تعذر تجهيز محرك دمج CAD داخل عامل المعالجة. لم يتم تشغيل دمج متزامن على واجهة التطبيق.');
    }
    if (typeof root.Worker !== 'function' || typeof root.Blob !== 'function' || !root.URL || typeof root.URL.createObjectURL !== 'function') {
      throw new Error('بيئة Android WebView لا توفر Web Worker/Blob آمنًا. حدّث Android System WebView أو Chrome ثم أعد المحاولة. تم إيقاف الدمج بدل تجميد التطبيق.');
    }

    const workerBlob = new root.Blob([mergeWorkerSource(engineSource)], { type: 'text/javascript' });
    const workerUrl = root.URL.createObjectURL(workerBlob);
    let worker;
    try { worker = new root.Worker(workerUrl); }
    catch (error) { try { root.URL.revokeObjectURL(workerUrl); } catch (_) {} throw new Error('تعذر إنشاء عامل دمج CAD: ' + String(error && error.message || error)); }
    const totalMb = (targetBytes.byteLength + sourceBytes.byteLength) / 1048576;
    const timeoutMs = Math.max(180000, Math.min(600000, 180000 + Math.ceil(totalMb * 7000)));

    return await new Promise((resolve, reject) => {
      let settled = false;
      const finish = (error, result) => {
        if (settled) return;
        settled = true;
        root.clearTimeout(timer);
        worker.onmessage = null;
        worker.onerror = null;
        try { worker.terminate(); } catch (_) {}
        try { root.URL.revokeObjectURL(workerUrl); } catch (_) {}
        if (error) reject(error); else resolve(result);
      };
      const timer = root.setTimeout(() => finish(new Error('تجاوز دمج اللوحتين المهلة الآمنة (' + Math.round(timeoutMs / 1000) + ' ثانية). أُوقف عامل المعالجة دون تجميد واجهة التطبيق.')), timeoutMs);
      worker.onmessage = event => {
        const message = event.data || {};
        if (!message.ok) return finish(new Error(message.error || 'فشل دمج اللوحتين.'));
        if (!(message.buffer instanceof ArrayBuffer) || !message.buffer.byteLength) return finish(new Error('عامل الدمج أعاد ملفًا فارغًا.'));
        finish(null, {
          bytes: new Uint8Array(message.buffer),
          importedEntities: Number(message.importedEntities) || 0,
          importedBlocks: Number(message.importedBlocks) || 0,
          importedLayers: Number(message.importedLayers) || 0,
          layerZeroConflict: !!message.layerZeroConflict,
          droppedExternalReferences: Number(message.droppedExternalReferences) || 0,
          sourceEntitiesBytes: Number(message.sourceEntitiesBytes) || 0,
          outputAcadVersion: String(message.outputAcadVersion || '')
        });
      };
      worker.onerror = event => finish(new Error('تعطل عامل دمج CAD: ' + String(event && (event.message || event.error) || 'خطأ غير معروف')));
      try {
        const targetBuffer = targetBytes.buffer;
        const sourceBuffer = sourceBytes.buffer;
        if (targetBuffer === sourceBuffer) throw new Error('تعذر فصل ذاكرة اللوحتين للمعالجة الآمنة.');
        // Transfer ownership instead of cloning 15 MB + 12 MB buffers on the UI thread.
        worker.postMessage({ targetBuffer, sourceBuffer }, [targetBuffer, sourceBuffer]);
      } catch (error) {
        finish(new Error('لم يبدأ عامل الدمج: ' + String(error && error.message || error)));
      }
    });
  }

  function isCadFile(file) { return !!file && /\.(?:dxf|dwg)$/i.test(String(file.name || '')); }

  root.dropFilesMerge = async function sq233DropFilesMerge() {
    const sourceInput = doc.getElementById('dropSurveyFiles');
    const targetInput = doc.getElementById('dropCadFile');
    const sourceFile = sourceInput && sourceInput.files && sourceInput.files[0];
    const targetFile = targetInput && targetInput.files && targetInput.files[0];
    // Preserve the original workflow for point/text files. The optimized path below
    // specifically handles full CAD-to-CAD overlays, including DWG + DWG.
    if (!isCadFile(sourceFile) || !isCadFile(targetFile)) {
      if (typeof oldDropFilesMerge === 'function') return oldDropFilesMerge.apply(this, arguments);
      throw new Error('وظيفة إسقاط الملفات الأصلية غير متاحة.');
    }
    if (root.__SQ233_DROP_BUSY__) return;
    root.__SQ233_DROP_BUSY__ = true;
    const progress = doc.getElementById('dropFilesProgress');
    const results = doc.getElementById('dropFilesResults');
    const summary = doc.getElementById('dropFilesSummary');
    let stage = 'تهيئة الدمج';
    try {
      droppedDXF = '';
      if (results) results.style.display = 'none';
      stage = 'قراءة اللوحة المصدر';
      const source = await readRawCad(sourceFile, 'اللوحة المصدر');
      stage = 'قراءة اللوحة المرجعية';
      const target = await readRawCad(targetFile, 'اللوحة المرجعية');
      stage = 'دمج سجلات CAD والطبقات والبلوكات داخل عامل مستقل';
      showProgress('⚙️ جاري الدمج في الخلفية. تظل واجهة التطبيق قابلة للاستخدام...');
      const merged = await mergeOnWorker(target.bytes, source.bytes);
      stage = 'فحص DXF الناتج';
      const output = validateRawDxf(merged.bytes, 'اللوحة الناتجة');
      droppedDXF = output;
      if (summary) {
        const esc = typeof root.escapeHtml === 'function' ? root.escapeHtml : value => String(value);
        summary.innerHTML = 'تم دمج <b>' + esc(sourceFile.name) + '</b> فوق <b>' + esc(targetFile.name) + '</b>.<br>' +
          'العناصر: <b>' + merged.importedEntities.toLocaleString() + '</b> | البلوكات: <b>' + merged.importedBlocks.toLocaleString() + '</b> | الطبقات: <b>' + merged.importedLayers.toLocaleString() + '</b>.<br>' +
          'تمت قراءة DWG مرة واحدة ونقل البايتات إلى عامل مستقل دون نسخ احتياطي إضافي على واجهة التطبيق.' +
          (merged.layerZeroConflict ? '<br>تم الاحتفاظ بتعريف Layer 0 للمرجع وربط عناصر المصدر به.' : '') +
          (merged.droppedExternalReferences ? '<br>مراجع خارجية غير مرئية تم فصلها لتجنب روابط تالفة: ' + merged.droppedExternalReferences : '');
      }
      if (results) results.style.display = 'block';
      showProgress('✅ اكتمل دمج اللوحتين بنجاح. يمكنك تنزيل DXF الناتج.');
    } catch (error) {
      droppedDXF = '';
      console.error('[SQ233] CAD overlay failed at ' + stage, error);
      const message = 'تعذر إسقاط اللوحتين.\nالمرحلة: ' + stage + '\nالسبب: ' + String(error && error.message || error);
      if (typeof root.alert === 'function') root.alert(message);
    } finally {
      root.__SQ233_DROP_BUSY__ = false;
      if (progress) root.setTimeout(() => { progress.style.display = 'none'; }, 1500);
    }
  };

  // Keep a bounded diagnostic trail for JavaScript failures. Native Android/OOM
  // crashes still require Android logcat and cannot be intercepted by page JS.
  const LOG_KEY = 'surveyquant.runtime.errors.v1';
  function saveRuntimeError(type, message) {
    try {
      const list = JSON.parse(root.localStorage.getItem(LOG_KEY) || '[]');
      list.push({ at: new Date().toISOString(), type: String(type).slice(0, 40), message: String(message).slice(0, 700) });
      root.localStorage.setItem(LOG_KEY, JSON.stringify(list.slice(-20)));
    } catch (_) {}
  }
  if (!root.__SQ233_ERROR_LOGGER__) {
    root.__SQ233_ERROR_LOGGER__ = true;
    root.addEventListener('error', event => saveRuntimeError('window.error', event && (event.message || event.error && event.error.message) || 'unknown'));
    root.addEventListener('unhandledrejection', event => saveRuntimeError('unhandledrejection', event && event.reason && (event.reason.stack || event.reason.message) || event && event.reason || 'unknown'));
  }
  root.SurveyQuantV233Diagnostics = {
    getErrors: () => { try { return JSON.parse(root.localStorage.getItem(LOG_KEY) || '[]'); } catch (_) { return []; } },
    clearErrors: () => { try { root.localStorage.removeItem(LOG_KEY); return true; } catch (_) { return false; } }
  };
})(window);
