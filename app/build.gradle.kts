plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// Release signing is supplied at build time by the Colab notebook.
// Never commit a keystore or passwords into source control.
val releaseKeystorePath = providers.environmentVariable("AIQUANTX_KEYSTORE").orNull
val releaseStorePassword = providers.environmentVariable("AIQUANTX_STORE_PASSWORD").orNull
val releaseKeyAlias = providers.environmentVariable("AIQUANTX_KEY_ALIAS").orNull
val releaseKeyPassword = providers.environmentVariable("AIQUANTX_KEY_PASSWORD").orNull
val releaseSigningReady = listOf(
    releaseKeystorePath, releaseStorePassword, releaseKeyAlias, releaseKeyPassword
).all { !it.isNullOrBlank() }

android {
    namespace = "com.aiquantx.android"
    compileSdk = 36
    // Pin the ARM64-host NDK used by the native runtime; avoid AGP selecting
    // the x86_64-host side-by-side NDK on this Android ARM64 build machine.
    ndkVersion = "31.0.16996043"
    defaultConfig {
        applicationId = "com.aiquantx.android"
        minSdk = 28
        targetSdk = 36
        // Installed package was verified as versionCode 5; increment for safe in-place update.
        versionCode = 6
        versionName = "7.2.1"
        ndk { abiFilters += listOf("arm64-v8a") }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    androidResources { noCompress += listOf("gguf") }

    signingConfigs {
        if (releaseSigningReady) {
            create("release") {
                storeFile = file(releaseKeystorePath!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        getByName("release") {
            isDebuggable = false
            isMinifyEnabled = false
            if (releaseSigningReady) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        // Use the installed ARM64 CPython 3.13 runtime in the Ubuntu build environment.
        buildPython("/opt/aiqx-python/cpython-3.13.18-linux-aarch64-gnu/bin/python3.13")
        pip {
            options("--extra-index-url", "https://chaquo.com/pypi-upstream/")
            install("-r", "src/main/python/requirements-android.txt")
        }
    }
}

dependencies {
    implementation(project(":core")); implementation(project(":ui")); implementation(project(":storage"))
    implementation(project(":network")); implementation(project(":ai-runtime")); implementation(project(":model-manager"))
    implementation(project(":diagnostics")); implementation(project(":backup"))
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.lifecycle.runtime)
    implementation(libs.androidx.lifecycle.process)
    implementation(libs.androidx.work)
    debugImplementation(libs.androidx.compose.ui.tooling)
}
