package com.fahadali.oneos.ui

import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import com.fahadali.oneos.R
import com.fahadali.oneos.core.model.GuestConfig
import com.fahadali.oneos.core.model.Level
import com.fahadali.oneos.core.model.Units
import com.fahadali.oneos.session.DiskMaintenanceJob
import com.fahadali.oneos.session.GuestConfigStore
import dev.oneuiproject.oneui.R as OuiIcons

/**
 * Phase 2 hub: Per-Guest `config.json` editor (DPI, Hz, thermal profile,
 * clipboard bridge, Wi-Fi sync, telemetry overlay) and Disk X-Ray with 1-tap
 * maintenance (`fallocate -d`, clear caches, rotate logs).
 */
class Phase2SettingsActivity : ToolbarActivity() {
    override val screenTitle: CharSequence get() = "Perfil do Guest & Espaço"
    override val preferenceInsets = true
    override fun createFragment(): Fragment = Phase2SettingsFragment()
    override val layoutRes: Int get() = R.layout.activity_systems
}

class Phase2SettingsFragment : CardsFragment() {
    private val subs = mutableListOf<() -> Unit>()

    override fun onStart() {
        super.onStart()
        subs += DiskMaintenanceJob.observe { redraw() }
        if (DiskMaintenanceJob.state.stats == null && !DiskMaintenanceJob.state.busy) {
            DiskMaintenanceJob.refreshStats()
        }
    }

    override fun onStop() {
        subs.forEach { it() }
        subs.clear()
        super.onStop()
    }

    private fun save(cfg: GuestConfig) {
        val ctx = context ?: return
        val saved = GuestConfigStore.save(ctx, cfg)
        DiskMaintenanceJob.syncConfigAndThermal(saved)
        redraw()
    }

    override fun build(column: LinearLayout) {
        val ctx = column.context
        val guestId = GuestConfigStore.activeGuestId(ctx)
        val cfg = GuestConfigStore.load(ctx, guestId)
        val st = DiskMaintenanceJob.state

        // 1. Per-Guest profile card
        val profile = Cards.section(column, "Perfil da ROM (${cfg.displayName})", rows = true)
        Cards.row(
            profile,
            OuiIcons.drawable.ic_oui_display_outline,
            "DPI",
            cfg.display.dpi?.toString() ?: "Nativo",
        ) { pickDpi(cfg) }
        Cards.row(
            profile,
            OuiIcons.drawable.ic_oui_refresh,
            "Taxa de atualização",
            cfg.display.refreshRate,
        ) { pickRefreshRate(cfg) }
        Cards.row(
            profile,
            OuiIcons.drawable.ic_oui_device_care_outline,
            "Perfil térmico",
            thermalLabel(cfg.performance.thermalProfile),
        ) { pickThermalProfile(cfg) }
        CardRows.toggle(
            profile,
            "Ocultar serviços Google (hideGms)",
            "Isola GMS apenas para esta ROM",
            cfg.isolation.hideGms,
        ) { on -> save(cfg.copy(isolation = cfg.isolation.copy(hideGms = on))) }
        CardRows.toggle(
            profile,
            "Pasta compartilhada OneOS_Shared",
            "Monta /sdcard/OneOS_Shared entre One UI e Guest",
            cfg.isolation.oneosShared,
        ) { on -> save(cfg.copy(isolation = cfg.isolation.copy(oneosShared = on))) }
        CardRows.toggle(
            profile,
            "Ponte de área de transferência",
            "Envia texto puro (≤64 KB, TTL 90 s, staging 0600)",
            cfg.continuity.clipboardBridge,
        ) { on -> save(cfg.copy(continuity = cfg.continuity.copy(clipboardBridge = on))) }
        CardRows.toggle(
            profile,
            "Sincronizar redes Wi-Fi do Host",
            "Importa WPA2/WPA3/Open no próximo boot do guest",
            cfg.continuity.wifiSyncEnabled,
        ) { on -> save(cfg.copy(continuity = cfg.continuity.copy(wifiSyncEnabled = on))) }
        Cards.row(
            profile,
            OuiIcons.drawable.ic_oui_wifi_outline,
            "Importar redes Wi-Fi do Host agora",
            if (cfg.continuity.wifiSyncDone) "Última sincronização concluída" else "Aguardando próximo boot",
        ) { DiskMaintenanceJob.exportWifiNow(ctx, cfg) }
        CardRows.toggle(
            profile,
            "Telemetria leve no guest (padrão: desligado)",
            "Ativa pill de temp/Hz/mA via Quick Settings Tile",
            cfg.performance.telemetryOverlayEnabled,
        ) { on -> save(cfg.copy(performance = cfg.performance.copy(telemetryOverlayEnabled = on))) }

        // 2. Disk X-Ray card
        val xray = Cards.section(column, "Raio-X de Disco", rows = true)
        if (st.message != null) {
            CardRows.tint(Cards.row(xray, OuiIcons.drawable.ic_oui_info_outline, st.message, null), Level.INFO)
        }
        if (st.error != null) {
            CardRows.tint(Cards.row(xray, OuiIcons.drawable.ic_oui_error_outline, "Aviso", st.error), Level.BLOCK)
        }
        val d = st.stats
        if (d != null) {
            Cards.row(
                xray,
                OuiIcons.drawable.ic_oui_manage_storage_outline,
                "system.raw (Real vs. Aparente)",
                "${Units.bytes(d.rawRealBytes)} reais / ${Units.bytes(d.rawApparentBytes)} aparentes",
            )
            Cards.row(
                xray,
                OuiIcons.drawable.ic_oui_manage_storage_outline,
                "Payloads APEX (Real vs. Aparente)",
                "${Units.bytes(d.payloadsRealBytes)} reais / ${Units.bytes(d.payloadsApparentBytes)} aparentes",
            )
            Cards.row(xray, OuiIcons.drawable.ic_oui_folder_open, "dalvik-cache / oat", Units.bytes(d.dalvikBytes))
            Cards.row(xray, OuiIcons.drawable.ic_oui_folder_open, "data/app (local)", Units.bytes(d.dataAppBytes))
            Cards.row(xray, OuiIcons.drawable.ic_oui_file_type_txt, "Logs / Tombstones / ANRs", Units.bytes(d.logsBytes))
            Cards.row(xray, OuiIcons.drawable.ic_oui_delete_outline, "Caches recuperáveis", Units.bytes(d.reclaimableBytes))
        } else if (!st.busy) {
            Cards.row(xray, OuiIcons.drawable.ic_oui_refresh, "Ler consumo de disco", "Toque para medir tamanhos reais vs. aparentes") {
                DiskMaintenanceJob.refreshStats()
            }
        }

        // 3. 1-tap maintenance actions
        val actions = Cards.section(column, "Ações de 1 Toque", rows = true)
        Cards.row(actions, OuiIcons.drawable.ic_oui_refresh, "Atualizar Raio-X", "Recalcular consumo real e aparente") {
            DiskMaintenanceJob.refreshStats()
        }
        Cards.row(actions, OuiIcons.drawable.ic_oui_delete_outline, "Limpar caches do guest", "Remove caches temporários (dalvik opcional)") {
            confirmClearCaches()
        }
        Cards.row(
            actions,
            OuiIcons.drawable.ic_oui_manage_storage_outline,
            "Compactar imagem (fallocate -d)",
            if (d?.active == true) "Bloqueado: pare o guest antes de compactar" else "Devolve blocos zerados ao armazenamento do Host",
        ) {
            if (d?.active == true) {
                Toast.makeText(ctx, "Pare/desmonte o guest antes de executar fallocate -d.", Toast.LENGTH_LONG).show()
            } else {
                DiskMaintenanceJob.compactImages()
            }
        }
        Cards.row(actions, OuiIcons.drawable.ic_oui_file_type_txt, "Apagar logs antigos", "Mantém os 2 últimos logs de boot para diagnóstico") {
            DiskMaintenanceJob.clearLogs()
        }
    }

