plugins {
    alias(libs.plugins.kotlin.jvm)
}

// JDK 17: bytecode the Android app can consume.
kotlin {
    jvmToolchain(17)
}

dependencies {
    api(libs.kotlinx.serialization.json)
    implementation(libs.lib.recur)
    testImplementation(platform(libs.junit.bom))
    testImplementation(libs.junit.jupiter)
    testImplementation(kotlin("test"))
    testRuntimeOnly(libs.junit.launcher)
}

tasks.test {
    useJUnitPlatform()
    systemProperty("fixtures", rootProject.file("../spec/fixtures").absolutePath)
    System.getProperty("search")?.let { systemProperty("search", it) }
    System.getProperty("text_edits")?.let { systemProperty("text_edits", it) }
    inputs.dir(rootProject.file("../spec/fixtures"))
}
