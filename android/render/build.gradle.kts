// Drawing a page: ink, paper, PDFs, text and equations. The geometry is plain
// Kotlin (unit-tested on the JVM against spec/render/); android.graphics only
// appears where it is finally drawn.
plugins {
    alias(libs.plugins.android.library)
}

android {
    namespace = "org.penultimate.render"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }
    defaultConfig {
        minSdk = 31
    }
    testOptions {
        unitTests.all {
            it.useJUnitPlatform()
            it.systemProperty("golden", rootProject.file("../spec/render").absolutePath)
            it.systemProperty("fixtures", rootProject.file("../spec/fixtures").absolutePath)
            // Text of a notebook of your own (spec/make_text_golden.py --notebook), checked too.
            providers.environmentVariable("PENULTIMATE_TEXT_GOLDEN").orNull?.let { path -> it.systemProperty("textGolden", path) }
        }
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    api(project(":format"))
    implementation(libs.kotlinx.serialization.json)
    testImplementation(platform(libs.junit.bom))
    testImplementation(libs.junit.jupiter)
    testImplementation(kotlin("test"))
    testRuntimeOnly(libs.junit.launcher)
}
