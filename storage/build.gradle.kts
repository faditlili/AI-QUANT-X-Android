plugins { id("com.android.library"); id("com.google.devtools.ksp") }
android {
    namespace = "com.aiquantx.storage"
    compileSdk = 36
    defaultConfig { minSdk = 28 }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
dependencies {
    api(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    implementation(libs.androidx.datastore)
    implementation(libs.kotlinx.coroutines)
    implementation("androidx.sqlite:sqlite-ktx:2.5.2")
    ksp("androidx.room:room-compiler:2.8.4")
    testImplementation(libs.junit)
}


ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
}
