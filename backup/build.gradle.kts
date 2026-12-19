plugins { id("com.android.library") }
android { namespace = "com.aiquantx.backup"; compileSdk = 36; defaultConfig { minSdk = 28 }; compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 } }
dependencies { implementation(project(":storage")); implementation(project(":model-manager")); implementation(libs.androidx.work); implementation(libs.kotlinx.coroutines); testImplementation(libs.junit) }
