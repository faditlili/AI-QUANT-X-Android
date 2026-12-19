plugins { id("com.android.library") }
android { namespace = "com.aiquantx.modelmanager"; compileSdk = 36; defaultConfig { minSdk = 28 }; compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 } }
dependencies { implementation(project(":core")); implementation(project(":ai-runtime")); implementation(libs.kotlinx.coroutines); testImplementation(libs.junit) }
