package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.io.File
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.net.URLDecoder
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap

/**
 * Google Drive over its REST API (v3), as the desktop's `src/io/gdrive.py`
 * uses it. The scope is `drive.file`: the app reaches only what it put on the
 * Drive, so one flat listing is the notebooks and nothing else. Google shows
 * an OAuth client only the files that client's project made, which is why the
 * phone signs in as the same client the desktop uses.
 */
class GDrive(
    private val client: GoogleClient,
    private val refreshToken: String,
    private val http: Http = UrlHttp,
    private val sleep: (Long) -> Unit = Thread::sleep,
) : Drive {
    override val label = "Google Drive"

    private fun access(): String {
        ACCESS[refreshToken]?.let { (token, until) -> if (System.currentTimeMillis() < until) return token }
        val granted = GoogleAuth.tokenRequest(http, mapOf(
            "grant_type" to "refresh_token",
            "refresh_token" to refreshToken,
            "client_id" to client.id,
            "client_secret" to client.secret,
        ))
        return keep(refreshToken, granted)
    }

    /** One request; a sign-in withdrawn before its hour was up is renewed once, Drive's rate limits waited out. */
    private fun open(method: String, url: String, body: Body? = null, read: (Reply) -> Unit) {
        for (attempt in 0..RETRIES) {
            try {
                return http.send(Request(method, url, bearer(access()), body, "Google Drive"), read)
            } catch (e: HttpStatus) {
                val error = apiError(e)
                when {
                    e.status == 401 && attempt == 0 -> ACCESS.remove(refreshToken)
                    e.status == 403 && "LimitExceeded" in error.code && attempt < RETRIES -> sleep(1000L shl attempt)
                    else -> throw error
                }
            }
        }
        throw AssertionError("unreachable")
    }

    private fun call(method: String, path: String, query: Map<String, String> = emptyMap(), body: JsonObject? = null): JsonObject {
        val url = "$API$path?" + form(mapOf("fields" to FIELDS) + query)
        var out: JsonObject? = null
        open(method, url, body?.let { Body("application/json", bytes = it.toString().toByteArray()) }) {
            out = Json.parseToJsonElement(it.body.readBytes().decodeToString().ifEmpty { "{}" }) as? JsonObject
        }
        return out ?: throw GDriveError("Google Drive sent something unreadable.")
    }

    private fun list(q: String): List<Item> {
        val found = mutableListOf<Item>()
        val query = mutableMapOf("q" to q, "fields" to "nextPageToken,files($FIELDS)", "pageSize" to "1000")
        while (true) {
            val page = call("GET", "/drive/v3/files", query)
            (page["files"] as? JsonArray)?.forEach { item(it)?.let(found::add) }
            query["pageToken"] = page.str("nextPageToken") ?: return found
        }
    }

    // ── The six calls ────────────────────────────────────────────────

    override fun children(dirId: String) = list("'$dirId' in parents and trashed=false")

    /**
     * Everything the app has on the Drive; [DriveFolder] keeps what is under
     * [dirId]. Drive lets two files in a folder share a name, which two devices
     * sending the same new file at once would get: the newer stays, the other
     * goes to the trash.
     */
    override fun tree(dirId: String): List<Item> {
        val kept = LinkedHashMap<Pair<String?, String>, Item>()
        val dirs = mutableListOf<Item>()
        for (item in list("trashed=false")) {
            if (item.dir) { dirs += item; continue }
            val key = item.parentId to item.name
            val twin = kept[key]
            if (twin == null) { kept[key] = item; continue }
            val (older, newer) = listOf(twin, item).sortedWith(compareBy({ it.modified }, { it.id }))
            kept[key] = newer
            trash(older.id)
        }
        return dirs + kept.values
    }

    override fun makeDir(parentId: String, name: String): Item {
        // Found before made: Drive would make a second folder of the same name.
        children(parentId).firstOrNull { it.dir && it.name == name }?.let { return it }
        val body = JsonObject(mapOf("name" to JsonPrimitive(name), "mimeType" to JsonPrimitive(FOLDER), "parents" to JsonArray(listOf(JsonPrimitive(parentId)))))
        return item(call("POST", "/drive/v3/files", body = body)) ?: throw GDriveError("Google Drive sent something unreadable.")
    }

    /** [source] as [name] in [dirId]; over the file [existing], when there is one. */
    override fun upload(dirId: String, name: String, source: File, existing: String?): Item {
        if (existing != null) {
            try {
                // Out of the trash too, had another device just deleted it: an edit beats a deletion.
                return sendFile("PATCH", "/upload/drive/v3/files/$existing", JsonObject(mapOf("trashed" to JsonPrimitive(false))), source)
            } catch (e: DriveError) {
                if (e.status != 404) throw e // 404: gone for good, so it is made anew
            }
        }
        val meta = JsonObject(mapOf("name" to JsonPrimitive(name), "parents" to JsonArray(listOf(JsonPrimitive(dirId)))))
        return sendFile("POST", "/upload/drive/v3/files", meta, source)
    }

    /** A resumable session sent in one piece: the one upload Drive takes at any size. */
    private fun sendFile(method: String, path: String, meta: JsonObject, source: File): Item {
        val url = "$API$path?" + form(mapOf("uploadType" to "resumable", "fields" to FIELDS))
        var session: String? = null
        open(method, url, Body("application/json", bytes = meta.toString().toByteArray())) { session = it.header("Location") }
        var out: JsonElement? = null
        open("PUT", session ?: throw GDriveError("Google Drive didn't open an upload."), Body("application/octet-stream", file = source)) {
            out = Json.parseToJsonElement(it.body.readBytes().decodeToString())
        }
        return out?.let(::item) ?: throw GDriveError("Google Drive sent something unreadable.")
    }

    override fun download(fileId: String, target: File) {
        open("GET", "$API/drive/v3/files/$fileId?alt=media") { reply -> target.outputStream().use { reply.body.copyTo(it) } }
    }

    /** Into Drive's own trash, where it can be restored for thirty days. */
    override fun trash(fileId: String) {
        call("PATCH", "/drive/v3/files/$fileId", body = JsonObject(mapOf("trashed" to JsonPrimitive(true))))
    }

    companion object {
        const val API = "https://www.googleapis.com"
        private const val FOLDER = "application/vnd.google-apps.folder"
        private const val FIELDS = "id,name,parents,mimeType,size,md5Checksum,modifiedTime"
        private const val RETRIES = 4

        /** Refresh token → (access token, good until ms), shared by every GDrive in the process. */
        private val ACCESS = ConcurrentHashMap<String, Pair<String, Long>>()

        internal fun keep(refreshToken: String, granted: JsonObject): String {
            val token = granted.str("access_token") ?: throw GDriveError("Google sent no sign-in back.")
            val goodFor = ((granted["expires_in"] as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull() ?: 3600.0) - 60
            ACCESS[refreshToken] = token to System.currentTimeMillis() + (goodFor * 1000).toLong()
            return token
        }

        /** A Drive file in the shape [DriveFolder] reads. */
        internal fun item(element: JsonElement): Item? {
            val o = element as? JsonObject ?: return null
            val id = o.str("id") ?: return null
            val size = o.str("size")?.toLongOrNull() ?: 0
            val modified = o.str("modifiedTime").orEmpty()
            val parent = (o["parents"] as? JsonArray)?.firstOrNull()?.let { (it as? JsonPrimitive)?.contentOrNull }
            return Item(id, o.str("name").orEmpty(), parent, o.str("mimeType") == FOLDER, size,
                o.str("md5Checksum") ?: "$size:$modified", modified = modified)
        }

        private fun apiError(e: HttpStatus): GDriveError {
            val error = (runCatching { Json.parseToJsonElement(e.text) }.getOrNull() as? JsonObject)?.get("error") as? JsonObject
            val code = (error?.get("errors") as? JsonArray).orEmpty().firstNotNullOfOrNull { (it as? JsonObject)?.str("reason") }.orEmpty()
            if (e.status == 401) return GDriveError("Google Drive didn't accept the sign-in.", 401, code)
            return GDriveError(error?.str("message") ?: "Google Drive answered ${e.status}.", e.status, code)
        }
    }
}

class GDriveError(message: String, status: Int = 0, code: String = "") : DriveError(message, status, code)

/** The OAuth client the app signs in as, made once in the Cloud Console (the desktop's `gdrive.Client`). */
data class GoogleClient(val id: String, val secret: String) {
    fun json() = JsonObject(mapOf("client_id" to JsonPrimitive(id), "client_secret" to JsonPrimitive(secret))).toString()

    companion object {
        /** The client in the Console's "Download JSON" file, or in [json]. */
        fun parse(text: String): GoogleClient? {
            val data = runCatching { Json.parseToJsonElement(text) }.getOrNull() as? JsonObject ?: return null
            val inner = (data["installed"] as? JsonObject) ?: data
            val id = inner.str("client_id")?.takeIf { it.isNotEmpty() } ?: return null
            val secret = inner.str("client_secret")?.takeIf { it.isNotEmpty() } ?: return null
            return GoogleClient(id, secret)
        }
    }
}

object GoogleAuth {
    const val AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    const val TOKEN_URL = "https://oauth2.googleapis.com/token"
    /** Where a client is made, and where the user can take the app's access away. */
    const val CLIENT_URL = "https://console.cloud.google.com/apis/credentials"
    const val SCOPE = "https://www.googleapis.com/auth/drive.file"

    internal fun tokenRequest(http: Http, fields: Map<String, String>): JsonObject {
        var out: JsonObject? = null
        try {
            http.send(Request("POST", TOKEN_URL, body = Body("application/x-www-form-urlencoded", bytes = form(fields).toByteArray()), name = "Google")) {
                out = Json.parseToJsonElement(it.body.readBytes().decodeToString()) as? JsonObject
            }
        } catch (e: HttpStatus) {
            val payload = runCatching { Json.parseToJsonElement(e.text) as? JsonObject }.getOrNull()
            val code = payload?.str("error").orEmpty()
            val text = when (code) {
                "invalid_grant" -> "Google no longer accepts this sign-in."
                "invalid_client", "unauthorized_client" -> "Google didn't accept the OAuth client."
                else -> payload?.str("error_description") ?: code.ifEmpty { "Google answered ${e.status}." }
            }
            throw GDriveError(text, if (code == "invalid_grant") 401 else e.status, code)
        }
        return out?.takeIf { it.str("access_token") != null } ?: throw GDriveError("Google sent no sign-in back.")
    }
}

/**
 * One sign-in through the browser, as on the desktop: open [url], then [await]
 * (off the main thread) Google sending the browser back to a port opened here,
 * which lives only that long. The page it shows then links back to the app
 * through [backLink].
 */
class GoogleSignIn(private val client: GoogleClient, private val backLink: String = "", private val http: Http = UrlHttp) {
    private val random = SecureRandom()
    private val verifier = token(64)
    private val state = token(16)
    private val server = ServerSocket(0, 8, InetAddress.getByName("127.0.0.1")).apply { soTimeout = 250 }
    private val redirect = "http://127.0.0.1:${server.localPort}"
    @Volatile private var cancelled = false

    val url: String = GoogleAuth.AUTH_URL + "?" + form(mapOf(
        "client_id" to client.id,
        "redirect_uri" to redirect,
        "response_type" to "code",
        "scope" to GoogleAuth.SCOPE,
        "state" to state,
        "code_challenge" to b64(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray())),
        "code_challenge_method" to "S256",
        "access_type" to "offline",
        // Without it Google hands out a refresh token only the first time.
        "prompt" to "consent",
    ))

    fun cancel() { cancelled = true }

    /** The refresh token, once the person has signed in. Blocks until then, five minutes at most. */
    fun await(timeoutMs: Long = 5 * 60_000L): String {
        val deadline = System.currentTimeMillis() + timeoutMs
        var answer: Map<String, String>? = null
        server.use {
            while (answer == null) {
                if (cancelled) throw GDriveError("Sign-in was cancelled.", code = "cancelled")
                if (System.currentTimeMillis() > deadline) throw GDriveError("Nobody signed in within five minutes.", code = "timeout")
                val socket = try { server.accept() } catch (e: SocketTimeoutException) { continue }
                socket.use { s ->
                    // A browser opens spare connections it never speaks on; one of those must not hold the answer up.
                    s.soTimeout = 2000
                    val line = runCatching { s.getInputStream().firstLine() }.getOrNull().orEmpty()
                    val query = parseQuery(line.split(" ").getOrNull(1)?.substringAfter('?', "").orEmpty())
                    val ours = query["state"] == state && ("code" in query || "error" in query)
                    if (ours) answer = query
                    val body = page(if (ours && "code" in query) "Signed in" else "Not signed in").toByteArray()
                    runCatching {
                        s.getOutputStream().apply {
                            write(("HTTP/1.1 ${if (ours) "200 OK" else "404 Not Found"}\r\nContent-Type: text/html; charset=utf-8\r\n" +
                                "Content-Length: ${body.size}\r\nConnection: close\r\n\r\n").toByteArray())
                            write(body)
                            flush()
                        }
                    }
                }
            }
        }
        val got = answer!!
        val code = got["code"] ?: throw GDriveError("Google didn't sign you in.", code = got["error"].orEmpty())
        val granted = GoogleAuth.tokenRequest(http, mapOf(
            "grant_type" to "authorization_code",
            "code" to code,
            "code_verifier" to verifier,
            "redirect_uri" to redirect,
            "client_id" to client.id,
            "client_secret" to client.secret,
        ))
        val refresh = granted.str("refresh_token")
        val scopes = granted.str("scope")?.split(" ") ?: listOf(GoogleAuth.SCOPE)
        if (refresh.isNullOrEmpty() || GoogleAuth.SCOPE !in scopes) throw GDriveError("Google didn't grant access to Drive. Sign in again and allow it.")
        GDrive.keep(refresh, granted)
        return refresh
    }

    private fun page(title: String) = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>" +
        "<title>Penultimate</title><body style='font-family:sans-serif;text-align:center;margin-top:20vh'><h2>$title</h2>" +
        if (backLink.isNotEmpty()) "<p><a href='$backLink' style='font-size:1.2em'>Back to Penultimate</a></p>" else "<p>You can go back to Penultimate.</p>"

    private fun token(bytes: Int) = b64(ByteArray(bytes).also(random::nextBytes))
    private fun b64(raw: ByteArray) = Base64.getUrlEncoder().withoutPadding().encodeToString(raw)

    private fun InputStream.firstLine(): String {
        val out = StringBuilder()
        while (true) {
            val c = read()
            if (c < 0 || c == '\n'.code) return out.toString().trimEnd('\r')
            out.append(c.toChar())
        }
    }

    private fun parseQuery(q: String) = q.split('&').filter { '=' in it }.associate {
        URLDecoder.decode(it.substringBefore('='), "UTF-8") to URLDecoder.decode(it.substringAfter('='), "UTF-8")
    }
}

/** `urllib.parse.urlencode`: spaces as `+`. */
internal fun form(fields: Map<String, String>) = fields.entries.joinToString("&") { (k, v) ->
    URLEncoder.encode(k, "UTF-8") + "=" + URLEncoder.encode(v, "UTF-8")
}

private fun JsonObject.str(key: String) = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
