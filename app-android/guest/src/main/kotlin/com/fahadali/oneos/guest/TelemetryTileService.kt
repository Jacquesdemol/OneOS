package com.fahadali.oneos.guest

import android.content.Intent
import android.provider.Settings
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/** Quick Settings Tile ("OneOS Telemetria") toggling [TelemetryOverlayService]. */
class TelemetryTileService : TileService() {
    override fun onStartListening() {
        syncTile()
    }

    override fun onClick() {
        if (!Settings.canDrawOverlays(this)) {
            startActivityAndCollapse(
                Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
            return
        }
        val svc = Intent(this, TelemetryOverlayService::class.java)
        if (TelemetryOverlayService.isRunning) {
            stopService(svc)
        } else {
            startForegroundService(svc)
        }
        syncTile()
    }

    private fun syncTile() {
        qsTile?.apply {
            state = if (TelemetryOverlayService.isRunning) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
            label = "OneOS Telemetria"
            updateTile()
        }
    }
}
