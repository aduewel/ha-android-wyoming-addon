import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "dev.local.wyomingbridge"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.local.wyomingbridge"
        minSdk = 33
        targetSdk = 36
        versionCode = 2
        versionName = "1.0.1"
        ndk {
            // Single ABI is enough: the phone acts as a coprocessor.
            abiFilters += "arm64-v8a"
        }
    }

    signingConfigs {
        // A committed debug keystore so every build (local and CI) is signed
        // with the same certificate. Without it each machine/CI run generates
        // a fresh debug key, and `adb install -r` fails with
        // INSTALL_FAILED_UPDATE_INCOMPATIBLE on the phone, wiping app data.
        create("committedDebug") {
            storeFile = file("../keystore/debug.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        debug {
            signingConfig = signingConfigs.getByName("committedDebug")
        }
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}