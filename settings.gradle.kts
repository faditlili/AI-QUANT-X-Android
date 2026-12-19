pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories { google(); mavenCentral() }
}
rootProject.name = "AI-QUANT-X-ANDROID-APP"
include(":app", ":core", ":ui", ":storage", ":network", ":ai-runtime", ":model-manager", ":diagnostics", ":backup")
