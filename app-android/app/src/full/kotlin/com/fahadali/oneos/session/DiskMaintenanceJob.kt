package com.fahadali.oneos.session

import android.content.ClipboardManager
import android.content.Context
import android.os.Handler
import android.os.Looper
import com.fahadali.oneos.core.model.GuestConfig
import com.fahadali.oneos.core.root.RootScript
import com.fahadali.oneos.core.root.RootShell
import java.util.concurrent.Executors

/**
 * Background root runner for Phase 2 storage X-Ray, 1-tap maintenance,
 * per-guest config sync, runtime thermal profiles, Wi-Fi export, and
 * ephemeral clipboard staging (RF-02, RF-03, RF-04, RF-05, RF-06).
 */
object DiskMaintenanceJob {
    private val exec = Executors.newSingleThreadExecutor { r -> Thread(r, "oneos-phase2") }
    private val main = Handler(Looper.getMainLooper())
    private val listeners = mutableListOf<() -> Unit>()

    data class DiskStats(
        val active: Boolean = false,
        val rawRealBytes: Long = 0L,
        val rawApparentBytes: Long = 0L,
        val payloadsRealBytes: Long = 0L,
        val payloadsApparentBytes: Long = 0L,
        val dalvikBytes: Long = 0L,
        val dataAppBytes: Long = 0L,
        val logsBytes: Long = 0L,
        val cachesBytes: Long = 0L,
        val reclaimableBytes: Long = 0L,
    )

    data class State(
        val busy: Boolean = false,
        val stats: DiskStats? = null,
        val message: String? = null,
        val error: String? = null,
    )

    @Volatile var state: State = State()
        private set

    fun observe(fn: () -> Unit): () -> Unit {
        listeners += fn
        return { listeners -= fn }
    }

    private fun update(s: State) {
        state = s
        main.post { listeners.toList().forEach { it() } }
    }

    private data class ShellRes(val exit: Int, val stdout: String, val stderr: String)

    private fun runRoot(cmd: String, timeoutMs: Long = 120_000L): ShellRes {
        val sb = StringBuilder()
        val end = RootShell(cmd).run(
            feed = null,
            onLine = { l -> sb.append(l).append('\n') },
            silenceLimitMs = { timeoutMs },
            totalLimitMs = timeoutMs,
        )
        return ShellRes(end.exitCode ?: -1, sb.toString(), end.stderr.ifBlank { end.error.orEmpty() })
    }

    fun refreshStats() {
        if (state.busy) return
        update(state.copy(busy = true, error = null, message = "Analisando uso de disco…"))
        exec.execute {
            val s = RootScript.STAGE
            val res = runRoot("sh $s/disk_maint.sh stats $s")
            if (res.exit != 0) {
                update(state.copy(busy = false, error = res.stderr.ifBlank { "disk_maint.sh exit ${res.exit}" }, message = null))
                return@execute
            }
            val kv = res.stdout.lineSequence()
                .mapNotNull { l -> val i = l.indexOf('='); if (i > 0) l.substring(0, i) to l.substring(i + 1).trim() else null }
                .toMap()
            val stats = DiskStats(
                active = kv["active"] == "1",
                rawRealBytes = kv["raw_real_bytes"]?.toLongOrNull() ?: 0L,
                rawApparentBytes = kv["raw_apparent_bytes"]?.toLongOrNull() ?: 0L,
                payloadsRealBytes = kv["payloads_real_bytes"]?.toLongOrNull() ?: 0L,
                payloadsApparentBytes = kv["payloads_apparent_bytes"]?.toLongOrNull() ?: 0L,
                dalvikBytes = kv["dalvik_bytes"]?.toLongOrNull() ?: 0L,
                dataAppBytes = kv["data_app_bytes"]?.toLongOrNull() ?: 0L,
                logsBytes = kv["logs_bytes"]?.toLongOrNull() ?: 0L,
                cachesBytes = kv["caches_bytes"]?.toLongOrNull() ?: 0L,
                reclaimableBytes = kv["reclaimable_bytes"]?.toLongOrNull() ?: 0L,
            )
            update(State(busy = false, stats = stats, message = null, error = null))
        }
    }