    private fun thermalLabel(p: GuestConfig.ThermalProfile): String = when (p) {
        GuestConfig.ThermalProfile.COOL_BATTERY -> "Frio / Bateria (39–43 °C)"
        GuestConfig.ThermalProfile.BALANCED -> "Equilibrado (43–48 °C)"
        GuestConfig.ThermalProfile.PERFORMANCE -> "Desempenho / Jogos (45–50 °C)"
    }

    private fun pickDpi(cfg: GuestConfig) {
        val opts = arrayOf("Nativo", "360", "384", "411", "450", "480")
        AlertDialog.Builder(requireContext())
            .setTitle("DPI da tela")
            .setItems(opts) { _, idx ->
                val v = opts[idx].toIntOrNull()
                save(cfg.copy(display = cfg.display.copy(dpi = v)))
            }.show()
    }

    private fun pickRefreshRate(cfg: GuestConfig) {
        val opts = arrayOf("native", "60", "96", "120", "vrr_eco")
        AlertDialog.Builder(requireContext())
            .setTitle("Taxa de atualização")
            .setItems(opts) { _, idx ->
                save(cfg.copy(display = cfg.display.copy(refreshRate = opts[idx])))
            }.show()
    }

    private fun pickThermalProfile(cfg: GuestConfig) {
        val vals = GuestConfig.ThermalProfile.entries
        val labels = vals.map(::thermalLabel).toTypedArray()
        AlertDialog.Builder(requireContext())
            .setTitle("Perfil térmico")
            .setItems(labels) { _, idx ->
                save(cfg.copy(performance = cfg.performance.copy(thermalProfile = vals[idx])))
            }.show()
    }

    private fun confirmClearCaches() {
        val ctx = requireContext()
        val cb = CheckBox(ctx).apply {
            text = "Incluir dalvik-cache / oat (próximo boot será mais lento)"
            isChecked = false
        }
        AlertDialog.Builder(ctx)
            .setTitle("Limpar caches do guest?")
            .setMessage("Remove /data/cache, code_cache e caches de apps sem apagar logins.")
            .setView(cb)
            .setPositiveButton("Limpar") { _, _ -> DiskMaintenanceJob.clearCaches(cb.isChecked) }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }
}
