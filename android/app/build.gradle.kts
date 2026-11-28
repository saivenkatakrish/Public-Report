import java.net.URI

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val testServer = providers.gradleProperty("publicReportServer").getOrElse("")
require(testServer.all { it.isLetterOrDigit() || it in ":/.-[]" }) { "Invalid test server address" }

val hostedServer = providers.gradleProperty("publicReportHostedServer").getOrElse("").trim().trimEnd('/')
if (hostedServer.isNotEmpty()) {
    val origin = URI(hostedServer)
    require(
        origin.scheme.equals("https", ignoreCase = true) &&
            origin.host != null && origin.userInfo == null &&
            origin.rawPath.isNullOrEmpty() && origin.query == null && origin.fragment == null &&
            (origin.port == -1 || origin.port in 1..65535),
    ) { "publicReportHostedServer must be an HTTPS origin, such as https://api.example.com" }
}

android {
    namespace = "in.publicreport.app"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "in.publicreport.app"
        minSdk = 23
        targetSdk = 35
        versionCode = 4
        versionName = "0.4"
        buildConfigField("String", "DEFAULT_SERVER", "\"$testServer\"")
        buildConfigField("String", "HOSTED_SERVER", "\"$hostedServer\"")
    }

    buildFeatures {
        buildConfig = true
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
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.camera:camera-camera2:1.4.2")
    implementation("androidx.camera:camera-lifecycle:1.4.2")
    implementation("androidx.camera:camera-view:1.4.2")
}
