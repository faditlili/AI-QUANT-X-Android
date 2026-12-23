# مصدر APK 7.2.9 (versionCode 15)

- SHA-256 لملف APK المسلَّم: `2b333b05e30e299c97eae87ec2ede94e891d96723e1f36e7053d4ffb96f6d1af`
- بصمة شهادة التوقيع (SHA-256): `803c9d2fb5c7cb8d4bbd035a114062a229db527bf03af77950f07fe4bdec7e36`
- أساس التعديل: commit `0d5f3bb3d5c1554043c2f390143afa15ca963214`

## البناء
    APKTOOL=apktool_3.0.3.jar SIGNER=uber-apk-signer-1.3.0.jar KS=aiqx.jks KS_PASS=... sh tools/build.sh
في Termux حدّد AAPT2=$(command -v aapt2). لم يُختبر على Termux.
لا ترفع مفتاح التوقيع أو كلمة سره إلى GitHub.

## حدود هذه النسخة
- مشروع Apktool وليس مشروع Gradle. كود Java/Kotlin متاح كملفات dex، والملفات المفككة في java-decompiled للقراءة فقط.
- مكتبات C++ متاحة بصيغة .so فقط.
- Python داخل apktool-resources/assets/chaquopy/app.imy (أرشيف ZIP). بعد تعديله حدّث قيمة SHA-1 الخاصة به في build.json.
- python-android-source/telegram_notifier.py نسخة مقروءة من الملف المضاف داخل app.imy.
