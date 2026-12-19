# AI-QUANT-X Android — Unified Standalone App

تطبيق Android مستقل لمشروع AI-QUANT-X، يجمع لوحة Dashboard Pro ومحرك التداول الورقي وإدارة الحماية وإعدادات Telegram ومساعد Qwen المحلي داخل تطبيق واحد.

## الحالة الحالية — 2026-12-19

- Kotlin / Jetpack Compose مع Dashboard Pro وPython engine المضمّن داخل `app/src/main/python`.
- Native llama.cpp عبر JNI لتشغيل Qwen3.5-2B محلياً على ARM64.
- نموذج Qwen3.5-2B-Q4_K_M مضمن داخل APK إصدار Unified Qwen؛ لا يحتاج المستخدم إلى استيراد ملف GGUF أو اختيار نموذج.
- Qwen استشاري فقط (`advisory`) ولا ينفذ الصفقات ولا يغيّر حدود المخاطر.
- PIN native gate، إعدادات Telegram المشفرة باستخدام Android Keystore، وخدمة foreground للمحرك.
- التداول Paper-only؛ لا توجد أوامر تداول حقيقية.

## بناء المصدر

يتطلب Android SDK Platform 36 وBuild Tools وNDK/CMake المتوافقين مع ملفات Gradle وJava 21 ومصدر llama.cpp المحدد في إعداد البناء.

ملف GGUF لا يُحفظ كـ Git blob بسبب حجمه. نزّل النسخة المثبتة ذات المراجعة والبصمة المحددتين، ثم ابنِ التطبيق:

```bash
bash scripts/download_qwen_model.sh
./gradlew --no-daemon --no-configuration-cache --max-workers=2 testDebugUnitTest assembleDebug
```

يتحقق السكربت من الحجم `1,280,835,840` bytes وبصمة SHA-256 قبل السماح بتضمين النموذج. لا تتجاوز هذا الفحص ولا تستبدل النموذج بنسخة أخرى. راجع `docs/android/CI_BUILD.md` لتفاصيل GitHub Actions والتحقق من APK.

## حدود التحقق

بناء APK وفحص التوقيع والمحاذاة وبصمة النموذج لا يثبت التثبيت أو الاستدلال أو الاستمرار في الخلفية على جهاز Android. لا تعتبر هذا الإصدار production/release-ready قبل اختبار تثبيت فعلي، Qwen inference، PIN lifecycle، Telegram polling، foreground service، واستعادة البيانات على الهاتف.

راجع `ANDROID_APP_README.md` و`ANDROID_IMPLEMENTATION_PLAN.md` و`docs/android/` للتفاصيل.
