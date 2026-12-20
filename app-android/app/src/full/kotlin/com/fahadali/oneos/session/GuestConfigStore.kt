package com.fahadali.oneos.session

import android.content.Context
import com.fahadali.oneos.core.model.GuestConfig
import com.fahadali.oneos.core.model.Images
import com.fahadali.oneos.core.root.RootScript
import java.io.File

/**
 * Persistence store for per-guest `config.json` files (RF-05).
 *
 * App-private copy lives under `files/guests/<guest_id>/config.json` so the UI
 * reads and edits it instantaneously without root. When launching or saving,
 * [syncToStageAsync] mirrors it to `$STAGE/guests/<guest_id>/config.json` and
 * `$STAGE/thermal_profile.active` so shell lifecycle scripts (`guest_prepare.sh`,
 * `oneos_switch.sh`, `continuity_bridge.sh`, `thermal_profile.sh`) consume it.
 */
object GuestConfigStore {
    private const val MIGRATION_PREF = "guest_cfg_v2_migrated"

    private fun appFile(ctx: Context, guestId: String): File {
        val safe = GuestConfig.sanitizeGuestId(guestId)
        return File(File(ctx.applicationContext.filesDir, "guests/$safe"), "config.json")
    }

    fun activeGuestId(ctx: Context): String {
        val stageImage = StageCheck.state.result?.status?.marker?.imageId
        val lastImage = SessionPrefs.lastLaunch(ctx)?.imageId
        val raw = stageImage?.takeIf { it.isNotBlank() }
            ?: lastImage?.takeIf { it.isNotBlank() }
            ?: "default"
        return GuestConfig.sanitizeGuestId(raw)
    }

    fun load(ctx: Context, guestId: String = activeGuestId(ctx)): GuestConfig {
        val safe = GuestConfig.sanitizeGuestId(guestId)
        val f = appFile(ctx, safe)
        if (f.isFile) {
            return runCatching { GuestConfig.fromJson(f.readText(), safe) }
                .getOrElse { migratedDefault(ctx, safe) }
        }
        val migrated = migratedDefault(ctx, safe)
        saveLocal(ctx, migrated)
        return migrated
    }

    fun save(ctx: Context, config: GuestConfig): GuestConfig {
        val clean = config.sanitized()
        saveLocal(ctx, clean)
        // Keep legacy global prefs mirrored for existing launch/UI paths.
        SessionPrefs.setHideGms(ctx, clean.isolation.hideGms)
        SessionPrefs.setSharedFolder(ctx, clean.isolation.oneosShared)
        SessionPrefs.setHeatCap(ctx, true)
        return clean
    }

    private fun saveLocal(ctx: Context, config: GuestConfig) {
        val f = appFile(ctx, config.guestId)
        f.parentFile?.mkdirs()
        f.writeText(config.toJson())
        SessionPrefs.p(ctx).edit().putBoolean(MIGRATION_PREF, true).apply()
    }

    private fun migratedDefault(ctx: Context, guestId: String): GuestConfig {
        val label = Images.byId(guestId)?.let { Images.systemName(it) } ?: guestId
        val thermal = if (SessionPrefs.heatCap(ctx)) {
            GuestConfig.ThermalProfile.BALANCED
        } else {
            GuestConfig.ThermalProfile.PERFORMANCE
        }
        return GuestConfig.defaultFor(
            guestId = guestId,
            displayName = label,
            hideGms = SessionPrefs.hideGms(ctx),
            oneosShared = SessionPrefs.sharedFolder(ctx),
            thermalProfile = thermal,
        )
    }

    /** Shell snippet that writes `config.json` and `thermal_profile.active` into `$STAGE`. */
    fun stageWriteCommand(config: GuestConfig): String {
        val c = config.sanitized()
        val id = c.guestId
        val json = c.toJson()
        val roList = c.isolation.apkOnlyPackages.joinToString("\n") +
            if (c.isolation.apkOnlyPackages.isEmpty()) "" else "\n"
        val stage = RootScript.STAGE
        return buildString {
            append("S=$stage; mkdir -p \"\$S/guests/$id\" \"\$S/data/oneos_bring\" \"\$S/runtime\" \"\$S/logs\" && ")
            append("chmod 0700 \"\$S/runtime\" && ")
            append("cat <<'ONEOS_CFG_EOF' > \"\$S/guests/$id/config.json.tmp\"\n")
            append(json)
            if (!json.endsWith("\n")) append('\n')
            append("ONEOS_CFG_EOF\n")
            append("chmod 0644 \"\$S/guests/$id/config.json.tmp\" && mv -f \"\$S/guests/$id/config.json.tmp\" \"\$S/guests/$id/config.json\" && ")
            append("printf '%s\\n' '${c.performance.thermalProfile.id}' > \"\$S/thermal_profile.active\" && chmod 0644 \"\$S/thermal_profile.active\" && ")
            append("printf '%s\\n' '$id' > \"\$S/guest_id.active\" && chmod 0644 \"\$S/guest_id.active\" && ")
            append("cat <<'ONEOS_RO_EOF' > \"\$S/data/oneos_bring/.ro_bind.list\"\n")
            append(roList)
            append("ONEOS_RO_EOF\n")
            append("chmod 0600 \"\$S/data/oneos_bring/.ro_bind.list\"")
        }
    }
}
