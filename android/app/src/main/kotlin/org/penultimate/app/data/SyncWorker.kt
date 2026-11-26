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

/** A sync round with the app closed, every [Settings.interval] minutes, when sync runs in the background. */
class SyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val sync = Sync.get(applicationContext, NotebookStore(applicationContext))
        return if (sync.inBackground()) Result.success() else Result.retry()
    }

    companion object {
        private const val NAME = "sync"

        /** Schedules the rounds as [settings] want them, or cancels them. */
        fun schedule(context: Context, settings: Settings, linked: Boolean) {
            val work = WorkManager.getInstance(context)
            if (!linked || settings.syncWhen != Settings.BACKGROUND) {
                work.cancelUniqueWork(NAME)
                return
            }
            val network = if (settings.wifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED
            val request = PeriodicWorkRequestBuilder<SyncWorker>(settings.interval.toLong(), TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(network).setRequiresBatteryNotLow(true).build())
                .build()
            work.enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, request)
        }
    }
}
