plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.digonto.video"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.digonto.video"
        minSdk = 29
        targetSdk = 36
        // the version of Digonto Video (digonto-app.json); the release workflow passes it in
        val ver = System.getenv("DG_VERSION") ?: "1.3.0"
        val v = ver.split(".").map { it.toIntOrNull() ?: 0 }
        versionCode = v.getOrElse(0) { 0 } * 10000 + v.getOrElse(1) { 0 } * 100 + v.getOrElse(2) { 0 }
        versionName = ver
    }

    signingConfigs {
        // the real key comes from GitHub secrets (ANDROID_KEYSTORE_B64 ...); without it the shared Digonto debug key
        create("dg") {
            val ks = System.getenv("DG_KEYSTORE")
            if (ks != null && file(ks).exists()) {
                storeFile = file(ks)
                storePassword = System.getenv("DG_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("DG_KEY_ALIAS")
                keyPassword = System.getenv("DG_KEY_PASSWORD")
            } else {
                storeFile = rootProject.file("keystore/debug.keystore")
                storePassword = "android"
                keyAlias = "androiddebugkey"
                keyPassword = "android"
            }
        }
    }
    buildTypes {
        release { isMinifyEnabled = false; signingConfig = signingConfigs.getByName("dg") }
        debug { signingConfig = signingConfigs.getByName("dg") }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    packaging { resources { excludes += setOf("META-INF/INDEX.LIST", "META-INF/io.netty.versions.properties") } }
    testOptions { unitTests.isReturnDefaultValues = true }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.recyclerview:recyclerview:1.3.2")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.4")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
    // editing and export (Google, Apache-2.0)
    val media3 = "1.11.1"
    implementation("androidx.media3:media3-transformer:$media3")
    implementation("androidx.media3:media3-effect:$media3")
    implementation("androidx.media3:media3-common:$media3")
    implementation("androidx.media3:media3-exoplayer:$media3")
    implementation("androidx.media3:media3-ui:$media3")
    // live streaming and recording: camera / microphone -> RTMP(S) (Apache-2.0)
    implementation("com.github.pedroSG94.RootEncoder:library:2.8.2")
    testImplementation("junit:junit:4.13.2")
}

kotlin {
    compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) }
}
