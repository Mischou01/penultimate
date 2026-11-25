package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.api.io.TempDir
import java.io.File
import java.net.HttpURLConnection
import java.net.URI
import java.net.URLDecoder
import java.security.MessageDigest
import java.util.Base64

/**
 * Google, as far as the phone talks to it: the token endpoint and Drive v3,
 * held in memory and answering the shapes the real API answers with.
 */
private class FakeGoogle : Http {
    class F(val id: String, var name: String, var parent: String?, val folder: Boolean, var bytes: ByteArray = ByteArray(0),
            var trashed: Boolean = false, var modified: Int = 0)
    val files = LinkedHashMap<String, F>()
    val requests = mutableListOf<Request>()
    private var next = 0
    private var clock = 0
    private val sessions = HashMap<String, Pair<String?, JsonObject>>() // session → (file id to update, metadata)
    var tokenGrants = 0
    var rejectNextAccess = false
    var grantedScope = GoogleAuth.SCOPE

    fun id() = "g${next++}"

    fun add(name: String, parent: String?, bytes: ByteArray? = null) =
        F(id(), name, parent, bytes == null, bytes ?: ByteArray(0), modified = ++clock).also { files[it.id] = it }

    fun path(f: F): String = generateSequence(f) { files[it.parent] }.map { it.name }.toList().asReversed().joinToString("/")
    fun live(path: String) = files.values.filter { !it.trashed && !it.folder && path(it) == path }

    private fun json(f: F) = buildJsonObject {
        put("id", f.id); put("name", f.name)
        f.parent?.let { put("parents", JsonArray(listOf(JsonPrimitive(it)))) }
        put("mimeType", if (f.folder) "application/vnd.google-apps.folder" else "application/octet-stream")
        if (!f.folder) {
            put("size", f.bytes.size.toString())
            put("md5Checksum", MessageDigest.getInstance("MD5").digest(f.bytes).joinToString("") { "%02x".format(it) })
        }
        put("modifiedTime", "2026-11-25T10:%02d:00.000Z".format(f.modified))
    }

    private fun query(url: String) = url.substringAfter('?', "").split('&').filter { '=' in it }
        .associate { URLDecoder.decode(it.substringBefore('='), "UTF-8") to URLDecoder.decode(it.substringAfter('='), "UTF-8") }

    private fun fail(status: Int, reason: String = "") =
        HttpStatus(status, """{"error":{"code":$status,"message":"no","errors":[{"reason":"$reason"}]}}""")

    override fun send(request: Request, read: (Reply) -> Unit) {
        requests += request
        val url = request.url
        val body = request.body?.let { it.bytes ?: it.file!!.readBytes() }
        fun reply(o: Any, headers: Map<String, String> = emptyMap()) =
            read(Reply((if (o is ByteArray) o else o.toString().toByteArray()).inputStream()) { headers[it] })

        if (url == GoogleAuth.TOKEN_URL) {
            tokenGrants++
            val form = query("?" + body!!.decodeToString())
            if (form["client_secret"] != "s3cret") throw HttpStatus(401, """{"error":"invalid_client"}""")
            return reply(buildJsonObject {
                put("access_token", "access$tokenGrants"); put("expires_in", 3599); put("scope", grantedScope)
                if (form["grant_type"] == "authorization_code") put("refresh_token", "refresh-${form["code"]}")
            })
        }
        assertTrue(request.headers["Authorization"]?.startsWith("Bearer access") == true, "signed: $url")
        if (rejectNextAccess) { rejectNextAccess = false; throw fail(401) }

        val path = url.removePrefix(GDrive.API).substringBefore('?')
        val q = query(url)
        when {
            url.startsWith("https://upload.session/") -> {
                val (existing, meta) = sessions.remove(url)!!
                val f = existing?.let(files::get) ?: F(id(), meta["name"]!!.jsonPrimitive.content,
                    (meta["parents"] as JsonArray)[0].jsonPrimitive.content, false).also { files[it.id] = it }
                f.bytes = body!!
                f.modified = ++clock
                (meta["trashed"] as? JsonPrimitive)?.contentOrNull?.let { f.trashed = it.toBoolean() }
                reply(json(f))
            }
            path == "/drive/v3/files" && request.method == "GET" -> {
                val where = q.getValue("q")
                val parent = Regex("'([^']+)' in parents").find(where)?.groupValues?.get(1)
                val found = files.values.filter { !it.trashed && (parent == null || it.parent == parent || (parent == "root" && it.parent == null)) }
                reply(buildJsonObject { put("files", JsonArray(found.map(::json))) })
            }
            path == "/drive/v3/files" && request.method == "POST" -> {
                val meta = Json.parseToJsonElement(body!!.decodeToString()) as JsonObject
                val parent = (meta["parents"] as JsonArray)[0].jsonPrimitive.content
                reply(json(add(meta["name"]!!.jsonPrimitive.content, parent.takeIf { it != "root" })))
            }
            path.startsWith("/upload/drive/v3/files") -> {
                assertEquals("resumable", q["uploadType"])
                val meta = Json.parseToJsonElement(body!!.decodeToString()) as JsonObject
                val existing = path.removePrefix("/upload/drive/v3/files").removePrefix("/").ifEmpty { null }
                if (existing != null) {
                    assertEquals("PATCH", request.method)
                    if (existing !in files) throw fail(404, "notFound")
                }
                val session = "https://upload.session/${sessions.size + next}"
                sessions[session] = existing to meta
                reply("", mapOf("Location" to session))
            }
            path.startsWith("/drive/v3/files/") && q["alt"] == "media" -> reply(files.getValue(path.substringAfterLast('/')).bytes)
            path.startsWith("/drive/v3/files/") && request.method == "PATCH" -> {
                val f = files.getValue(path.substringAfterLast('/'))
                f.trashed = (Json.parseToJsonElement(body!!.decodeToString()) as JsonObject)["trashed"]!!.jsonPrimitive.content.toBoolean()
                reply(json(f))
            }
            else -> error("unexpected ${request.method} $url")
        }
    }
}

