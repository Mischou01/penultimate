package org.penultimate.app.widget

import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import org.penultimate.app.MainActivity
import org.penultimate.app.R

/** The app icon's long-press menu: "New to-do" and "Search" are fixed (res/xml/shortcuts.xml), "Continue" follows the last page. */
internal object Shortcuts {
    private const val CONTINUE = "continue"

    fun update(context: Context, last: LastPage?) {
        val manager = context.getSystemService(ShortcutManager::class.java) ?: return
        if (last == null) {
            manager.removeDynamicShortcuts(listOf(CONTINUE))
            return
        }
        val intent = Intent(context, MainActivity::class.java).setAction(Intent.ACTION_MAIN).putExtra(Widgets.EXTRA_PAGE, last.uid)
        val shortcut = ShortcutInfo.Builder(context, CONTINUE)
            .setShortLabel("Continue")
            .setLongLabel(last.title.ifBlank { "Continue" }.take(25))
            .setIcon(Icon.createWithResource(context, R.drawable.ic_shortcut_page))
            .setIntent(intent)
            .build()
        runCatching { manager.pushDynamicShortcut(shortcut) }
    }
}
