package org.penultimate.sync

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.DynamicTest
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.TestFactory
import org.junit.jupiter.api.io.TempDir
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest

private fun sha(text: String) = MessageDigest.getInstance("SHA-256").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }
private fun rev(text: String) = "h:" + sha(text).take(16)

/** The cloud of `spec/make_sync_scenarios.py`: path → text, revisions by content. */
private class MemRemote(files: Map<String, String>, revs: Map<String, String>) : Remote {
    val files = LinkedHashMap(files)
    val revs = HashMap(files.mapValues { (rel, text) -> revs[rel] ?: rev(text) })
    private val ids = HashMap<String, String>()
    private fun id(rel: String) = ids.getOrPut(rel) { "${ids.size + 1}" }

    override fun listing() = files.mapValues { (rel, text) -> RemoteFile(id(rel), rel, text.length.toLong(), revs.getValue(rel)) }
    override fun fetch(entry: RemoteFile, target: File) = target.writeText(files.getValue(entry.rel))
    override fun put(rel: String, source: File): RemoteFile {
        val text = source.readText()
        files[rel] = text
        revs[rel] = rev(text)
        return RemoteFile(id(rel), rel, text.length.toLong(), revs.getValue(rel))
    }
    override fun remove(entry: RemoteFile) {
        files.remove(entry.rel)
        revs.remove(entry.rel)
    }
}

class CloudSyncTest {
    @TempDir lateinit var tmp: File

    /** Every round in `spec/sync_scenarios/scenarios.json` ends here as it ends on the desktop. */
    @TestFactory
    fun scenarios(): List<DynamicTest> {
        val file = File(System.getProperty("scenarios"), "scenarios.json")
        return (Json.parseToJsonElement(file.readText()) as JsonArray).mapIndexed { i, s ->
            s as JsonObject
            DynamicTest.dynamicTest(s.str("name")!!) { play(s, File(tmp, "s$i")) }
        }
    }

    private fun play(s: JsonObject, dir: File) {
        val root = File(dir, "notebook").apply { mkdirs() }
        for ((rel, text) in s.texts("local")) File(root, rel).apply { parentFile.mkdirs(); writeText(text) }
        val remote = MemRemote(s.texts("remote"), s.texts("remote_revs"))
        val state = SyncState(File(dir, "state.json"))
        for ((rel, text) in s.texts("base")) {
            state.files[rel] = SyncState.Entry(sha(text), 0, 0, "", rev(text))
            if (Folder.isMerged(rel)) state.bases[rel] = text
            else if (Folder.isPage(rel) && s["no_page_bases"] == null) File(state.pageBases.apply { mkdirs() }, sha(text)).writeText(text)
        }
        (s["sent"] as? JsonObject)?.forEach { (rel, v) ->
            v as JsonObject
            state.sent[rel] = SyncState.Sent(v.str("text")?.let(::sha), v.str("rev"))
        }

        val expect = s["expect"] as JsonObject
        val error = expect.str("error")
        try {
            val kept = mutableListOf<String>()
            val report = CloudSync.syncOnce(root, remote, state, keepVersion = { kept += it.toString(Charsets.UTF_8) })
            val counts = expect["report"] as JsonObject
            assertEquals(
                listOf("uploaded", "downloaded", "deleted_here", "deleted_there", "conflicts", "merged").map { counts[it]!!.jsonPrimitive.int },
                listOf(report.uploaded, report.downloaded, report.deletedHere, report.deletedThere, report.conflicts, report.merged),
                "report",
            )
            assertEquals((counts["overruled"] as JsonArray).map { it.jsonPrimitive.content }, report.overruled, "overruled")
            assertEquals((expect["kept"] as JsonArray).map { it.jsonPrimitive.content }, kept, "kept in history")
            assertEquals(null, error, "no error")
        } catch (e: SyncError) {
            assertEquals(error, e.message)
        }
        assertEquals(expect.texts("local"), tree(root), "the folder")
        assertEquals(expect.texts("remote"), remote.files.mapKeys { norm(it.key) }.toSortedMap(), "the cloud")
        assertEquals(
            (expect["state"] as JsonObject).mapValues { (_, v) -> (v as JsonObject).let { it.str("d") to it.str("r") } },
            state.files.entries.associate { (rel, e) -> norm(rel) to (e.d to e.r) }.toSortedMap(),
            "agreed files",
        )
        assertEquals(expect.texts("bases"), state.bases.toSortedMap(), "bases")
        assertEquals(
            (expect["sent"] as JsonObject).mapValues { (_, v) -> (v as JsonObject).let { SyncState.Sent(it.str("d"), it.str("r")) } },
            state.sent.toSortedMap(),
            "sent",
        )
        assertEquals(
            (expect["page_bases"] as JsonArray).map { it.jsonPrimitive.content },
            state.pageBases.list().orEmpty().sorted(),
            "page bases",
        )
        expect["then"]?.let {
            val again = CloudSync.syncOnce(root, remote, state)
            assertEquals(it.jsonPrimitive.int, again.moved + again.conflicts, "a second round")
        }
    }

