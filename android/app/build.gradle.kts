import java.net.URI

plugins {
    alias(libs.plugins.android.application)
}

val configuredBaseUrl = (
    providers.environmentVariable("SMRITI_BASE_URL").orNull
        ?: providers.gradleProperty("SMRITI_BASE_URL").orNull
        ?: "https://smriti-luel.onrender.com"
    ).trim().trimEnd('/')
val baseUri = URI(configuredBaseUrl)
require(baseUri.scheme == "https" && !baseUri.host.isNullOrBlank()) {
    "SMRITI_BASE_URL must be an https URL with a host"
}
require(
    !configuredBaseUrl.contains('"') &&
        !configuredBaseUrl.contains('\\') &&
        !configuredBaseUrl.contains('\n')
) {
    "SMRITI_BASE_URL contains unsupported characters"
}

val keystorePath = providers.environmentVariable("SMRITI_KEYSTORE").orNull
    ?: providers.gradleProperty("smriti.keystore").orNull
val keystorePassword = providers.environmentVariable("SMRITI_KEYSTORE_PASSWORD").orNull
    ?: providers.gradleProperty("smriti.keystorePassword").orNull
val keyAlias = providers.environmentVariable("SMRITI_KEY_ALIAS").orNull
    ?: providers.gradleProperty("smriti.keyAlias").orNull
val keyPassword = providers.environmentVariable("SMRITI_KEY_PASSWORD").orNull
    ?: providers.gradleProperty("smriti.keyPassword").orNull
val signingValues = listOf(keystorePath, keystorePassword, keyAlias, keyPassword)
val hasReleaseSigning = signingValues.all { !it.isNullOrBlank() }
require(signingValues.none { !it.isNullOrBlank() } || hasReleaseSigning) {
    "Set all of SMRITI_KEYSTORE, SMRITI_KEYSTORE_PASSWORD, SMRITI_KEY_ALIAS and SMRITI_KEY_PASSWORD to sign release builds"
}

android {
    namespace = "com.smriti.app"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "com.smriti.app"
        minSdk = 26
        targetSdk = 37
        versionCode = 1
        versionName = "1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "SMRITI_BASE_URL", "\"$configuredBaseUrl\"")
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = file(keystorePath!!)
                storePassword = keystorePassword
                this.keyAlias = keyAlias
                this.keyPassword = keyPassword
            }
        }
    }

    buildTypes {
        release {
            if (hasReleaseSigning) {
                signingConfig = signingConfigs.getByName("release")
            }
            optimization {
                enable = true
                packageScope = setOf("androidx.**", "kotlin.**", "kotlinx.**")
            }
        }
    }
    buildFeatures {
        buildConfig = true
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
}

dependencies {
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.constraintlayout)
    implementation(libs.androidx.core.ktx)
    implementation(libs.material)
    testImplementation(libs.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
}
