package com.fahadali.oneos.session

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import com.fahadali.oneos.core.root.RootScript
import com.fahadali.oneos.core.root.RootShell
import java.io.File
import java.util.Locale
import java.util.concurrent.Executors

/**
 * Background root runner for TrebleDroid GSI installation (`gsi_install.sh`).
 * Copies SAF-picked archives to app external cache, invokes `gsi_install.sh` as
 * root with live `@@STEP` progress parsing, cleans up the temporary copy, and
 * exports `boot_summary.txt` from `/data/local/tmp/oneos/logs/gsi_latest/`.
 */
object GsiInstallJob {
    private val exec = Executors.newSingleThreadExecutor { r -> Thread(r, "oneos-gsi-install") }
    private val main = Handler(Looper.getMainLooper())
    private val listeners = mutableListOf<() -> Unit>()

    data class InstalledGuest(
        val id: String,
        val family: String,
        val fsType: String,
        val release: String,
        val sdk: String,
    )

    data class State(
        val busy: Boolean = false,
        val progress: Int = 0,
        val stepLabel: String? = null,
        val message: String? = null,
        val error: String? = null,
        val guests: List<InstalledGuest> = emptyList(),
        val lastInstalled: String? = null,
        val lastSummary: String? = null,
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

    fun sanitizeName(raw: String): String {
        val base = raw.substringAfterLast('/')
            .replace(Regex("\\.(img\\.xz|img\\.gz|img|zip)$", RegexOption.IGNORE_CASE), "")
            .lowercase(Locale.ROOT)
            .replace(' ', '-')
            .replace(Regex("[^a-z0-9._-]"), "")
            .trim('.', '_', '-')
            .take(48)
        return base.ifBlank { "rising-revived" }
    }

    fun queryDisplayName(ctx: Context, uri: Uri): String? = runCatching {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        }
    }.getOrNull()

    private fun shellQuote(s: String): String = "'" + s.replace("'", "'\"'\"'") + "'"

    private fun stepText(key: String): String = when (key) {
        "copy" -> "Copiando arquivo selecionado"
        "download" -> "Baixando release"
        "space" -> "Verificando espaço livre"
        "decompress" -> "Descompactando"
        "format" -> "Verificando formato (Sparse/FS)"
        "sar" -> "Validando layout SAR"
        "register" -> "Registrando Guest"
        "done" -> "Concluído"
        else -> key
    }

    private fun bundledScript(ctx: Context?): File? {
        val appCtx = ctx?.applicationContext ?: return null
        return runCatching {
            val sha = AppAssets.list(appCtx, "scripts")["gsi_install.sh"] ?: return null
            val bytes = appCtx.assets.open("oneos/files/$sha").use { it.readBytes() }
            if (com.fahadali.oneos.core.model.Hashes.sha256(bytes) != sha) return null
            File(appCtx.cacheDir, "gsi_install.sh").apply {
                writeBytes(bytes)
                setReadable(true, false)
            }
        }.getOrNull()
    }

    fun refreshGuests(ctx: Context? = null) {
        if (state.busy) return
        val appCtx = ctx?.applicationContext
        exec.execute {
            val s = RootScript.STAGE
            val script = bundledScript(appCtx)
            val scriptPath = script?.absolutePath ?: "$s/gsi_install.sh"
            val out = mutableListOf<InstalledGuest>()
            val res = RootShell("sh ${shellQuote(scriptPath)} --list --stage $s").run(
                feed = null,
                onLine = { line ->
                    if (line.startsWith("@@GUEST ")) {
                        val p = line.removePrefix("@@GUEST ").trim().split(Regex("\\s+"))
                        if (p.size >= 5) {
                            out += InstalledGuest(p[0], p[1], p[2], p[3], p[4])
                        }
                    }
                },
                silenceLimitMs = { 30_000L },
                totalLimitMs = 30_000L,
            )
            if (res.exitCode == 0) {
                update(state.copy(guests = out))
            }
        }
    }

