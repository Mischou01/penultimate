package org.penultimate.app.widget

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import org.penultimate.app.MainActivity
import org.penultimate.app.data.Captures

/** Scan, in Quick Settings: one tap from any app to the camera. */
class ScanTile : TileService() {
    override fun onStartListening() {
        // A button, not a switch: without this it is greyed out until first used.
        qsTile?.apply { state = Tile.STATE_INACTIVE; updateTile() }
    }

    override fun onClick() = if (isLocked) unlockAndRun(::scan) else scan()

    @SuppressLint("StartActivityAndCollapseDeprecated")
    private fun scan() {
        val intent = Intent(this, MainActivity::class.java).putExtra(Widgets.EXTRA_CAPTURE, Captures.Kind.SCAN.name)
            .setData(android.net.Uri.parse("penultimate-capture:tile")).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE))
        else @Suppress("DEPRECATION") startActivityAndCollapse(intent)
    }
}
