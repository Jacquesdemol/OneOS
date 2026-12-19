package com.fahadali.oneos.core.model

/**
 * Per-guest configuration schema v2 (`$STAGE/guests/<guest_id>/config.json`).
 *
 * Pure JVM model with zero Android dependencies so serialization, validation,
 * and migration logic can be unit-tested directly in `:core:model:test`.
 */
data class GuestConfig(
    val schemaVersion: Int = SCHEMA_VERSION,
    val guestId: String,
    val displayName: String,
    val display: DisplayConfig = DisplayConfig(),
    val isolation: IsolationConfig = IsolationConfig(),
    val continuity: ContinuityConfig = ContinuityConfig(),
    val performance: PerformanceConfig = PerformanceConfig(),
) {
    data class DisplayConfig(
        /** Integer DPI override or `null` for native host density. */
        val dpi: Int? = null,
        /** One of `"60"`, `"96"`, `"120"`, `"vrr_eco"`, `"native"`. */
        val refreshRate: String = REFRESH_NATIVE,
    ) {
        val dpiJsonValue: String get() = dpi?.toString() ?: "native"
    }

    data class IsolationConfig(
        val hideGms: Boolean = false,
        val oneosShared: Boolean = true,
        val apkOnlyPackages: List<String> = emptyList(),
    )

    data class ContinuityConfig(
        val clipboardBridge: Boolean = true,
        val clipboardTtlSec: Int = DEFAULT_CLIPBOARD_TTL_SEC,
        val wifiSyncEnabled: Boolean = true,
        val wifiSyncDone: Boolean = false,
    )

    data class PerformanceConfig(
        val thermalProfile: ThermalProfile = ThermalProfile.BALANCED,
        val telemetryOverlayEnabled: Boolean = false,
    )

    enum class ThermalProfile(val id: String) {
        COOL_BATTERY("cool_battery"),
        BALANCED("balanced"),
        PERFORMANCE("performance");

        companion object {
            fun fromId(raw: String?): ThermalProfile =
                entries.firstOrNull { it.id == raw?.trim()?.lowercase() } ?: BALANCED
        }
    }

    fun sanitized(): GuestConfig {
        val cleanId = sanitizeGuestId(guestId)
        val cleanDpi = display.dpi?.takeIf { it in 160..960 }
        val cleanHz = display.refreshRate.lowercase().takeIf { it in VALID_REFRESH_RATES } ?: REFRESH_NATIVE
        val cleanTtl = continuity.clipboardTtlSec.coerceIn(MIN_CLIPBOARD_TTL_SEC, MAX_CLIPBOARD_TTL_SEC)
        val cleanPkgs = isolation.apkOnlyPackages
            .map { it.trim() }
            .filter { BringApps.PACKAGE.matches(it) && it !in BringApps.NEVER && it !in RO_BIND_DENYLIST }
            .distinct()
            .sorted()
        return copy(
            schemaVersion = SCHEMA_VERSION,
            guestId = cleanId,
            displayName = displayName.trim().ifEmpty { cleanId },
            display = display.copy(dpi = cleanDpi, refreshRate = cleanHz),
            isolation = isolation.copy(apkOnlyPackages = cleanPkgs),
            continuity = continuity.copy(clipboardTtlSec = cleanTtl),
        )
    }

    fun toJson(): String {
        val c = sanitized()
        val pkgs = c.isolation.apkOnlyPackages.joinToString(",\n      ") { "\"${esc(it)}\"" }
        val pkgsBlock = if (c.isolation.apkOnlyPackages.isEmpty()) "[]" else "[\n      $pkgs\n    ]"
        val dpiField = c.display.dpi?.toString() ?: "\"native\""
        return """
{
  "schema_version": ${c.schemaVersion},
  "guest_id": "${esc(c.guestId)}",
  "display_name": "${esc(c.displayName)}",
  "display": {
    "dpi": $dpiField,
    "refresh_rate": "${esc(c.display.refreshRate)}"
  },
  "isolation": {
    "hide_gms": ${c.isolation.hideGms},
    "oneos_shared": ${c.isolation.oneosShared},
    "apk_only_packages": $pkgsBlock
  },
  "continuity": {
    "clipboard_bridge": ${c.continuity.clipboardBridge},
    "clipboard_ttl_sec": ${c.continuity.clipboardTtlSec},
    "wifi_sync_enabled": ${c.continuity.wifiSyncEnabled},
    "wifi_sync_done": ${c.continuity.wifiSyncDone}
  },
  "performance": {
    "thermal_profile": "${c.performance.thermalProfile.id}",
    "telemetry_overlay_enabled": ${c.performance.telemetryOverlayEnabled}
  }
}
""".trimIndent() + "\n"
    }

    companion object {
        const val SCHEMA_VERSION = 2
        const val REFRESH_60 = "60"
        const val REFRESH_96 = "96"
        const val REFRESH_120 = "120"
        const val REFRESH_VRR_ECO = "vrr_eco"
        const val REFRESH_NATIVE = "native"
        val VALID_REFRESH_RATES = setOf(REFRESH_60, REFRESH_96, REFRESH_120, REFRESH_VRR_ECO, REFRESH_NATIVE)

        const val DEFAULT_CLIPBOARD_TTL_SEC = 90
        const val MIN_CLIPBOARD_TTL_SEC = 15
        const val MAX_CLIPBOARD_TTL_SEC = 300

        /**
         * Core packages that must never be bind-mounted read-only from the host
         * into a guest due to cross-ROM ABI/signature/session conflicts.
         */
        val RO_BIND_DENYLIST = setOf(
            "android",
            "com.android.systemui",
            "com.android.settings",
            "com.android.phone",
            "com.android.providers.settings",
            "com.google.android.gms",
            "com.google.android.gsf",
            "com.android.vending",
            "com.google.android.webview",
            "com.android.webview",
        )

        private val SAFE_ID = Regex("[^A-Za-z0-9._-]")

        fun sanitizeGuestId(raw: String): String =
            raw.trim().replace(SAFE_ID, "_").trim('_').ifEmpty { "default" }.take(64)

        fun defaultFor(guestId: String, displayName: String = guestId, hideGms: Boolean = false, oneosShared: Boolean = true, thermalProfile: ThermalProfile = ThermalProfile.BALANCED): GuestConfig =
            GuestConfig(
                guestId = sanitizeGuestId(guestId),
                displayName = displayName.ifEmpty { guestId },
                isolation = IsolationConfig(hideGms = hideGms, oneosShared = oneosShared),
                performance = PerformanceConfig(thermalProfile = thermalProfile),
            )

        private fun esc(s: String): String = buildString(s.length) {
            for (ch in s) when (ch) {
                '\\' -> append("\\\\")
                '"' -> append("\\\"")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> append(ch)
            }
        }

        private fun findObject(json: String, key: String): String? {
            val m = Regex("\"${Regex.escape(key)}\"\\s*:\\s*\\{").find(json) ?: return null
            var depth = 0
            val start = m.range.last
            for (i in start until json.length) {
                when (json[i]) {
                    '{' -> depth++
                    '}' -> {
                        depth--
                        if (depth == 0) return json.substring(start, i + 1)
                    }
                }
            }
            return null
        }

        private fun str(obj: String, key: String): String? =
            Regex("\"${Regex.escape(key)}\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"")
                .find(obj)?.groupValues?.get(1)
                ?.replace("\\\"", "\"")
                ?.replace("\\\\", "\\")
                ?.replace("\\n", "\n")
                ?.replace("\\r", "\r")
                ?.replace("\\t", "\t")

        private fun bool(obj: String, key: String): Boolean? =
            Regex("\"${Regex.escape(key)}\"\\s*:\\s*(true|false)")
                .find(obj)?.groupValues?.get(1)?.toBooleanStrictOrNull()

        private fun int(obj: String, key: String): Int? =
            Regex("\"${Regex.escape(key)}\"\\s*:\\s*(-?[0-9]+)")
                .find(obj)?.groupValues?.get(1)?.toIntOrNull()

        private fun strArray(obj: String, key: String): List<String>? {
            val m = Regex("\"${Regex.escape(key)}\"\\s*:\\s*\\[(.*?)]", RegexOption.DOT_MATCHES_ALL)
                .find(obj) ?: return null
            return Regex("\"((?:\\\\.|[^\"\\\\])*)\"")
                .findAll(m.groupValues[1])
                .map { it.groupValues[1] }
                .toList()
        }

        fun fromJson(json: String, fallbackGuestId: String = "default"): GuestConfig {
            val id = str(json, "guest_id")?.let(::sanitizeGuestId) ?: sanitizeGuestId(fallbackGuestId)
            val name = str(json, "display_name") ?: id
            val dispObj = findObject(json, "display").orEmpty()
            val isoObj = findObject(json, "isolation").orEmpty()
            val contObj = findObject(json, "continuity").orEmpty()
            val perfObj = findObject(json, "performance").orEmpty()
            val dpiRaw = int(dispObj, "dpi")
            return GuestConfig(
                schemaVersion = int(json, "schema_version") ?: SCHEMA_VERSION,
                guestId = id,
                displayName = name,
                display = DisplayConfig(
                    dpi = dpiRaw,
                    refreshRate = str(dispObj, "refresh_rate") ?: REFRESH_NATIVE,
                ),
                isolation = IsolationConfig(
                    hideGms = bool(isoObj, "hide_gms") ?: false,
                    oneosShared = bool(isoObj, "oneos_shared") ?: true,
                    apkOnlyPackages = strArray(isoObj, "apk_only_packages").orEmpty(),
                ),
                continuity = ContinuityConfig(
                    clipboardBridge = bool(contObj, "clipboard_bridge") ?: true,
                    clipboardTtlSec = int(contObj, "clipboard_ttl_sec") ?: DEFAULT_CLIPBOARD_TTL_SEC,
                    wifiSyncEnabled = bool(contObj, "wifi_sync_enabled") ?: true,
                    wifiSyncDone = bool(contObj, "wifi_sync_done") ?: false,
                ),
                performance = PerformanceConfig(
                    thermalProfile = ThermalProfile.fromId(str(perfObj, "thermal_profile")),
                    telemetryOverlayEnabled = bool(perfObj, "telemetry_overlay_enabled") ?: false,
                ),
            ).sanitized()
        }
    }
}
