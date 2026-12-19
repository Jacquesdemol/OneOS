package com.fahadali.oneos.guest

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.hardware.display.DisplayManager
import android.os.BatteryManager
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.TextView
import java.io.File
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Lightweight draggable guest telemetry pill (RF-07):
 * battery/skin temp (°C), active refresh rate (Hz), and instantaneous current (mA).
 * Updates every 2 s and pauses automatically on `ACTION_SCREEN_OFF`.
 */
class TelemetryOverlayService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private var wm: WindowManager? = null
    private var pill: TextView? = null
    private var params: WindowManager.LayoutParams? = null
    private var screenOn = true
    private var touchPassThrough = false
    private var skinZonePath: String? = null

    private val ticker = object : Runnable {
        override fun run() {
            if (screenOn && pill != null) {
                pill?.text = readTelemetryLine()
                handler.postDelayed(this, POLL_MS)
            }
        }
    }

    private val screenReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.action) {
                Intent.ACTION_SCREEN_OFF -> {
                    screenOn = false
                    handler.removeCallbacks(ticker)
                }
                Intent.ACTION_SCREEN_ON -> {
                    screenOn = true
                    handler.removeCallbacks(ticker)
                    handler.post(ticker)
                }
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        skinZonePath = findSkinThermalZone()
        startForegroundCompat()
        attachPill()
        registerReceiver(screenReceiver, IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_SCREEN_ON)
        })
        handler.post(ticker)
    }

    override fun onDestroy() {
        isRunning = false
        handler.removeCallbacks(ticker)
        runCatching { unregisterReceiver(screenReceiver) }
        pill?.let { runCatching { wm?.removeView(it) } }
        pill = null
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_TOGGLE_PASSTHROUGH) {
            touchPassThrough = !touchPassThrough
            params?.let { lp ->
                lp.flags = if (touchPassThrough) {
                    lp.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                } else {
                    lp.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()
                }
                pill?.let { runCatching { wm?.updateViewLayout(it, lp) } }
            }
        }
        return START_STICKY
    }

    private fun startForegroundCompat() {
        val nm = getSystemService(NotificationManager::class.java)
        val chId = "oneos_telemetry"
        nm.createNotificationChannel(
            NotificationChannel(chId, "OneOS Telemetria", NotificationManager.IMPORTANCE_MIN),
        )
        val n = Notification.Builder(this, chId)
            .setSmallIcon(R.drawable.ic_tile)
            .setContentTitle("OneOS Telemetria ativa")
            .setOngoing(true)
            .build()
        startForeground(NOTIF_ID, n)
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachPill() {
        val windowManager = getSystemService(WindowManager::class.java)
        wm = windowManager
        val tv = TextView(this).apply {
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setPadding(24, 10, 24, 10)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = 999f
                setColor(Color.argb(175, 22, 24, 30))
                setStroke(1, Color.argb(90, 255, 255, 255))
            }
            text = readTelemetryLine()
        }
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 24
            y = 140
        }
        var downX = 0f
        var downY = 0f
        var origX = 0
        var origY = 0
        tv.setOnTouchListener { _: View, ev: MotionEvent ->
            if (touchPassThrough) return@setOnTouchListener false
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX; downY = ev.rawY; origX = lp.x; origY = lp.y; true
                }
                MotionEvent.ACTION_MOVE -> {
                    lp.x = origX + (ev.rawX - downX).roundToInt()
                    lp.y = origY + (ev.rawY - downY).roundToInt()
                    runCatching { windowManager.updateViewLayout(tv, lp) }
                    true
                }
                else -> false
            }
        }
        pill = tv
        params = lp
        runCatching { windowManager.addView(tv, lp) }
    }

    private fun readTelemetryLine(): String {
        val batTemp = readSysInt("/sys/class/power_supply/battery/temp")?.let { it / 10.0 }
        val skinTemp = skinZonePath?.let { p -> readSysInt(p)?.let { if (it > 1000) it / 1000.0 else it / 10.0 } }
        val tempStr = when {
            skinTemp != null && batTemp != null -> "%.1f°/%.1f°C".format(skinTemp, batTemp)
            batTemp != null -> "%.1f°C".format(batTemp)
            else -> "--°C"
        }
        val hz = getSystemService(DisplayManager::class.java)
            ?.getDisplay(0)?.refreshRate?.roundToInt() ?: 0
        val ma = readCurrentMa()
        val maStr = if (ma != null) "${if (ma > 0) "+" else ""}${ma}mA" else "--mA"
        return "$tempStr • ${hz}Hz • $maStr"
    }

    private fun readCurrentMa(): Int? {
        val bm = getSystemService(BatteryManager::class.java)
        val rawProp = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW)
            ?.takeIf { it != Int.MIN_VALUE && it != 0 }
        val rawSys = readSysInt("/sys/class/power_supply/battery/current_now")
        val raw = rawProp ?: rawSys ?: return null
        return if (abs(raw) > 20_000) raw / 1000 else raw
    }

    private fun readSysInt(path: String): Int? =
        runCatching { File(path).readText().trim().toIntOrNull() }.getOrNull()

    private fun findSkinThermalZone(): String? {
        val base = File("/sys/class/thermal")
        val zones = base.listFiles { f -> f.name.startsWith("thermal_zone") } ?: return null
        for (z in zones) {
            val type = runCatching { File(z, "type").readText().trim().lowercase() }.getOrNull() ?: continue
            if (type.contains("skin") || type.contains("quiet") || type.contains("xo-therm")) {
                val temp = File(z, "temp")
                if (temp.canRead()) return temp.absolutePath
            }
        }
        return null
    }

    companion object {
        const val POLL_MS = 2000L
        const val NOTIF_ID = 4207
        const val ACTION_TOGGLE_PASSTHROUGH = "com.fahadali.oneos.guest.TELEMETRY_PASSTHROUGH"
        @Volatile var isRunning: Boolean = false
    }
}