class GDriveTest {
    @TempDir lateinit var tmp: File
    private val google = FakeGoogle()
    private val client = GoogleClient("id.apps.googleusercontent.com", "s3cret")
    private fun drive(refresh: String = "refresh-1") = GDrive(client, refresh, google) {}

    private fun notebook(root: File) {
        File(root, "Chemie").mkdirs()
        File(root, "workspace.json").writeText("""{"uid": "nb"}""")
        File(root, "Chemie/section.json").writeText("""{"page_order": ["a"]}""")
        File(root, "Chemie/a.page").writeText("a1")
    }

    @Test
    fun `a notebook goes up into folders it makes, and comes down on another device`() {
        val home = drive().makeDir("root", "Penultimate")
        val q13 = drive().makeDir(home.id, "Q13")
        val laptop = File(tmp, "laptop").also(::notebook)
        val sent = CloudSync.syncOnce(laptop, DriveFolder(drive(), q13.id), SyncState(File(tmp, "l.json")))
        assertEquals(3, sent.uploaded)
        assertEquals(1, google.live("Penultimate/Q13/Chemie/a.page").size)

        val phone = File(tmp, "phone")
        val phoneState = SyncState(File(tmp, "p.json"))
        val got = CloudSync.syncOnce(phone, DriveFolder(drive(), q13.id), phoneState)
        assertEquals(3, got.downloaded)
        assertEquals("a1", File(phone, "Chemie/a.page").readText())

        // An edit on the phone goes back over the same file, as a new version.
        File(phone, "Chemie/a.page").writeText("a2 from the phone")
        assertEquals(1, CloudSync.syncOnce(phone, DriveFolder(drive(), q13.id), phoneState).uploaded)
        assertEquals("a2 from the phone", google.live("Penultimate/Q13/Chemie/a.page").single().bytes.decodeToString())
        assertEquals(1, CloudSync.syncOnce(laptop, DriveFolder(drive(), q13.id), SyncState.load(File(tmp, "l.json"))).downloaded)
        assertEquals("a2 from the phone", File(laptop, "Chemie/a.page").readText())

        // A deletion goes to Drive's trash, not away.
        File(phone, "Chemie/a.page").delete()
        assertEquals(1, CloudSync.syncOnce(phone, DriveFolder(drive(), q13.id), phoneState).deletedThere)
        assertTrue(google.files.values.single { it.name == "a.page" }.trashed)
        assertTrue(Regex("\"id\":\"g\\d+\"").containsMatchIn(phoneState.file.readText()), "Google's ids are kept as text")
    }

    @Test
    fun `an edit to a file another device trashed brings it back`() {
        val home = drive().makeDir("root", "Q13")
        val a = google.add("a.page", home.id, "a1".toByteArray()).apply { trashed = true }
        val src = File(tmp, "a.page").apply { writeText("a2") }
        val item = drive().upload(home.id, "a.page", src, a.id)
        assertEquals(a.id, item.id)
        assertFalse(a.trashed)
        assertEquals(2, google.requests.count { it.url.contains("upload") })
        assertEquals("PATCH", google.requests.first { it.url.contains("/upload/drive/v3/files/") }.method)
    }

