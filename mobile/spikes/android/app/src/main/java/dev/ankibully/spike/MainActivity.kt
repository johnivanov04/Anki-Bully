// Phase 6B spike: the (deliberately plain) screen that explains, pairs and arms monitoring.
//
// Intent extras let the host scripts drive it through adb (development only):
//   interop=<uri>             run the interop script
//   pair=<uri>                pair and store the device credential
//   select=<pkg,pkg>          set the selected (distracting) apps
//   grace=<seconds>           set the grace period (1-30 s)
//   arm=true                  start monitoring (the foreground service)
package dev.ankibully.spike

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File

class SpikeLog(context: Context, name: String) {
    private val file = File(context.filesDir, name)

    @Synchronized
    fun line(text: String) {
        val stamped = "${System.currentTimeMillis()} ${android.os.SystemClock.elapsedRealtime()} $text"
        Log.i("ANKIBULLY", stamped)
        file.appendText(stamped + "\n")
    }

    fun reset() = file.delete().let { }
}

/** Spike storage. Production: the device key wrapped by an Android Keystore key. */
class Prefs(context: Context) {
    data class Credential(val deviceId: String, val key: ByteArray, val host: String, val port: Int)

    private val p = context.getSharedPreferences("spike", Context.MODE_PRIVATE)

    var credential: Credential?
        get() {
            val id = p.getString("device", null) ?: return null
            return Credential(id, unb64url(p.getString("key", "")!!), p.getString("host", "")!!,
                p.getInt("port", 0))
        }
        set(value) {
            p.edit().apply {
                if (value == null) clear() else {
                    putString("device", value.deviceId)
                    putString("key", b64url(value.key))
                    putString("host", value.host)
                    putInt("port", value.port)
                }
            }.commit()
        }

    var selected: Set<String>
        get() = p.getStringSet("selected", emptySet())!!.toSet()
        set(value) = p.edit().putStringSet("selected", value).apply()

    var graceSeconds: Int
        get() = p.getInt("grace", 10)
        set(value) = p.edit().putInt("grace", value.coerceIn(1, 30)).apply()
}

class MainActivity : Activity() {
    private lateinit var out: TextView
    private lateinit var log: SpikeLog
    private lateinit var prefs: Prefs

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        log = SpikeLog(this, "activity.log")
        prefs = Prefs(this)
        out = TextView(this)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 48, 32, 32)
        }
        column.addView(TextView(this).apply {
            text = "Anki Bully phone companion (development spike)\n\n" +
                "While your computer says you're studying, this app checks which app is in " +
                "front, using Android's usage access. If one of the apps you choose below " +
                "stays in front for the grace period, your computer is told \"phone in use\". " +
                "App names never leave this phone, and nothing is recorded. Monitoring stops " +
                "when the study session ends."
        })
        column.addView(Button(this).apply {
            text = "Grant usage access"
            setOnClickListener { startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)) }
        })
        column.addView(TextView(this).apply { text = "\nDistracting apps:" })
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        packageManager.queryIntentActivities(launcher, 0)
            .map { it.activityInfo.packageName to it.loadLabel(packageManager).toString() }
            .filter { it.first != packageName }
            .distinctBy { it.first }
            .sortedBy { it.second.lowercase() }
            .forEach { (pkg, label) ->
                column.addView(CheckBox(this).apply {
                    text = label
                    isChecked = pkg in prefs.selected
                    setOnCheckedChangeListener { _, on ->
                        prefs.selected = if (on) prefs.selected + pkg else prefs.selected - pkg
                    }
                })
            }
        val grace = EditText(this).apply { setText(prefs.graceSeconds.toString()) }
        column.addView(TextView(this).apply { text = "Grace period (seconds, 1-30):" })
        column.addView(grace)
        val pairing = EditText(this).apply { hint = "Pairing code (ankibully://pair?...)" }
        column.addView(pairing)
        column.addView(Button(this).apply {
            text = "Pair"
            setOnClickListener { pair(pairing.text.toString().trim()) }
        })
        column.addView(Button(this).apply {
            text = "Start monitoring for this session"
            setOnClickListener {
                prefs.graceSeconds = grace.text.toString().toIntOrNull() ?: 10
                arm()
            }
        })
        column.addView(Button(this).apply {
            text = "Stop"
            setOnClickListener {
                startService(Intent(this@MainActivity, MonitorService::class.java)
                    .setAction(MonitorService.ACTION_STOP))
            }
        })
        column.addView(out)
        setContentView(ScrollView(this).apply { addView(column) })
        handle(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun show(text: String) {
        log.line(text)
        runOnUiThread { out.append(text + "\n") }
    }

    private fun handle(intent: Intent) {
        intent.getStringExtra("select")?.let { prefs.selected = it.split(",").toSet() }
        intent.getStringExtra("grace")?.toIntOrNull()?.let { prefs.graceSeconds = it }
        intent.getStringExtra("interop")?.let { uri ->
            val file = SpikeLog(this, "interop.log").apply { reset() }
            Thread {
                val ok = InteropScript(uri) { file.line(it); runOnUiThread { out.append(it + "\n") } }.run()
                file.line(if (ok) "DONE all checks passed" else "DONE with failures")
            }.start()
        }
        intent.getStringExtra("pair")?.let { pair(it) }
        if (intent.getBooleanExtra("arm", false)) arm()
    }

    private fun pair(uri: String) {
        Thread {
            try {
                val ticket = Ticket.parse(uri)
                val link = Link(ticket.host, ticket.port, ticket.offer, tlsPsk(ticket.secret))
                val nonce = randomHex16()
                link.send(message("pair", "v" to 1, "nonce" to nonce))
                show("Check that your computer shows " + confirmationCode(ticket.secret, ticket.offer, nonce))
                val paired = link.expect("paired", 70_000)
                link.close()
                prefs.credential = Prefs.Credential(paired.getString("device"),
                    unb64url(paired.getString("key")), ticket.host, ticket.port)
                show("PAIRED")
            } catch (e: Exception) {
                show("pairing failed: ${e.javaClass.simpleName}")
            }
        }.start()
    }

    private fun arm() {
        // Allowed only from a visible activity: the desktop can't start this remotely.
        startForegroundService(Intent(this, MonitorService::class.java))
        show("ARMED")
    }
}
