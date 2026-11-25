package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.longOrNull
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI
import java.net.URLEncoder

/**
 * Infomaniak kDrive over its REST API, as the desktop's `io/kdrive.py` uses it:
 * a personal token (Manager → Profile → Developer → API tokens, scope "drive")
 * and the drive's number. Every call blocks; run it off the main thread.
 */
class KDrive(private val token: String, val driveId: Long, private val http: Http = UrlHttp) : Drive {
    override val label = "kDrive"

    override fun children(dirId: Long) = listing(dirId, "child")

    override fun tree(dirId: Long) = listing(dirId, "unlimited")

    private fun listing(dirId: Long, depth: String): List<Item> {
        val found = mutableListOf<Item>()
        var cursor: String? = null
        do {
            val query = buildString {
                append("depth=$depth&limit=1000&with=hash")
                cursor?.let { append("&cursor=").append(URLEncoder.encode(it, "UTF-8")) }
            }
            val page = call("$API/3/drive/$driveId/files/$dirId/files?$query")
            (page["data"] as? JsonArray)?.forEach { item(it)?.let(found::add) }
            cursor = page.str("cursor")?.takeIf { page.bool("has_more") == true }
        } while (cursor != null)
        return found
    }

    override fun download(fileId: Long, target: File) {
        http.get("$API/2/drive/$driveId/files/$fileId/download", token) { body -> target.outputStream().use { body.copyTo(it) } }
    }

    override fun makeDir(parentId: Long, name: String): Item {
        val body = JsonObject(mapOf("name" to JsonPrimitive(name))).toString().toByteArray()
        return data(call("$API/3/drive/$driveId/files/$parentId/directory", "POST", Body("application/json", bytes = body)))
    }

    /** kDrive finds the file to replace by its name, so [existing] goes unused. */
    override fun upload(dirId: Long, name: String, source: File, existing: Long?): Item {
        val size = source.length()
        if (size > MAX_UPLOAD) throw DriveError("$name is over 1 GB, too big to send.")
        val query = "directory_id=$dirId&file_name=${URLEncoder.encode(name, "UTF-8")}&total_size=$size&conflict=version&with=hash"
        return data(call("$API/3/drive/$driveId/upload?$query", "POST", Body("application/octet-stream", file = source)))
    }

    override fun trash(fileId: Long) {
        call("$API/2/drive/$driveId/files/$fileId", "DELETE")
    }

    private fun data(payload: JsonObject) = payload["data"]?.let(::item) ?: throw DriveError("kDrive sent something unreadable.")

    /** The user's own folder at the drive's top, where the desktop puts "Penultimate". */
    fun privateSpace(): Item? = children(1).firstOrNull { it.visibility == "is_private_space" }

    private fun call(url: String, method: String = "GET", send: Body? = null): JsonObject {
        var body: JsonElement? = null
        http.send(method, url, token, send) { body = Json.parseToJsonElement(it.readBytes().decodeToString()) }
        val payload = body as? JsonObject ?: throw DriveError("kDrive sent something unreadable.")
        if (payload.str("result") != "success") throw payloadError(payload, 200)
        return payload
    }

