package org.penultimate.app.data

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/**
 * A sync round with the app closed: every [Settings.closedInterval] minutes when
 * sync runs automatically, and [soon] when something made here waits to go out.
 */
class SyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val sync = Sync.get(applicationContext, NotebookStore(applicationContext))
        val done = sync.inBackground()
        // Even when nothing came in: Android drops the alarm when the exact-alarm permission is taken back.
        runCatching { Reminders.update(applicationContext) }
        return when {
            done -> Result.success()
            runAttemptCount < ATTEMPTS -> Result.retry()
            else -> Result.failure() // the next round has it
        }
    }

    companion object {
        private const val NAME = "sync"
        internal const val SOON = "sync-soon"
        private const val ATTEMPTS = 5

        private fun needs(settings: Settings, network: Boolean) = when {
            !network -> NetworkType.NOT_REQUIRED
            settings.wifiOnly -> NetworkType.UNMETERED
            else -> NetworkType.CONNECTED
        }

        /** One round in [delayMs], or once the network allows it. Android keeps the app alive for it, which it doesn't for the app's own timers. */
        fun soon(context: Context, settings: Settings, network: Boolean, delayMs: Long) {
            val request = OneTimeWorkRequestBuilder<SyncWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(needs(settings, network)).build())
                .setInitialDelay(delayMs, TimeUnit.MILLISECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(SOON, ExistingWorkPolicy.REPLACE, request)
        }

        /** Schedules the rounds as [settings] want them, or cancels them; [network]: false for a folder on the phone. */
        fun schedule(context: Context, settings: Settings, linked: Boolean, network: Boolean = true) {
            val work = WorkManager.getInstance(context)
            if (!linked || settings.syncWhen == Settings.HAND) work.cancelUniqueWork(SOON)
            if (!linked || settings.syncWhen != Settings.AUTO) {
                work.cancelUniqueWork(NAME)
                return
            }
            val request = PeriodicWorkRequestBuilder<SyncWorker>(Settings.closedInterval(settings.interval).toLong(), TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(needs(settings, network)).setRequiresBatteryNotLow(true).build())
                .build()
            work.enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, request)
        }
    }
}
