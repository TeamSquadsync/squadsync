import java.util.Properties

plugins {
    id("com.android.application")
}

// local.properties (git-ignored) beats gradle.properties, and -Pname=value beats both.
val localProps = Properties().apply {
    val file = rootProject.file("local.properties")
    if (file.exists()) file.inputStream().use { load(it) }
}

fun setting(name: String): String =
    gradle.startParameter.projectProperties[name]
        ?: localProps.getProperty(name)
        ?: providers.gradleProperty(name).get()

android {
    namespace = "app.squadsync.android"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.squadsync.android"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.2.0"
    }

    buildFeatures {
        buildConfig = true
        viewBinding = true
    }

    buildTypes {
        debug {
            buildConfigField("String", "BACKEND_URL", "\"${setting("squadsync.backendUrl")}\"")
            // Plain http is allowed in debug only (see src/debug/res/xml/network_security_config.xml).
            buildConfigField("boolean", "ALLOW_HTTP", "true")
        }
        release {
            val url = setting("squadsync.releaseBackendUrl")
            require(url.startsWith("https://")) { "squadsync.releaseBackendUrl must start with https://" }
            buildConfigField("String", "BACKEND_URL", "\"$url\"")
            buildConfigField("boolean", "ALLOW_HTTP", "false")
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.appcompat:appcompat:1.7.1")
    implementation("androidx.activity:activity-ktx:1.11.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.9.4")
    implementation("androidx.biometric:biometric:1.1.0")
    implementation("com.google.android.material:material:1.13.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
}
