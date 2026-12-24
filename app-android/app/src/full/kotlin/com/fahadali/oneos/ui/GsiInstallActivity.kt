package com.fahadali.oneos.ui

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.Toast
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContract
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import com.fahadali.oneos.R
import com.fahadali.oneos.core.model.Level
import com.fahadali.oneos.session.GsiInstallJob
import dev.oneuiproject.oneui.R as OuiIcons

/**
 * Minimal UI for installing TrebleDroid GSIs (e.g. Doze-off/Rising-revived_treble
 * 2026-12-07) from `.img.xz`, `.img.gz`, `.img`, or `.zip` via Android SAF,
 * tracking `gsi_install.sh` step progress and exporting `boot_summary.txt`.
 */
class GsiInstallActivity : ToolbarActivity() {
    override val screenTitle: CharSequence get() = "Instalar GSI (.img / .img.xz)"
    override val preferenceInsets = true
    override fun createFragment(): Fragment = GsiInstallFragment()
    override val layoutRes: Int get() = R.layout.activity_systems

    private lateinit var picker: ActivityResultLauncher<Unit>

    override fun onCreate(savedInstanceState: Bundle?) {
        picker = registerForActivityResult(PickGsiArchive()) { uri ->
            if (uri != null) promptAndInstall(uri)
        }
        super.onCreate(savedInstanceState)
    }

    fun openPicker() {
        try {
            picker.launch(Unit)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, R.string.fix_no_app, Toast.LENGTH_LONG).show()
        }
    }

    private fun promptAndInstall(uri: Uri) {
        val display = GsiInstallJob.queryDisplayName(this, uri) ?: "RisingOS-2026-12-07.img.xz"
        val suggested = GsiInstallJob.sanitizeName(display)
        val input = EditText(this).apply {
            setText(suggested)
            hint = "rising-revived"
            setSingleLine(true)
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (20 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad / 2, pad, 0)
            addView(input)
        }
        AlertDialog.Builder(this)
            .setTitle("Instalar GSI Treble (AOSP / Rising)")
            .setMessage("Perfil: GSI Treble (AOSP / Rising)\nArquivo: $display\n\nNome do slot:")
            .setView(box)
            .setPositiveButton("Instalar") { _, _ ->
                GsiInstallJob.installFromUri(this, uri, input.text?.toString().orEmpty())
            }
            .setNegativeButton(android.R.string.cancel, null)
            .show()
    }

    private class PickGsiArchive : ActivityResultContract<Unit, Uri?>() {
        override fun createIntent(context: Context, input: Unit): Intent =
            Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*")
                .putExtra(
                    Intent.EXTRA_MIME_TYPES,
                    arrayOf("application/x-xz", "application/gzip", "application/x-gzip", "application/zip", "application/octet-stream", "*/*"),
                )

        override fun parseResult(resultCode: Int, intent: Intent?): Uri? =
            if (resultCode == Activity.RESULT_OK) intent?.data else null
    }
}

class GsiInstallFragment : CardsFragment() {
    private val subs = mutableListOf<() -> Unit>()

    override fun onStart() {
        super.onStart()
        subs += GsiInstallJob.observe { redraw() }
        GsiInstallJob.refreshGuests(context)
    }

    override fun onStop() {
        subs.forEach { it() }
        subs.clear()
        super.onStop()
    }

    override fun build(column: LinearLayout) {
        val ctx = column.context
        val st = GsiInstallJob.state

        val actionCard = Cards.section(column, "GSI TrebleDroid (RisingOS / AOSP)", rows = true)
        CardRows.text(
            actionCard,
            "Alvo MVP: Doze-off/Rising-revived_treble (2026-12-07, A17 QPR2). Perfil pré-selecionado: GSI Treble (Bluetooth desligado por padrão, /product e /system_ext isolados).",
            R.style.OneOS_Text_Caption,
        )
        Cards.row(
            actionCard,
            OuiIcons.drawable.ic_oui_folder_open,
            "Selecionar arquivo GSI",
            "Aceita .img.xz, .img.gz, .img ou .zip",
        ) {
            if (!st.busy) (activity as? GsiInstallActivity)?.openPicker()
        }
        Cards.row(
            actionCard,
            OuiIcons.drawable.ic_oui_file_type_txt,
            "Exportar boot_summary.txt",
            "Compartilha o último resumo do watchdog de boot",
        ) {
            GsiInstallJob.exportBootSummary(ctx)
        }

        if (st.busy || st.stepLabel != null || st.message != null || st.error != null) {
            val progCard = Cards.section(column, "Progresso", rows = true)
            if (st.busy) {
                val bar = ProgressBar(ctx, null, android.R.attr.progressBarStyleHorizontal).apply {
                    max = 100
                    progress = st.progress
                    isIndeterminate = st.progress <= 0
                }
                val pad = (16 * resources.displayMetrics.density).toInt()
                val holder = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(pad, pad / 2, pad, pad / 2)
                    addView(bar)
                }
                progCard.addView(holder)
            }
            st.stepLabel?.let { lbl ->
                CardRows.tint(
                    Cards.row(progCard, OuiIcons.drawable.ic_oui_info_outline, lbl, "${st.progress}%"),
                    Level.INFO,
                )
            }
            st.message?.let { msg ->
                CardRows.text(progCard, msg, R.style.OneOS_Text_Caption)
            }
            st.error?.let { err ->
                CardRows.tint(
                    Cards.row(progCard, OuiIcons.drawable.ic_oui_block, "Falha", err),
                    Level.BLOCK,
                )
            }
        }

        val slots = Cards.section(column, "Slots GSI Instalados", rows = true)
        if (st.guests.isEmpty()) {
            CardRows.text(slots, "Nenhum slot GSI encontrado em /data/local/tmp/oneos/guests/.", R.style.OneOS_Text_Caption)
        } else {
            for (g in st.guests) {
                Cards.row(
                    slots,
                    OuiIcons.drawable.ic_oui_phone_outline,
                    g.id,
                    "${g.family} · ${g.fsType} · Android ${g.release} (SDK ${g.sdk}) — toque para ativar",
                ) {
                    if (!st.busy) GsiInstallJob.activateGuest(g.id, ctx)
                }
            }
        }
    }
}
