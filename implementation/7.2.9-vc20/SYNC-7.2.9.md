# مصدر APK 7.2.9 (versionCode 15)

- SHA-256 لملف APK المسلَّم: `97fe80b495a0b92291aa7dd3f2cf258e4169d6501c629442460f956a00c59f49`
- بصمة شهادة التوقيع (SHA-256): `803c9d2fb5c7cb8d4bbd035a114062a229db527bf03af77950f07fe4bdec7e36`
- أساس التعديل: commit `0d5f3bb3d5c1554043c2f390143afa15ca963214`

## تصحيح Manifest
- تم تصحيح `EngineForegroundService` من `camera|location|microphone|health` إلى `specialUse` بما يتوافق مع صلاحية `FOREGROUND_SERVICE_SPECIAL_USE` وبيان subtype.
- أصبح `tools/patch_manifest.py` متوافقاً مع الحالتين: يرقّع القيمة القديمة عند وجودها، ويقبل القيمة الصحيحة إذا أنتجها Apktool من XML المصحح.

## البناء
```sh
APKTOOL=apktool_3.0.3.jar SIGNER=uber-apk-signer-1.3.0.jar KS=aiqx.jks KS_PASS=... sh tools/build.sh
```
في Termux حدّد AAPT2=`$(command -v aapt2)`. لم يُختبر على Termux.
لا ترفع مفتاح التوقيع أو كلمة سره إلى GitHub.

## حدود النسخة
- مشروع Apktool وليس مشروع Gradle. كود Java/Kotlin المفكك للقراءة فقط.
- مكتبات C++ متاحة بصيغة `.so` فقط.
- Python داخل `apktool-resources/assets/chaquopy/app.imy`؛ بعد تعديله حدّث SHA-1 في `build.json`.
- ملف Telegram المقروء يطابق النسخة المضمّنة داخل `app.imy`.
