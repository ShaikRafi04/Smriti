package com.smriti.app

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Future

/** Runs background schedule/audio sync via JobScheduler instead of a raw goAsync thread. */
class SyncJobService : JobService() {
    private val executor: ExecutorService = Executors.newSingleThreadExecutor()
    private var running: Future<*>? = null

    override fun onStartJob(params: JobParameters): Boolean {
        if (running?.isDone == false) return true
        running = executor.submit {
            try {
                Sync.run(applicationContext)
            } finally {
                jobFinished(params, false)
            }
        }
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        running?.cancel(true)
        return false
    }

    override fun onDestroy() {
        running?.cancel(true)
        executor.shutdownNow()
        super.onDestroy()
    }

    companion object {
        const val JOB_ID = 1001
        private const val PERIOD_MS = 15 * 60_000L

        fun schedule(context: Context) {
            try {
                val scheduler = context.getSystemService(JobScheduler::class.java) ?: return
                val component = ComponentName(context, SyncJobService::class.java)
                val info = JobInfo.Builder(JOB_ID, component)
                    .setPeriodic(PERIOD_MS)
                    .setPersisted(true)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .build()
                scheduler.schedule(info)
            } catch (_: Exception) {
                // Scheduling failures must never crash the app; foreground sync still runs.
            }
        }
    }
}