    private fun tree(root: File) = root.walkTopDown().filter { it.isFile }
        .map { it.relativeTo(root).invariantSeparatorsPath }
        .filter { !Folder.skipped(it) }
        .associate { norm(it) to File(root, it).readText() }
        .toSortedMap()

    private fun norm(rel: String) = rel.replace(Regex("\\d{8}-\\d{6}"), "<stamp>")

    private fun JsonObject.str(key: String) = (this[key] as? JsonPrimitive)?.contentOrNull
    private fun JsonObject.texts(key: String): Map<String, String> =
        (this[key] as? JsonObject)?.mapValues { (it.value as JsonPrimitive).content }.orEmpty().toSortedMap()

    // ── What the shared scenarios can't show ─────────────────────────

    private val drive = FakeDrive()
    private val root get() = File(tmp, "notebook")
    private val state by lazy { SyncState(File(tmp, "state.json")) }

    private fun notebook() {
        File(root, "Chemie").mkdirs()
        File(root, "workspace.json").writeText("""{"uid": "nb"}""")
        File(root, "Chemie/section.json").writeText("""{"page_order": ["a"]}""")
        File(root, "Chemie/a.page").writeText("a1")
    }

    @Test
    fun `a first round into an empty drive makes the folders and sends everything`() {
        notebook()
        val report = CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT), state)
        assertEquals(3, report.uploaded)
        assertEquals(setOf("Chemie"), drive.dirs)
        assertEquals("a1", drive.files.getValue("Chemie/a.page").decodeToString())
        assertEquals(0, CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT), state).moved)
    }

    @Test
    fun `a page deleted here goes to the drive's trash`() {
        notebook()
        CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT), state)
        File(root, "Chemie/a.page").delete()
        CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT), state)
        assertEquals(listOf("Chemie/a.page"), drive.trashed)
    }

    @Test
    fun `a page saved again while it was on its way is sent next round, and not taken for news`() {
        notebook()
        val folder = DriveFolder(drive, FakeDrive.ROOT)
        CloudSync.syncOnce(root, folder, state)
        val page = File(root, "Chemie/a.page")
        page.writeText("a2")
        val saving = object : Remote by folder {
            override fun put(rel: String, source: File): RemoteFile = folder.put(rel, source).also {
                if (rel == "Chemie/a.page") page.apply { writeText("a3"); setLastModified(lastModified() + 2000) }
            }
        }
        val first = CloudSync.syncOnce(root, saving, state)
        assertEquals(listOf("Chemie/a.page"), first.deferred)
        assertTrue("Chemie/a.page" in state.sent)
        val second = CloudSync.syncOnce(root, folder, state)
        assertEquals(1, second.uploaded)
        assertEquals(0, second.downloaded + second.conflicts)
        assertEquals("a3", drive.files.getValue("Chemie/a.page").decodeToString())
    }

    @Test
    fun `the backup hook runs once, before the first file here is replaced`() {
        notebook()
        val folder = DriveFolder(drive, FakeDrive.ROOT)
        CloudSync.syncOnce(root, folder, state)
        drive.put("Chemie/a.page", "a2")
        drive.put("Chemie/section.json", """{"page_order": ["a", "b"]}""")
        var calls = 0
        var seen = ""
        CloudSync.syncOnce(root, folder, state, beforeOverwrite = { calls++; seen = File(root, "Chemie/a.page").readText() })
        assertEquals(1, calls)
        assertEquals("a1", seen)
        assertEquals("a2", File(root, "Chemie/a.page").readText())
    }

    @Test
    fun `a phone that only received so far sends just what changed on it in its first two-way round`() {
        drive.put("workspace.json", """{"uid": "nb"}""")
        drive.put("Chemie/section.json", """{"page_order": ["a"]}""")
        drive.put("Chemie/a.page", "a1")
        drive.put("agenda.json", """{"todos": []}""")
        val folder = DriveFolder(drive, FakeDrive.ROOT)
        Mirror.pull(root, folder, state)
        assertEquals(setOf("workspace.json", "Chemie/section.json", "agenda.json"), state.bases.keys)
        drive.fetched.clear()
        File(root, "agenda.json").writeText("""{"todos": [{"uid": "t1"}]}""")
        val report = CloudSync.syncOnce(root, folder, SyncState.load(state.file))
        assertEquals(Report(uploaded = 1), report)
        assertEquals(emptyList<String>(), drive.fetched)
        assertEquals("""{"todos": [{"uid": "t1"}]}""", drive.files.getValue("agenda.json").decodeToString())
    }

    @Test
    fun `the state keeps bases and unrecorded uploads across a save`() {
        state.bases["workspace.json"] = "{}"
        state.sent["Chemie/a.page"] = SyncState.Sent("abc", null)
        state.files["x"] = SyncState.Entry(null, 1, 2, "3", "r")
        state.save()
        val back = SyncState.load(state.file)
        assertEquals(state.bases, back.bases)
        assertEquals(state.sent, back.sent)
        assertEquals(state.files, back.files)
    }

    @Test
    fun `a kDrive upload names the file and folder and sends the bytes`() {
        val src = File(tmp, "a b.page").apply { writeText("ink") }
        var seen: Triple<String, String, Body?>? = null
        val reply = """{"result":"success","data":{"id":9,"name":"a b.page","parent_id":5,"type":"file","size":3,"hash":"xxh3:1"}}"""
        val kd = KDrive("t", 1, Http { req, read -> seen = Triple(req.method, req.url, req.body); read(Reply(reply.byteInputStream())) })
        val item = kd.upload("5", "a b.page", src, null)
        assertEquals("POST", seen!!.first)
        assertTrue(seen!!.second.contains("/3/drive/1/upload?directory_id=5&file_name=a+b.page&total_size=3&conflict=version"))
        assertEquals(src, seen!!.third?.file)
        assertEquals(Item("9", "a b.page", "5", false, 3, "xxh3:1"), item)
    }

    @Test
    fun `a merged file keeps letters outside ASCII as they are`() {
        notebook()
        val folder = DriveFolder(drive, FakeDrive.ROOT)
        File(root, "Chemie/section.json").writeText("""{"title": "Chemie", "page_order": ["a"]}""")
        CloudSync.syncOnce(root, folder, state)
        File(root, "Chemie/section.json").writeText("""{"title": "Säuren", "page_order": ["a"]}""")
        drive.put("Chemie/section.json", """{"title": "Chemie", "page_order": ["a", "b"]}""")
        CloudSync.syncOnce(root, folder, state)
        val merged = File(root, "Chemie/section.json").readText()
        assertEquals("{\n  \"title\": \"Säuren\",\n  \"page_order\": [\n    \"a\",\n    \"b\"\n  ]\n}", merged)
        assertTrue(Files.readString(File(root, "Chemie/section.json").toPath()) == drive.files.getValue("Chemie/section.json").decodeToString())
    }

    /** [folder], but what happens just before a file is sent can be chosen. */
    private fun before(folder: DriveFolder, act: (rel: String, source: File) -> Unit) = object : Remote by folder {
        override fun put(rel: String, source: File): RemoteFile {
            act(rel, source)
            return folder.put(rel, source)
        }
    }

    @Test
    fun `a page renamed mid-round does not stop the others`() {
        notebook()
        File(root, "Chemie/b.page").writeText("b1")
        val folder = DriveFolder(drive, FakeDrive.ROOT)
        val renaming = before(folder) { rel, source ->
            if (rel == "Chemie/a.page") source.renameTo(File(root, "Chemie/c.page"))
            if (!source.isFile) throw java.io.FileNotFoundException(rel)
        }
        assertEquals(listOf("Chemie/a.page"), CloudSync.syncOnce(root, renaming, state).deferred)
        assertEquals("b1", drive.files.getValue("Chemie/b.page").decodeToString())
        assertTrue(state.sent.isEmpty())
        CloudSync.syncOnce(root, folder, state)
        assertEquals("a1", drive.files.getValue("Chemie/c.page").decodeToString())
        assertTrue("Chemie/a.page" !in drive.files)
    }

    @Test
    fun `a file the drive refuses does not hold up the others, and is told about`() {
        notebook()
        val refusing = before(DriveFolder(drive, FakeDrive.ROOT)) { rel, _ -> if (rel == "Chemie/a.page") throw DriveError("too big", 413) }
        File(root, "Chemie/b.page").writeText("b1")
        val e = runCatching { CloudSync.syncOnce(root, refusing, state) }.exceptionOrNull()
        assertEquals("Chemie/a.page: too big", e?.message)
        assertEquals("b1", drive.files.getValue("Chemie/b.page").decodeToString())
    }

    @Test
    fun `an outage still ends the round where it is`() {
        notebook()
        var tries = 0
        val offline = before(DriveFolder(drive, FakeDrive.ROOT)) { _, _ -> tries++; throw DriveError("Couldn't reach kDrive") }
        assertEquals("Couldn't reach kDrive", runCatching { CloudSync.syncOnce(root, offline, state) }.exceptionOrNull()?.message)
        assertEquals(1, tries)
    }

    @Test
    fun `an edit made there during a long round survives, whatever was done here`() {
        for (deletedHere in listOf(false, true)) {
            root.deleteRecursively()
            notebook()
            val drive = FakeDrive()
            val state = SyncState(File(tmp, "state-$deletedHere.json"))
            var clock = 0L
            CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT) { clock }, state)
            val page = File(root, "Chemie/a.page")
            if (deletedHere) page.delete() else page.writeText("ours, longer")
            val folder = DriveFolder(drive, FakeDrive.ROOT) { clock }
            val slow = object : Remote by folder {
                override fun listing() = folder.listing().also { clock += 60_000; drive.put("Chemie/a.page", "theirs") }
            }
            assertEquals(listOf("Chemie/a.page"), CloudSync.syncOnce(root, slow, state).deferred)
            assertEquals("theirs", drive.files.getValue("Chemie/a.page").decodeToString())
            CloudSync.syncOnce(root, DriveFolder(drive, FakeDrive.ROOT) { clock }, state)
            val here = File(root, "Chemie").listFiles()!!.filter { it.name.endsWith(".page") }.map { it.readText() }
            assertEquals(if (deletedHere) setOf("theirs") else setOf("theirs", "ours, longer"), here.toSet())
        }
    }

    @Test
    fun `a link taken back mid-round stops it and is not written again`() {
        notebook()
        File(root, "Chemie/b.page").writeText("b1")
        val stopping = before(DriveFolder(drive, FakeDrive.ROOT)) { rel, _ -> if (rel == "Chemie/a.page") state.retired = true }
        CloudSync.syncOnce(root, stopping, state)
        assertTrue("Chemie/b.page" !in drive.files)
        assertTrue(!state.file.exists())
    }
}
