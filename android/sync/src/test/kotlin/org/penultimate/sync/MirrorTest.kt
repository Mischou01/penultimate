package org.penultimate.sync

import kotlinx.serialization.json.Json
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.api.io.TempDir
import java.io.File

/** A drive held in memory: path → bytes, with a revision bumped on every write. */
internal class FakeDrive : Drive {
    override val label = "fake"
    val files = LinkedHashMap<String, ByteArray>()
    private val revs = HashMap<String, Int>()
    private val ids = HashMap<String, String>()
    val fetched = mutableListOf<String>()
    var failAfter = Int.MAX_VALUE

    fun put(rel: String, text: String) {
        files[rel] = text.toByteArray()
        revs[rel] = (revs[rel] ?: 0) + 1
    }

    val dirs = mutableSetOf<String>()
    val trashed = mutableListOf<String>()

    private fun id(path: String) = ids.getOrPut(path) { "${ids.size + 100}" }
    private fun pathOf(id: String) = if (id == ROOT) "" else ids.entries.first { it.value == id }.key
    private fun under(dirId: String, name: String) = pathOf(dirId).let { if (it.isEmpty()) name else "$it/$name" }

    override fun makeDir(parentId: String, name: String): Item {
        val path = under(parentId, name)
        if (!dirs.add(path)) throw DriveError("exists")
        return Item(id(path), name, parentId, true, 0, "")
    }

    override fun upload(dirId: String, name: String, source: File, existing: String?): Item {
        val path = under(dirId, name)
        files[path] = source.readBytes()
        revs[path] = (revs[path] ?: 0) + 1
        return Item(id(path), name, dirId, false, files.getValue(path).size.toLong(), "v${revs[path]}")
    }

    override fun trash(fileId: String) {
        val path = pathOf(fileId)
        files.remove(path)
        trashed += path
    }

    override fun children(dirId: String) = tree(dirId).filter { it.parentId == dirId }

    override fun tree(dirId: String): List<Item> {
        val out = LinkedHashMap<String, Item>()
        for (dir in dirs) {
            val parts = dir.split("/")
            val parent = if (parts.size == 1) ROOT else id(parts.dropLast(1).joinToString("/"))
            out[dir] = Item(id(dir), parts.last(), parent, true, 0, "")
        }
        for ((rel, bytes) in files) {
            val parts = rel.split("/")
            for (i in 1 until parts.size) {
                val dir = parts.take(i).joinToString("/")
                val parent = if (i == 1) ROOT else id(parts.take(i - 1).joinToString("/"))
                out.getOrPut(dir) { Item(id(dir), parts[i - 1], parent, true, 0, "") }
            }
            val parent = if (parts.size == 1) ROOT else id(parts.dropLast(1).joinToString("/"))
            out[rel] = Item(id(rel), parts.last(), parent, false, bytes.size.toLong(), "v${revs[rel]}")
        }
        return out.values.toList()
    }

    override fun download(fileId: String, target: File) {
        if (fetched.size >= failAfter) throw DriveError("cut off")
        val rel = ids.entries.first { it.value == fileId }.key
        fetched += rel
        target.writeBytes(files.getValue(rel))
    }

    companion object { const val ROOT = "1" }
}

class MirrorTest {
    @TempDir lateinit var tmp: File
    private val drive = FakeDrive()
    private val folder get() = DriveFolder(drive, FakeDrive.ROOT)
    private val root get() = File(tmp, "notebook")
    private val state by lazy { SyncState(File(tmp, "state.json")) }

    private fun notebook() {
        drive.put("workspace.json", """{"uid": "nb"}""")
        drive.put("Chemie/section.json", """{"page_order": ["a"]}""")
        drive.put("Chemie/a.page", "a1")
        drive.put("assets/x.png", "png")
        drive.put(".history/a/1", "old")
    }

    private fun text(rel: String) = File(root, rel).readText()

    @Test
    fun `a first round brings the whole notebook, the notebook file last, but no history`() {
        notebook()
        val report = Mirror.pull(root, folder, state)
        assertEquals(4, report.downloaded)
        assertEquals("a1", text("Chemie/a.page"))
        assertFalse(File(root, ".history").exists())
        assertEquals("workspace.json", drive.fetched.last())
        assertEquals("Chemie/section.json", drive.fetched[drive.fetched.size - 2])
    }

    @Test
    fun `a later round fetches only what changed`() {
        notebook()
        Mirror.pull(root, folder, state)
        drive.fetched.clear()
        drive.put("Chemie/a.page", "a2")
        val report = Mirror.pull(root, folder, state)
        assertEquals(listOf("Chemie/a.page"), drive.fetched)
        assertEquals(1, report.downloaded)
        assertEquals("a2", text("Chemie/a.page"))
    }

