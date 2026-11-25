package org.penultimate.sync

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI

/** What a request carries: a file streamed from disk, or a few bytes. */
class Body(val type: String, val file: File? = null, val bytes: ByteArray? = null) {
    val length get() = file?.length() ?: bytes!!.size.toLong()
}

class Request(
    val method: String,
    val url: String,
    val headers: Map<String, String> = emptyMap(),
    val body: Body? = null,
    /** Who is asked, for "Couldn't reach …". */
    val name: String = "the drive",
)

class Reply(val body: InputStream, private val headers: (String) -> String? = { null }) {
    fun header(name: String) = headers(name)
}

/** A status outside 2xx that waiting didn't fix. Each drive puts it in its own words. */
class HttpStatus(status: Int, val text: String) : DriveError("Answered $status.", status)

/** The HTTP the drives speak, retried as the desktop's `drive.send` is. */
fun interface Http {
    fun send(request: Request, read: (Reply) -> Unit)
}

fun bearer(token: String) = mapOf("Authorization" to "Bearer $token")

object UrlHttp : Http {
    private const val RETRIES = 4
    private const val TIMEOUT_MS = 60_000
    private val RETRY_STATUS = setOf(429, 502, 503, 504)

    override fun send(request: Request, read: (Reply) -> Unit) {
        var attempt = 0
        while (true) {
            val wait: Long
            try {
                val c = URI(request.url).toURL().openConnection() as HttpURLConnection
                c.connectTimeout = TIMEOUT_MS
                c.readTimeout = TIMEOUT_MS
                // HttpURLConnection knows no PATCH; Google's APIs take it this way.
                if (request.method == "PATCH") {
                    c.requestMethod = "POST"
                    c.setRequestProperty("X-HTTP-Method-Override", "PATCH")
                } else c.requestMethod = request.method
                for ((k, v) in request.headers) c.setRequestProperty(k, v)
                val body = request.body
                if (body != null) {
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", body.type)
                    c.setFixedLengthStreamingMode(body.length)
                    c.outputStream.use { out -> body.file?.inputStream()?.use { it.copyTo(out) } ?: out.write(body.bytes!!) }
                } else if (request.method in setOf("POST", "PUT", "PATCH")) {
                    c.doOutput = true
                    c.setFixedLengthStreamingMode(0)
                }
                try {
                    val status = c.responseCode
                    if (status in 200..299) return c.inputStream.use { read(Reply(it, c::getHeaderField)) }
                    if (status in RETRY_STATUS && attempt < RETRIES) {
                        wait = c.getHeaderField("Retry-After")?.toLongOrNull()?.coerceAtMost(60)?.times(1000) ?: (1000L shl attempt)
                    } else throw HttpStatus(status, c.errorStream?.use { it.readBytes().decodeToString() }.orEmpty())
                } finally {
                    c.disconnect()
                }
            } catch (e: IOException) {
                if (attempt >= RETRIES) throw DriveError("Couldn't reach ${request.name} (${e.message?.take(120)}).")
                Thread.sleep(1000L shl attempt)
                attempt++
                continue
            }
            Thread.sleep(wait)
            attempt++
        }
    }
}
