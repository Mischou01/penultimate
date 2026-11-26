// Kotlin is built into AGP 9; only the Compose compiler plugin is applied.
plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "org.penultimate.app"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "org.penultimate.notes"
        minSdk = 31
        targetSdk = 37
        versionCode = 1
        versionName = "0.1.0"
    }

    // play: Google Play, with Google's libraries (ML Kit, sign-in, billing).
    // foss: F-Droid and GitHub, none of them. See docs/mobile_app_design.md §10.
    flavorDimensions += "store"
    productFlavors {
        create("play") { dimension = "store" }
        create("foss") { dimension = "store" }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

}

// JDK 17 for both the Kotlin and the Java compiler (see settings.gradle.kts).
kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(project(":format"))
    implementation(project(":render"))
    implementation(project(":sync"))
    implementation(libs.activity.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.material3)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.glance.appwidget)
    implementation(libs.work.runtime)
}