    fun compactImages() {
        if (state.busy) return
        update(state.copy(busy = true, error = null, message = "Compactando imagens esparsas (fallocate -d)…"))
        exec.execute {
            val s = RootScript.STAGE
            val res = runRoot("sh $s/disk_maint.sh compact $s", timeoutMs = 180_000L)
            if (res.exit == 3) {
                update(state.copy(busy = false, error = "O guest está ativo ou montado. Pare o guest antes de compactar a imagem.", message = null))
                return@execute
            }
            if (res.exit != 0) {
                update(state.copy(busy = false, error = res.stderr.ifBlank { "Erro ao compactar (exit ${res.exit})" }, message = null))
                return@execute
            }
            val freed = res.stdout.lineSequence().firstOrNull { it.startsWith("freed_bytes=") }?.substringAfter('=')?.toLongOrNull() ?: 0L
            update(state.copy(busy = false, message = "Compactação concluída: ${freed / (1024 * 1024)} MB liberados.", error = null))
            refreshStats()
        }
    }

    fun clearCaches(includeDalvik: Boolean) {
        if (state.busy) return
        update(state.copy(busy = true, error = null, message = "Limpando caches do guest…"))
        exec.execute {
            val s = RootScript.STAGE
            val opt = if (includeDalvik) " --include-dalvik" else ""
            val res = runRoot("sh $s/disk_maint.sh clear-caches $s$opt", timeoutMs = 120_000L)
            if (res.exit == 3) {
                update(state.copy(busy = false, error = "O guest está ativo ou montado. Pare o guest antes de limpar os caches.", message = null))
                return@execute
            }
            if (res.exit != 0) {
                update(state.copy(busy = false, error = res.stderr.ifBlank { "Erro ao limpar caches (exit ${res.exit})" }, message = null))
                return@execute
            }
            val freed = res.stdout.lineSequence().firstOrNull { it.startsWith("freed_bytes=") }?.substringAfter('=')?.toLongOrNull() ?: 0L
            update(state.copy(busy = false, message = "Caches limpos: ${freed / (1024 * 1024)} MB liberados.", error = null))
            refreshStats()
        }
    }

    fun clearLogs() {
        if (state.busy) return
        update(state.copy(busy = true, error = null, message = "Removendo logs antigos (mantendo os 2 últimos)…"))
        exec.execute {
            val s = RootScript.STAGE
            val res = runRoot("sh $s/disk_maint.sh clear-logs $s")
            if (res.exit != 0) {
                update(state.copy(busy = false, error = res.stderr.ifBlank { "Erro ao limpar logs (exit ${res.exit})" }, message = null))
                return@execute
            }
            val freed = res.stdout.lineSequence().firstOrNull { it.startsWith("freed_bytes=") }?.substringAfter('=')?.toLongOrNull() ?: 0L
            update(state.copy(busy = false, message = "Logs antigos removidos: ${freed / (1024 * 1024)} MB liberados.", error = null))
            refreshStats()
        }
    }

    fun syncConfigAndThermal(config: GuestConfig) {
        exec.execute {
            val s = RootScript.STAGE
            runRoot(GuestConfigStore.stageWriteCommand(config))
            runRoot("sh $s/thermal_profile.sh apply ${config.performance.thermalProfile.id} $s")
        }
    }

    fun exportWifiNow(ctx: Context, config: GuestConfig) {
        if (state.busy) return
        update(state.copy(busy = true, error = null, message = "Exportando redes Wi-Fi do Host…"))
        exec.execute {
            val s = RootScript.STAGE
            GuestConfigStore.save(ctx, config.copy(continuity = config.continuity.copy(wifiSyncDone = false)))
            val res = runRoot("sh $s/continuity_bridge.sh wifi-export $s")
            if (res.exit != 0) {
                update(state.copy(busy = false, error = res.stderr.ifBlank { "Falha ao ler WifiConfigStore.xml" }, message = null))
                return@execute
            }
            val n = res.stdout.lineSequence().firstOrNull { it.startsWith("networks=") }?.substringAfter('=')?.trim() ?: "0"
            update(state.copy(busy = false, message = "$n rede(s) Wi-Fi pronta(s) para importação no próximo boot do guest.", error = null))
        }
    }

    fun stageClipboardFromHost(ctx: Context, ttlSec: Int = GuestConfig.DEFAULT_CLIPBOARD_TTL_SEC) {
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
        val item = cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0) ?: return
        val text = item.text?.toString()?.takeIf { it.isNotEmpty() } ?: return
        if (text.toByteArray(Charsets.UTF_8).size > 65536) return
        exec.execute {
            val s = RootScript.STAGE
            val b64 = android.util.Base64.encodeToString(text.toByteArray(Charsets.UTF_8), android.util.Base64.NO_WRAP)
            runRoot("printf '%s' '$b64' | base64 -d | sh $s/continuity_bridge.sh clip-write $s $ttlSec")
        }
    }
}
