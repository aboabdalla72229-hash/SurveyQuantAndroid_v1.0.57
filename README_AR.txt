SurveyQuant v1.0.236 - إصلاح طلب التحديث المتكرر

سبب المشكلة المؤكد:
ملف AndroidManifest في APK v1.0.235 يحمل versionCode=235 وversionName=1.0.235، لكن كود فحص التحديث داخل assets/index.html ما زال يعلن CURRENT_VERSION_CODE=1000234. دالة parseVersion تحول v1.0.235 إلى 1000235، لذلك يعتبر التطبيق نفسه أقدم ويعرض التحديث الإلزامي.

الحل:
إنتاج v1.0.236 من APK v1.0.235 الناجح دون إعادة بناء أو تغيير محرك CAD. يتم تعديل:
- Android versionCode: 235 -> 236
- Android versionName: 1.0.235 -> 1.0.236
- CURRENT_VERSION_CODE: 1000234 -> 1000236

الملفات ومواقعها داخل المستودع:
1) SQ236_SELF_UPDATE_FIX.py                       (جذر المستودع)
2) SQ236_UPDATE_GUARD_TEST.js                    (جذر المستودع)
3) .github/scripts/sq236-emulator-test.sh        (مسار scripts)
4) .github/workflows/build-v236-self-update-fix.yml (مسار workflows)

ارفع الملفات الأربعة مع الحفاظ على المسارات كما هي. ارفعها في commit واحد أو ارفع الملفات الثلاثة الأولى ثم workflow أخيرًا. رفع workflow سيشغّل GitHub Actions تلقائيًا.

مصدر APK الأساسي:
Artifact المقبول من التشغيل 49751425195 بالاسم:
SurveyQuant-v1.0.235-APK-PATCH-CANDIDATE
والـWorkflow ينزّله تلقائيًا ولا يحتاج منك تنزيله أو إعادة تسميته.

بوابات القبول:
- التحقق أن APK الأساسي 235.
- تعديل manifest وHTML marker فقط، مع عدم تغيير بقية ملفات APK.
- اختبار Node: v1.0.236 لا يطلب تحديث v1.0.236 من نفسه، بينما يظل v1.0.237 أحدث منه.
- الحفاظ على package ID وminSdk وشهادة التوقيع نفسها.
- اختبار تثبيت وتشغيل واستقرار التطبيق على Android 15 emulator.
- لا يتم نشر Release v1.0.236 إلا بعد اجتياز جميع البوابات.

ملاحظة:
لا تحذف ولا تعدّل إصدار 235. سيطلب من مستخدمي 235 التحديث إلى 236 مرة واحدة. بعد تثبيت 236 لن يظهر طلب تحديث 236 مرة أخرى.