    @Test
    fun `an edit to a file gone for good makes it anew`() {
        val home = drive().makeDir("root", "Q13")
        val src = File(tmp, "a.page").apply { writeText("a2") }
        val item = drive().upload(home.id, "a.page", src, "gone")
        assertEquals("a2", google.files.getValue(item.id).bytes.decodeToString())
    }

    @Test
    fun `two files of one name in a folder, the newer stays, the other goes to the trash`() {
        val home = drive().makeDir("root", "Q13")
        val old = google.add("a.page", home.id, "old".toByteArray())
        val new = google.add("a.page", home.id, "new".toByteArray())
        val listing = DriveFolder(drive(), home.id).listing()
        assertEquals(new.id, listing.getValue("a.page").id)
        assertTrue(old.trashed)
    }

    @Test
    fun `a folder is found before it is made, so there is never a second`() {
        val first = drive().makeDir("root", "Penultimate")
        assertEquals(first.id, drive().makeDir("root", "Penultimate").id)
        assertEquals(1, google.files.values.count { it.name == "Penultimate" })
    }

    @Test
    fun `an access token withdrawn early is renewed once, and a refusal after that is put in words`() {
        drive("refresh-renew").children("root")
        val grants = google.tokenGrants
        google.rejectNextAccess = true
        drive("refresh-renew").children("root")
        assertEquals(grants + 1, google.tokenGrants)
        val bad = GDrive(GoogleClient("id", "wrong"), "refresh-other", google) {}
        val e = assertThrows<GDriveError> { bad.children("root") }
        assertEquals("Google didn't accept the OAuth client.", e.message)
    }

    @Test
    fun `the client reads from the Console's download or from what the app saved`() {
        val console = """{"installed":{"client_id":"x.apps.googleusercontent.com","client_secret":"y","redirect_uris":["http://localhost"]}}"""
        assertEquals(GoogleClient("x.apps.googleusercontent.com", "y"), GoogleClient.parse(console))
        assertEquals(client, GoogleClient.parse(client.json()))
        assertEquals(null, GoogleClient.parse("""{"web":{}}"""))
    }

    @Test
    fun `signing in, the browser comes back to this device with a code, and the verifier matches the challenge`() {
        val signIn = GoogleSignIn(client, backLink = "intent:#Intent;package=org.penultimate.notes;end", http = google)
        val auth = signIn.url.substringAfter('?').split('&').associate {
            it.substringBefore('=') to URLDecoder.decode(it.substringAfter('='), "UTF-8")
        }
        assertEquals(GoogleAuth.SCOPE, auth["scope"])
        assertEquals("offline", auth["access_type"])
        var refresh: Result<String>? = null
        val waiting = Thread { refresh = runCatching { signIn.await(10_000) } }.apply { start() }

        // A stray request first (a favicon, a spare connection): turned away, the wait goes on.
        val stray = URI(auth.getValue("redirect_uri") + "/favicon.ico").toURL().openConnection() as HttpURLConnection
        assertEquals(404, stray.responseCode)
        val back = URI(auth.getValue("redirect_uri") + "/?state=${auth["state"]}&code=4%2Fabc&scope=x").toURL().openConnection() as HttpURLConnection
        assertEquals(200, back.responseCode)
        assertTrue(back.inputStream.readBytes().decodeToString().contains("Back to Penultimate"))
        waiting.join(10_000)

        assertEquals("refresh-4/abc", refresh!!.getOrThrow())
        val exchange = google.requests.last { it.url == GoogleAuth.TOKEN_URL }.body!!.bytes!!.decodeToString()
        val verifier = URLDecoder.decode(Regex("code_verifier=([^&]+)").find(exchange)!!.groupValues[1], "UTF-8")
        val challenge = Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray()))
        assertEquals(auth["code_challenge"], challenge)
        assertTrue(exchange.contains("redirect_uri=" + java.net.URLEncoder.encode(auth.getValue("redirect_uri"), "UTF-8")))
    }

    @Test
    fun `a sign-in that grants no Drive access is refused`() {
        google.grantedScope = "openid"
        val signIn = GoogleSignIn(client, http = google)
        val redirect = URLDecoder.decode(Regex("redirect_uri=([^&]+)").find(signIn.url)!!.groupValues[1], "UTF-8")
        val state = URLDecoder.decode(Regex("state=([^&]+)").find(signIn.url)!!.groupValues[1], "UTF-8")
        var result: Result<String>? = null
        val waiting = Thread { result = runCatching { signIn.await(10_000) } }.apply { start() }
        (URI("$redirect/?state=$state&code=c").toURL().openConnection() as HttpURLConnection).responseCode
        waiting.join(10_000)
        assertTrue(result!!.exceptionOrNull() is GDriveError)
    }
}
