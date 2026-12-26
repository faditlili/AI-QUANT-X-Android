# مصدر APK 7.2.9 (versionCode 15)

- SHA-256 لملف APK المسلَّم: `97fe80b495a0b92291aa7dd3f2cf258e4169d6501c629442460f956a00c59f49`
- بصمة شهادة التوقيع المتوقعة من مسار البناء: `803c9d2fb5c7cb8d4bbd035a114062a229db527bf03af77950f07fe4bdec7e36`
- أساس التعديل المذكور في الحزمة: commit `0d5f3bb3d5c1554043c2f390143afa15ca963214`

## ما تم تعديله في طبقة المصدر
- تم تغيير تعريف `EngineForegroundService` وحده من `camera|location|microphone|health` إلى `specialUse`، مع الإبقاء على صلاحية `FOREGROUND_SERVICE_SPECIAL_USE` ووصف subtype كما هما.
- أصبح `tools/patch_manifest.py` متوافقاً مع القيمة القديمة أو القيمة المصححة التي ينتجها Apktool من XML.
- نسخة `telegram_notifier.py` محفوظة كما وردت في الحزمة؛ لا يوجد تعديل جديد عليها في هذه الخطوة.

## طريقة استعمال ملفات هذا الفرع
هذه الملفات هي **طبقة تصحيح** وليست مشروعاً مستقلاً. طبّقها على المجلد المستخرج الكامل `source-7.2.9` من الأرشيف:
- استبدل `apktool-resources/AndroidManifest.xml` بملف `AndroidManifest.xml` الموجود هنا.
- استبدل `tools/patch_manifest.py` واحتفظ ببقية ملفات المصدر والأصول كما هي.
- استخدم `tools/build.sh` مع مجلد `apktool-resources` الأصلي الموجود في الأرشيف.

## البناء والتوقيع
```sh
APKTOOL=apktool_3.0.3.jar SIGNER=uber-apk-signer-1.3.0.jar KS=aiqx.jks KS_PASS=... sh tools/build.sh
```
في Termux على ARM64 يلزم تحديد AAPT2 صالح لمعمارية ARM64. لم يتم تنفيذ بناء أو توقيع في هذه الخطوة.
لا ترفع مفتاح التوقيع أو كلمة سره إلى GitHub أو المحادثة. يجب أن تطابق شهادة التوقيع المتوقعة قبل تثبيت APK كتحديث.

## حدود المصدر
- الحزمة مشروع Apktool وليس مشروع Gradle أصلياً.
- كود Java/Kotlin المفكك للقراءة فقط، ومكتبات C++ متاحة بصيغة `.so` فقط.
- Python داخل `apktool-resources/assets/chaquopy/app.imy`. إذا تغير أي ملف Python، يجب إعادة تعبئة `app.imy` وتحديث SHA-1 في `build.json`؛ لم نغيّر محتوى `app.imy` في هذه الخطوة.