    @Test
    fun `what went from the cloud goes here, empty folders with it`() {
        notebook()
        drive.put("Bio/section.json", "{}")
        drive.put("Bio/b.page", "b")
        Mirror.pull(root, folder, state)
        drive.files.remove("Bio/section.json")
        drive.files.remove("Bio/b.page")
        val report = Mirror.pull(root, folder, state)
        assertEquals(2, report.deletedHere)
        assertFalse(File(root, "Bio").exists())
        assertTrue(File(root, "Chemie/a.page").isFile)
    }

    @Test
    fun `files here the cloud never had go too, since the phone is a copy`() {
        notebook()
        File(root, "Chemie").mkdirs()
        File(root, "Chemie/stale.page").writeText("old push")
        Mirror.pull(root, folder, state)
        assertFalse(File(root, "Chemie/stale.page").exists())
    }

    @Test
    fun `a file changed here is fetched again`() {
        notebook()
        Mirror.pull(root, folder, state)
        File(root, "Chemie/a.page").apply { writeText("scribbled"); setLastModified(lastModified() - 5000) }
        Mirror.pull(root, folder, state)
        assertEquals("a1", text("Chemie/a.page"))
    }

    @Test
    fun `most of the notebook vanishing from the cloud deletes nothing`() {
        notebook()
        for (i in 0 until 30) drive.put("Chemie/p$i.page", "p")
        Mirror.pull(root, folder, state)
        for (i in 0 until 30) drive.files.remove("Chemie/p$i.page")
        assertThrows<SyncError> { Mirror.pull(root, folder, state) }
        assertTrue(File(root, "Chemie/p0.page").isFile)
    }

    @Test
    fun `a folder with no notebook in it is refused`() {
        drive.put("holiday.jpg", "jpg")
        assertThrows<SyncError> { Mirror.pull(root, folder, state) }
        assertFalse(File(root, "holiday.jpg").exists())
    }

    @Test
    fun `a round cut off part way picks up where it stopped, and the half download is no notebook yet`() {
        notebook()
        for (i in 0 until 6) drive.put("Chemie/p$i.page", "p")
        drive.failAfter = 3
        assertThrows<DriveError> { Mirror.pull(root, folder, state) }
        assertFalse(File(root, "workspace.json").exists())
        drive.failAfter = Int.MAX_VALUE
        drive.fetched.clear()
        Mirror.pull(root, folder, SyncState.load(state.file))
        assertEquals(10 - 3, drive.fetched.size)
        assertTrue(File(root, "workspace.json").isFile)
        assertTrue(root.walkTopDown().none { it.name.endsWith(".penultimate-dl") })
    }

    @Test
    fun `the state reads back in the desktop's shape`() {
        notebook()
        state.config = mapOf("provider" to "kdrive", "folder_id" to "442")
        Mirror.pull(root, folder, state)
        val back = SyncState.load(state.file)
        assertEquals("442", back.config["folder_id"])
        assertEquals(state.files, back.files)
        val raw = Json.parseToJsonElement(state.file.readText()).toString()
        assertTrue(raw.contains("\"version\":1") && raw.contains("\"r\":\"v1\""))
        assertNotNull(back.files["Chemie/a.page"]?.d?.takeIf { it.length == 64 })
    }

    @Test
    fun `a kDrive address gives its drive number`() {
        assertEquals(1234567L, KDrive.parseDriveId("https://ksuite.infomaniak.com/kdrive/app/drive/1234567/files"))
        assertEquals(42L, KDrive.parseDriveId(" 42 "))
        assertEquals(null, KDrive.parseDriveId("drive"))
    }

    @Test
    fun `the drives a token reaches, or none when kDrive won't say`() {
        val init = """{"result":"success","data":{"drives":[{"id":123,"name":"Mine"},{"id":7,"name":"Team"}]}}"""
        assertEquals(listOf(123L to "Mine", 7L to "Team"), KDrive.drives("t", Http { _, read -> read(Reply(init.byteInputStream())) }))
        assertEquals(emptyList<Pair<Long, String>>(), KDrive.drives("t", Http { _, _ -> throw DriveError("no") }))
    }

    @Test
    fun `a kDrive listing page reads as items`() {
        val page = """{"result":"success","data":[
            {"id":5,"name":"Q13","parent_id":442,"type":"dir","size":null},
            {"id":6,"name":"a.page","parent_id":5,"type":"file","size":12,"hash":"xxh3:ab"},
            {"id":7,"name":"b.page","parent_id":5,"type":"file","size":3,"revised_at":99}],"has_more":false}"""
        val kd = KDrive("t", 1, Http { _, read -> read(Reply(page.byteInputStream())) })
        val items = kd.tree("442")
        assertEquals(listOf(true, false, false), items.map { it.dir })
        assertEquals("xxh3:ab", items[1].rev)
        assertEquals("3:99", items[2].rev)
    }
}
