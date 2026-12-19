plugins { id("com.android.library") }

val localLlamaCppSource = providers.gradleProperty("llamaCppSource")
    .orElse(providers.environmentVariable("AIQUANTX_LLAMA_CPP_SOURCE"))
    .orNull

val nativeRuntimeEnabled = providers.gradleProperty("aiquantx.nativeRuntime")
    .map(String::toBoolean)
    .getOrElse(true)

android {
    namespace = "com.aiquantx.airuntime"
    compileSdk = 36
    ndkVersion = "31.0.16996043"

    defaultConfig {
        minSdk = 28
        if (nativeRuntimeEnabled) {
            ndk { abiFilters += listOf("arm64-v8a") }
            externalNativeBuild {
                cmake {
                    cppFlags += "-std=c++20"
                    if (!localLlamaCppSource.isNullOrBlank()) {
                        arguments += "-DFETCHCONTENT_SOURCE_DIR_LLAMA_CPP=$localLlamaCppSource"
                    }
                }
            }
        }
    }

    if (nativeRuntimeEnabled) {
        externalNativeBuild {
            cmake {
                path = file("src/main/cpp/CMakeLists.txt")
                version = "3.22.1"
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

// This flag is for Kotlin/UI verification only. A release without the JNI
// runtime would violate the standalone-model requirement and must never ship.
if (!nativeRuntimeEnabled) {
    tasks.matching { it.name == "preReleaseBuild" }.configureEach {
        doFirst {
            throw GradleException(
                "Release build blocked: -Paiquantx.nativeRuntime=false disables the required local inference engine."
            )
        }
    }
}

dependencies {
    implementation(project(":core"))
    implementation(libs.kotlinx.coroutines)
}
