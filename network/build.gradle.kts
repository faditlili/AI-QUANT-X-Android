plugins { id("com.android.library") }
android { namespace = "com.aiquantx.network"; compileSdk = 36; defaultConfig { minSdk = 28 }; compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 } }
dependencies { implementation(libs.kotlinx.coroutines); implementation(libs.androidx.lifecycle.runtime); implementation(libs.okhttp) }