    fun installFromUri(ctx: Context, uri: Uri, requestedName: String) {
        if (state.busy) return
        val name = sanitizeName(requestedName)
        val rawDisplay = queryDisplayName(ctx, uri) ?: "gsi_image.img.xz"
        val ext = when {
            rawDisplay.lowercase(Locale.ROOT).endsWith(".img.xz") -> ".img.xz"
            rawDisplay.lowercase(Locale.ROOT).endsWith(".img.gz") -> ".img.gz"
            rawDisplay.lowercase(Locale.ROOT).endsWith(".zip") -> ".zip"
            else -> ".img"
        }
        val appCtx = ctx.applicationContext
        update(state.copy(busy = true, progress = 2, stepLabel = stepText("copy"), message = "Preparando $rawDisplay…", error = null))
        exec.execute {
            val tmpDir = File(appCtx.getExternalFilesDir("gsi") ?: File(appCtx.cacheDir, "gsi"), "").apply { mkdirs() }
            val tmpFile = File(tmpDir, "import_${System.currentTimeMillis()}$ext")
            try {
                appCtx.contentResolver.openInputStream(uri)?.use { input ->
                    tmpFile.outputStream().use { output -> input.copyTo(output, bufferSize = 1 shl 20) }
                } ?: run {
                    update(state.copy(busy = false, progress = 0, stepLabel = null, error = "Não foi possível abrir o arquivo selecionado."))
                    return@execute
                }
                val s = RootScript.STAGE
                val script = bundledScript(appCtx)
                val scriptPath = script?.absolutePath ?: "$s/gsi_install.sh"
                val cmd = "sh ${shellQuote(scriptPath)} --file ${shellQuote(tmpFile.absolutePath)} --name ${shellQuote(name)} --stage $s"
                var lastErr: String? = null
                var okLine: String? = null
                val end = RootShell(cmd).run(
                    feed = null,
                    onLine = { line ->
                        when {
                            line.startsWith("@@STEP ") -> {
                                val parts = line.removePrefix("@@STEP ").trim().split(Regex("\\s+"))
                                val key = parts.getOrNull(0).orEmpty()
                                val pct = parts.getOrNull(1)?.toIntOrNull() ?: state.progress
                                update(state.copy(busy = true, progress = pct.coerceIn(0, 100), stepLabel = stepText(key), message = null))
                            }
                            line.startsWith("@@INFO ") -> {
                                update(state.copy(busy = true, message = line.removePrefix("@@INFO ").trim()))
                            }
                            line.startsWith("@@ERR ") -> {
                                lastErr = line.removePrefix("@@ERR ").trim()
                            }
                            line.startsWith("@@OK gsi_install ") -> {
                                okLine = line.removePrefix("@@OK gsi_install ").trim()
                            }
                        }
                    },
                    silenceLimitMs = { 600_000L },
                    totalLimitMs = 1_800_000L,
                )
                if (end.exitCode == 0 && okLine != null) {
                    update(
                        state.copy(
                            busy = false,
                            progress = 100,
                            stepLabel = stepText("done"),
                            lastInstalled = name,
                            message = "Guest '$name' registrado ($okLine). Ative em 'Ativar slot' para testar o boot.",
                            error = null,
                        ),
                    )
                    refreshGuests(appCtx)
                } else {
                    update(
                        state.copy(
                            busy = false,
                            progress = 0,
                            stepLabel = null,
                            error = lastErr ?: end.stderr.ifBlank { end.error ?: "gsi_install.sh saiu com código ${end.exitCode}" },
                        ),
                    )
                }
            } catch (t: Throwable) {
                update(state.copy(busy = false, progress = 0, stepLabel = null, error = t.message ?: t.javaClass.simpleName))
            } finally {
                tmpFile.delete()
            }
        }
    }

    fun activateGuest(guestId: String, ctx: Context? = null) {
        if (state.busy) return
        val name = sanitizeName(guestId)
        val appCtx = ctx?.applicationContext
        update(state.copy(busy = true, message = "Ativando slot '$name'…", error = null))
        exec.execute {
            val s = RootScript.STAGE
            val script = bundledScript(appCtx)
            val scriptPath = script?.absolutePath ?: "$s/gsi_install.sh"
            var err: String? = null
            val end = RootShell("sh ${shellQuote(scriptPath)} --activate ${shellQuote(name)} --stage $s").run(
                feed = null,
                onLine = { line ->
                    if (line.startsWith("@@ERR ")) err = line.removePrefix("@@ERR ").trim()
                },
                silenceLimitMs = { 60_000L },
                totalLimitMs = 60_000L,
            )
            if (end.exitCode == 0) {
                update(state.copy(busy = false, message = "Slot '$name' ativado em $s. Pronto para teste MVP (ONEOS_GSI_ALLOW_UNGUARDED=1 se sem overlay set).", error = null))
            } else {
                update(state.copy(busy = false, error = err ?: end.stderr.ifBlank { "Falha ao ativar (exit ${end.exitCode})" }))
            }
        }
    }

    fun exportBootSummary(ctx: Context) {
        if (state.busy) return
        val appCtx = ctx.applicationContext
        update(state.copy(busy = true, message = "Lendo boot_summary.txt…", error = null))
        exec.execute {
            val s = RootScript.STAGE
            val sb = StringBuilder()
            val end = RootShell("cat $s/logs/gsi_latest/boot_summary.txt").run(
                feed = null,
                onLine = { line -> sb.append(line).append('\n') },
                silenceLimitMs = { 15_000L },
                totalLimitMs = 15_000L,
            )
            val txt = sb.toString().trim()
            if (end.exitCode == 0 && txt.isNotEmpty()) {
                update(state.copy(busy = false, lastSummary = txt, message = "boot_summary.txt carregado (${txt.length} bytes).", error = null))
                main.post {
                    val share = Intent(Intent.ACTION_SEND)
                        .setType("text/plain")
                        .putExtra(Intent.EXTRA_SUBJECT, "OneOS RisingOS boot_summary.txt")
                        .putExtra(Intent.EXTRA_TEXT, txt)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    runCatching {
                        appCtx.startActivity(Intent.createChooser(share, "Exportar boot_summary.txt").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    }
                }
            } else {
                update(state.copy(busy = false, error = "Nenhum boot_summary.txt encontrado em $s/logs/gsi_latest/ ainda."))
            }
        }
    }
}
