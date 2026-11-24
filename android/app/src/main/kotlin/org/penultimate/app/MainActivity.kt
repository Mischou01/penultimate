package org.penultimate.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.data.Sync
import org.penultimate.app.ui.App
import org.penultimate.app.ui.PenultimateTheme

class MainActivity : ComponentActivity() {
    private val sync by lazy { Sync.get(this, NotebookStore(applicationContext)) }

    override fun onStart() {
        super.onStart()
        sync.start()
    }

    override fun onStop() {
        sync.stop()
        super.onStop()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val store = NotebookStore(applicationContext)
        setContent {
            PenultimateTheme {
                App(store)
            }
        }
    }
}
