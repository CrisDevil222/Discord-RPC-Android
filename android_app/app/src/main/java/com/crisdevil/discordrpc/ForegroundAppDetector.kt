package com.crisdevil.discordrpc

import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.Process

data class PhoneSnapshot(
    val isScreenOn: Boolean,
    val foregroundPackage: String?,
    val batteryPercent: Int?,
    val deviceModel: String
)

class ForegroundAppDetector(private val context: Context) {
    private val usageStatsManager =
        context.getSystemService(Context.USAGE_STATS_SERVICE) as? UsageStatsManager
    private val powerManager =
        context.getSystemService(Context.POWER_SERVICE) as? PowerManager
    private val batteryManager =
        context.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager

    private var lastQueryMs: Long = 0L
    private var currentForegroundPkg: String? = null

    fun pollSnapshot(): PhoneSnapshot {
        val interactive = powerManager?.isInteractive ?: true
        val battery = batteryManager?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            ?.takeIf { it in 0..100 }
        val model = (Build.MODEL ?: "Android").replace('_', ' ').trim()

        if (!interactive) {
            return PhoneSnapshot(
                isScreenOn = false,
                foregroundPackage = currentForegroundPkg,
                batteryPercent = battery,
                deviceModel = model
            )
        }

        val usm = usageStatsManager ?: return PhoneSnapshot(true, currentForegroundPkg, battery, model)
        val now = System.currentTimeMillis()
        val start = if (lastQueryMs == 0L) {
            // Look back 2 hours on initial start so an already-open game is detected immediately
            now - 2 * 60 * 60 * 1000L
        } else {
            (lastQueryMs - 2_500L).coerceAtLeast(now - 10 * 60 * 1000L)
        }

        try {
            val events = usm.queryEvents(start, now)
            val event = UsageEvents.Event()
            var latestResumedPkg: String? = null
            var latestResumedTs = -1L

            while (events.hasNextEvent()) {
                events.getNextEvent(event)
                val type = event.eventType
                val pkg = event.packageName ?: continue
                if (pkg == "android" || pkg == "com.android.systemui") continue

                val isResumed = type == UsageEvents.Event.ACTIVITY_RESUMED || type == 1
                if (isResumed && event.timeStamp >= latestResumedTs) {
                    latestResumedTs = event.timeStamp
                    latestResumedPkg = pkg
                }
            }

            if (latestResumedPkg != null) {
                currentForegroundPkg = latestResumedPkg
            } else if (currentForegroundPkg == null) {
                // Fallback to most recently used package from queryUsageStats
                val stats = usm.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, now - 3_600_000L, now)
                currentForegroundPkg = stats
                    ?.filter { it.packageName != "android" && it.packageName != "com.android.systemui" }
                    ?.maxByOrNull { it.lastTimeUsed }
                    ?.packageName
            }
            lastQueryMs = now
        } catch (_: Exception) {
        }

        return PhoneSnapshot(
            isScreenOn = true,
            foregroundPackage = currentForegroundPkg,
            batteryPercent = battery,
            deviceModel = model
        )
    }

    companion object {
        fun hasUsageAccess(context: Context): Boolean {
            val appOps = context.getSystemService(Context.APP_OPS_SERVICE) as? AppOpsManager ?: return false
            val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                appOps.unsafeCheckOpNoThrow(
                    AppOpsManager.OPSTR_GET_USAGE_STATS,
                    Process.myUid(),
                    context.packageName
                )
            } else {
                @Suppress("DEPRECATION")
                appOps.checkOpNoThrow(
                    AppOpsManager.OPSTR_GET_USAGE_STATS,
                    Process.myUid(),
                    context.packageName
                )
            }
            if (mode == AppOpsManager.MODE_ALLOWED) return true
            val usm = context.getSystemService(Context.USAGE_STATS_SERVICE) as? UsageStatsManager ?: return false
            val now = System.currentTimeMillis()
            val stats = usm.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, now - 60_000L, now)
            return !stats.isNullOrEmpty()
        }
    }
}
