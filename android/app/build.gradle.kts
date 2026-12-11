plugins {
    id("com.android.application")
}

android {
    namespace = "com.filebridge.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.filebridge.app"
        minSdk = 24          // Android 7.0 及以上
        targetSdk = 34
        versionCode = 1
        versionName = "1.0.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // 发布正式版时可在此配置自己的签名；debug 包已自动签名，可直接安装
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }

    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
}

tasks.withType<JavaCompile> {
    options.encoding = "UTF-8"
}