    companion object {
        const val API = "https://api.infomaniak.com"
        /** Where a person makes the token (the desktop's `kdrive.TOKEN_URL`). */
        const val TOKEN_URL = "https://manager.infomaniak.com/v3/ng/accounts/token/list"
        const val WEB_URL = "https://ksuite.infomaniak.com/kdrive"
        /** The direct upload's own ceiling; a notebook's biggest file, a PDF, is nowhere near it. */
        const val MAX_UPLOAD = 1_000_000_000L

        /**
         * The drives [token] reaches, as (number, name), when kDrive will say;
         * empty when it won't, and the person types the number instead. The
         * call is the one kDrive's own apps start with; it isn't in the public
         * docs, so nothing here depends on it.
         */
        fun drives(token: String, http: Http = UrlHttp): List<Pair<Long, String>> = try {
            var body: JsonElement? = null
            http.get("$API/2/drive/init?with=drives", token) { body = Json.parseToJsonElement(it.readBytes().decodeToString()) }
            val data = (body as? JsonObject)?.get("data")
            val list = (data as? JsonObject)?.get("drives") ?: data
            (list as? JsonArray).orEmpty().mapNotNull { d ->
                val o = d as? JsonObject ?: return@mapNotNull null
                val id = o.long("id") ?: o.long("drive_id") ?: return@mapNotNull null
                id to (o.str("name") ?: "kDrive $id")
            }.distinctBy { it.first }
        } catch (e: Exception) {
            emptyList()
        }

        /** The drive's number from a pasted kDrive address, or from the bare number. */
        fun parseDriveId(text: String): Long? {
            val t = text.trim()
            t.toLongOrNull()?.let { return it }
            return Regex("/drive/(\\d+)").find(t)?.groupValues?.get(1)?.toLongOrNull()
        }

        internal fun item(element: JsonElement): Item? {
            val o = element as? JsonObject ?: return null
            val id = o.long("id") ?: return null
            // The content hash when there is one; else a stamp that moves with each version.
            val rev = o.str("hash") ?: "${o.long("size")}:${o.long("revised_at") ?: o.long("last_modified_at")}"
            return Item(id, o.str("name") ?: return null, o.long("parent_id"), o.str("type") == "dir",
                o.long("size") ?: 0, rev, o.str("visibility") ?: "")
        }

        internal fun payloadError(payload: JsonObject?, status: Int): DriveError {
            val error = payload?.get("error") as? JsonObject
            val code = error?.str("code").orEmpty()
            val text = error?.str("description") ?: code.ifEmpty { "kDrive refused the request." }
            return DriveError(text, status, code)
        }
    }
}

/** What a request carries: a file streamed from disk, or a few bytes. */
class Body(val type: String, val file: File? = null, val bytes: ByteArray? = null)

/** The one HTTP call the drives make, with a bearer token, retried as the desktop's `drive.send` is. */
fun interface Http {
    fun send(method: String, url: String, token: String, body: Body?, read: (InputStream) -> Unit)
}

fun Http.get(url: String, token: String, read: (InputStream) -> Unit) = send("GET", url, token, null, read)

object UrlHttp : Http {
    private const val RETRIES = 4
    private const val TIMEOUT_MS = 60_000

    override fun send(method: String, url: String, token: String, body: Body?, read: (InputStream) -> Unit) {
        var attempt = 0
        while (true) {
            val wait: Long
            try {
                val c = URI(url).toURL().openConnection() as HttpURLConnection
                c.connectTimeout = TIMEOUT_MS
                c.readTimeout = TIMEOUT_MS
                c.requestMethod = method
                c.setRequestProperty("Authorization", "Bearer $token")
                if (body != null) {
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", body.type)
                    c.setFixedLengthStreamingMode(body.file?.length() ?: body.bytes!!.size.toLong())
                    c.outputStream.use { out -> body.file?.inputStream()?.use { it.copyTo(out) } ?: out.write(body.bytes!!) }
                }
                try {
                    val status = c.responseCode
                    if (status in 200..299) return c.inputStream.use(read)
                    if (status in RETRY_STATUS && attempt < RETRIES) {
                        wait = c.getHeaderField("Retry-After")?.toLongOrNull()?.coerceAtMost(60)?.times(1000) ?: (1000L shl attempt)
                    } else throw statusError(status, c.errorStream)
                } finally {
                    c.disconnect()
                }
            } catch (e: IOException) {
                if (attempt >= RETRIES) throw DriveError("Couldn't reach kDrive (${e.message?.take(120)}).")
                Thread.sleep(1000L shl attempt)
                attempt++
                continue
            }
            Thread.sleep(wait)
            attempt++
        }
    }

    private val RETRY_STATUS = setOf(429, 502, 503, 504)

    private fun statusError(status: Int, body: InputStream?): DriveError {
        if (status == 401) return DriveError("kDrive didn't accept the token.", 401, "not_authorized")
        val payload = try { body?.use { Json.parseToJsonElement(it.readBytes().decodeToString()) } as? JsonObject } catch (e: Exception) { null }
        val found = KDrive.payloadError(payload, status)
        return if (found.code.isEmpty()) DriveError("kDrive answered $status.", status) else found
    }
}

private fun JsonObject.str(key: String) = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
private fun JsonObject.long(key: String) = (this[key] as? JsonPrimitive)?.longOrNull
private fun JsonObject.bool(key: String) = (this[key] as? JsonPrimitive)?.booleanOrNull
