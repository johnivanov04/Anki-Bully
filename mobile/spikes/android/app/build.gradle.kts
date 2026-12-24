// Phase 6B spike (development only). One dependency: Bouncy Castle's TLS (MIT-style licence)
// for the TLS-PSK client, since Android has no public PSK API.
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.ankibully.spike"
    compileSdk = 36
    defaultConfig {
        applicationId = "dev.ankibully.spike"
        minSdk = 29 // UsageEvents ACTIVITY_RESUMED/PAUSED
        targetSdk = 36
        versionCode = 1
        versionName = "0.0.1-spike"
    }
    buildTypes {
        getByName("debug") { isMinifyEnabled = false }
        // Release builds exist only to measure the size R8 leaves (6B.1); never distributed.
        getByName("release") {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
    packaging {
        // Bouncy Castle's three jars each carry the same OSGi manifests; it's unused on Android.
        resources.excludes += "META-INF/versions/*/OSGI-INF/MANIFEST.MF"
        // The three jars carry the same licence file; keep one copy (it must stay in the APK).
        resources.pickFirsts += "META-INF/LICENSE.md"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation("org.bouncycastle:bctls-jdk18on:1.87")
}
