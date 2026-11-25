plugins {
    alias(libs.plugins.kotlin.jvm)
}

// Plain Kotlin, like :format: the mirror is tested on the JVM against a fake drive.
kotlin {
    jvmToolchain(17)
}

dependencies {
    api(libs.kotlinx.serialization.json)
    implementation(project(":format"))
    testImplementation(platform(libs.junit.bom))
    testImplementation(libs.junit.jupiter)
    testImplementation(kotlin("test"))
    testRuntimeOnly(libs.junit.launcher)
}

tasks.test {
    useJUnitPlatform()
    systemProperty("scenarios", rootProject.file("../spec/sync_scenarios").absolutePath)
    inputs.dir(rootProject.file("../spec/sync_scenarios"))
}
