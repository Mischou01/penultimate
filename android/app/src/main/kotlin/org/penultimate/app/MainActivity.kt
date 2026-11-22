package org.penultimate.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import org.penultimate.app.data.NotebookStore
import org.penultimate.app.ui.App
import org.penultimate.app.ui.PenultimateTheme

class MainActivity : ComponentActivity() {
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
