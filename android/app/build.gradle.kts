plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val generatedPetAssetsDir = layout.buildDirectory.dir("generated/petAssets")

val syncPetAssets by tasks.registering(Sync::class) {
    description = "Sync shared XiaoMi & multi-cat manifests and sprites from repo root ../assets into APK assets"
    from(rootProject.file("../assets")) {
        include("manifest.json")
        include("sprites/**")
        include("pets/*/manifest.json")
        include("pets/*/sprites/**")
        include("duo/**")
        exclude("**/contact_sheet.png")
    }
    into(generatedPetAssetsDir)
}

android {
    namespace = "com.xiaomi.desktoppet"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.xiaomi.desktoppet"
        minSdk = 26
        targetSdk = 35
        versionCode = 13
        versionName = "1.4.2"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    sourceSets {
        getByName("main") {
            assets.srcDir(generatedPetAssetsDir)
        }
    }

    signingConfigs {
        val keystorePath = System.getenv("ANDROID_KEYSTORE_PATH")
        if (!keystorePath.isNullOrBlank() && file(keystorePath).exists()) {
            create("release") {
                storeFile = file(keystorePath)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD") ?: ""
                keyAlias = System.getenv("ANDROID_KEY_ALIAS") ?: ""
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD") ?: ""
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            val customReleaseSigning = signingConfigs.findByName("release")
            signingConfig = customReleaseSigning ?: signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    testOptions {
        unitTests.isIncludeAndroidResources = false
        unitTests.all {
            it.systemProperty(
                "xiaomi.repo.assets.dir",
                rootProject.file("../assets").absolutePath,
            )
        }
    }
}

tasks.configureEach {
    if (
        (name.startsWith("merge") && name.endsWith("Assets")) ||
        (name.startsWith("generate") && name.endsWith("Assets")) ||
        name.startsWith("lint") ||
        name == "preBuild"
    ) {
        dependsOn(syncPetAssets)
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.activity:activity-ktx:1.9.3")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
