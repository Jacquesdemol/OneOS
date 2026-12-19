package com.fahadali.oneos.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GuestConfigTest {
    @Test
    fun roundTripPreservesAllFields() {
        val orig = GuestConfig(
            guestId = "infinity_x_a17",
            displayName = "Infinity X",
            display = GuestConfig.DisplayConfig(dpi = 411, refreshRate = "vrr_eco"),
            isolation = GuestConfig.IsolationConfig(
                hideGms = true,
                oneosShared = true,
                apkOnlyPackages = listOf("com.spotify.music", "org.telegram.messenger"),
            ),
            continuity = GuestConfig.ContinuityConfig(
                clipboardBridge = true,
                clipboardTtlSec = 90,
                wifiSyncEnabled = true,
                wifiSyncDone = false,
            ),
            performance = GuestConfig.PerformanceConfig(
                thermalProfile = GuestConfig.ThermalProfile.PERFORMANCE,
                telemetryOverlayEnabled = true,
            ),
        )
        val parsed = GuestConfig.fromJson(orig.toJson())
        assertEquals(orig, parsed)
    }

    @Test
    fun sanitizesDenylistedPackagesAndInvalidValues() {
        val bad = GuestConfig(
            guestId = "hyperos / test!",
            displayName = "",
            display = GuestConfig.DisplayConfig(dpi = 9999, refreshRate = "144"),
            isolation = GuestConfig.IsolationConfig(
                apkOnlyPackages = listOf(
                    "com.google.android.gms",
                    "com.android.vending",
                    "com.google.android.webview",
                    "com.fahadali.oneos",
                    "not a package",
                    "com.spotify.music",
                    "com.spotify.music",
                ),
            ),
            continuity = GuestConfig.ContinuityConfig(clipboardTtlSec = 1),
        ).sanitized()
        assertEquals("hyperos___test", bad.guestId)
        assertNull(bad.display.dpi)
        assertEquals(GuestConfig.REFRESH_NATIVE, bad.display.refreshRate)
        assertEquals(listOf("com.spotify.music"), bad.isolation.apkOnlyPackages)
        assertEquals(GuestConfig.MIN_CLIPBOARD_TTL_SEC, bad.continuity.clipboardTtlSec)
        assertFalse(bad.isolation.apkOnlyPackages.contains("com.google.android.gms"))
        assertTrue(bad.toJson().contains("\"schema_version\": 2"))
    }

    @Test
    fun thermalProfileParsesUnknownAsBalanced() {
        assertEquals(GuestConfig.ThermalProfile.COOL_BATTERY, GuestConfig.ThermalProfile.fromId("cool_battery"))
        assertEquals(GuestConfig.ThermalProfile.PERFORMANCE, GuestConfig.ThermalProfile.fromId("performance"))
        assertEquals(GuestConfig.ThermalProfile.BALANCED, GuestConfig.ThermalProfile.fromId("unknown"))
        assertEquals(GuestConfig.ThermalProfile.BALANCED, GuestConfig.ThermalProfile.fromId(null))
    }
}
