import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("jacoco")
}

android {
    namespace = "dev.local.wyomingbridge"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.local.wyomingbridge"
        minSdk = 33
        targetSdk = 36
        versionCode = 18
        versionName = "1.3.11"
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

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("com.github.k2-fsa.sherpa-onnx:sherpa-onnx:v2.0.4")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20261213")
}

tasks.register<JacocoReport>("jacocoTestReport") {
    dependsOn("testDebugUnitTest")
    reports {
        xml.required.set(true)
        html.required.set(true)
    }
    val excludes = listOf("**/R.class", "**/R$*.class", "**/BuildConfig.*", "**/Manifest*.*")
    classDirectories.setFrom(
        fileTree(layout.buildDirectory.dir("intermediates/built_in_kotlinc/debug/compileDebugKotlin/classes")) {
            exclude(excludes)
        },
    )
    sourceDirectories.setFrom(files("src/main/java"))
    executionData.setFrom(
        fileTree(layout.buildDirectory) {
            include("jacoco/testDebugUnitTest.exec", "outputs/unit_test_code_coverage/debugUnitTest/testDebugUnitTest.exec")
        },
    )
}

kotlin {
    compilerOptions {
        jvmTarget.set(JvmTarget.JVM_17)
    }
}