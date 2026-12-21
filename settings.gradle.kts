pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

buildscript {
    configurations.all {
        resolutionStrategy {
            // Force secure versions for Netty (HTTP/2 DoS, Request Smuggling, etc.)
            val nettyVersion = "4.2.22.Final"
            force("io.netty:netty-codec-http2:$nettyVersion")
            force("io.netty:netty-handler:$nettyVersion")
            force("io.netty:netty-codec-http:$nettyVersion")
            force("io.netty:netty-codec:$nettyVersion")
            force("io.netty:netty-common:$nettyVersion")
            force("io.netty:netty-handler-proxy:$nettyVersion")
            
            // Force secure versions for transitive build/plugin dependencies.
            // Keep the Bouncy Castle family aligned to one release.
            force("org.bouncycastle:bcprov-jdk18on:1.86")
            force("org.bouncycastle:bcpkix-jdk18on:1.86")
            force("org.bouncycastle:bcutil-jdk18on:1.86")
            force("com.google.guava:guava:33.8.0-jre")
            force("org.jdom:jdom2:2.0.6.1")
            force("org.bitbucket.b_c:jose4j:0.9.7")
            force("org.apache.commons:commons-lang3:3.18.0")
            force("ch.qos.logback:logback-core:1.6.10")
            force("ch.qos.logback:logback-classic:1.6.8")
            force("org.apache.httpcomponents:httpclient:4.5.14")
            force("com.squareup.wire:wire-runtime:7.2.2")
            force("com.squareup.wire:wire-runtime-jvm:7.2.2")
            // Force secure version for freemarker (GHSA-27j2-h3m2-8237)
            force("org.freemarker:freemarker:2.3.35")
        }
    }
}


dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "ContentApp"
include(":app")
include(":core:common")
include(":core:model")
include(":core:designsystem")
include(":core:datastore")
include(":core:database")
include(":core:firebase")
include(":core:auth")
include(":feature:content")
include(":feature:audio")
include(":feature:ads")
include(":feature:billing")
include(":feature:auth")
include(":feature:notifications")
include(":feature:messages")
include(":feature:settings")
include(":feature:otherapps")
include(":feature:prayertimes")
include(":feature:qibla")
include(":feature:counter")
include(":feature:quran")
include(":feature:widget")
include(":feature:wear")
include(":feature:dynamic_audio")
include(":performance:benchmark")
