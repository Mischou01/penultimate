package org.penultimate.app.data

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** A sync round with the app closed, every [Settings.closedInterval] minutes, when sync runs automatically. */
class SyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val sync = Sync.get(applicationContext, NotebookStore(applicationContext))
        val done = sync.inBackground()
        // Even when nothing came in: Android drops the alarm when the exact-alarm permission is taken back.
        runCatching { Reminders.update(applicationContext) }
        return if (done) Result.success() else Result.retry()
    }

    companion object {
        private const val NAME = "sync"

        /** Schedules the rounds as [settings] want them, or cancels them; [network]: false for a folder on the phone. */
        fun schedule(context: Context, settings: Settings, linked: Boolean, network: Boolean = true) {
            val work = WorkManager.getInstance(context)
            if (!linked || settings.syncWhen != Settings.AUTO) {
                work.cancelUniqueWork(NAME)
                return
            }
            val needs = when {
                !network -> NetworkType.NOT_REQUIRED
                settings.wifiOnly -> NetworkType.UNMETERED
                else -> NetworkType.CONNECTED
            }
            val request = PeriodicWorkRequestBuilder<SyncWorker>(Settings.closedInterval(settings.interval).toLong(), TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(needs).setRequiresBatteryNotLow(true).build())
                .build()
            work.enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, request)
        }
    }
}
