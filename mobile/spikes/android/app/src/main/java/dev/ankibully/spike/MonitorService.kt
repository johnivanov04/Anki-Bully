// Phase 6B spike: foreground-app monitoring during a desktop study session.
//
// What it does, and only while the desktop's lease says "studying":
//   * polls UsageStatsManager events once a second (usage access, granted by the
//     user in Settings) and keeps one boolean: "a selected app is in front";
//   * a selected app in front for the grace period -> `distraction`; leaving it ->
//     `cleared`; screen off -> `dormant`; usage access withdrawn -> `unavailable`.
// No app names leave the phone or reach the logs, and no history is kept.
//
// Lifecycle: started by the user from the activity (Android 12+ forbids starting a
// foreground service from the background, so the desktop can never start it). It
// stays armed, reconnecting every few seconds, until the desktop says the session
// is over (`idle`), the phone is unpaired, or the user stops it.
package dev.ankibully.spike

import android.app.AppOpsManager
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.os.UserManager
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors

class MonitorService : Service() {
    private data class Pending(
        var seq: Int, val type: String, val detectedAt: Long,
        val session: String? = null, val extra: Map<String, String> = emptyMap(),
    )

    private lateinit var handler: Handler
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var log: SpikeLog
    private lateinit var prefs: Prefs
    private val epoch = randomHex16()

    // Everything below is touched only on the handler thread.
    private var link: Link? = null
    private var connecting = false
    private var seq = 0
    private val outbox = mutableListOf<Pending>()
    private var studyState = "idle"
    private var session: String? = null
    private var leaseUntil = 0L
    private var reported: String? = null
    private var selectedInFront = false
    private var selectedSince = 0L
    private var inEpisode = false
    private var lastQueryWall = 0L
    private var monitoring = false
    private var lastHeartbeat = 0L

    private val screenReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            handler.post {
                log.line("screen ${intent.action?.substringAfterLast('.')} ${lockState()}")
                tick()
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        log = SpikeLog(this, "monitor.log")
        prefs = Prefs(this)
        val thread = HandlerThread("monitor").apply { start() }
        handler = Handler(thread.looper)
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel("monitor", "Study monitoring", NotificationManager.IMPORTANCE_LOW)
        )
        val notification = Notification.Builder(this, "monitor")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle("Anki Bully spike")
            .setContentText("Watching for selected apps while your computer says you're studying")
            .setOngoing(true)
            .build()
        startForeground(1, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        registerReceiver(screenReceiver, IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_USER_PRESENT)
        })
        val unlocked = getSystemService(UserManager::class.java).isUserUnlocked
        log.line("service started: userUnlockedSinceBoot=$unlocked ${lockState()} " +
            "grace=${prefs.graceSeconds}s selected=${prefs.selected.size} apps")
        handler.post(::loop)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) handler.post { stop("stopped by the user") }
        return START_NOT_STICKY // never restarted behind the user's back
    }

    override fun onDestroy() {
        runCatching { unregisterReceiver(screenReceiver) }
        handler.post { link?.close() }
        handler.looper.quitSafely()
        io.shutdown()
        log.line("service destroyed")
        super.onDestroy()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        log.line("system foreground-service timeout for type $fgsType")
        stop("system timeout")
    }

    private fun lockState(): String {
        val power = getSystemService(PowerManager::class.java)
        val keyguard = getSystemService(KeyguardManager::class.java)
        return "interactive=${power.isInteractive} keyguardLocked=${keyguard.isKeyguardLocked} " +
            "deviceLocked=${keyguard.isDeviceLocked}"
    }

    // -- Main loop (1 s) ------------------------------------------------------------

    private fun loop() {
        val credential = prefs.credential
        if (credential == null) {
            stop("not paired")
            return
        }
        if (link == null && !connecting) connect(credential)
        val now = SystemClock.elapsedRealtime()
        if (link != null && now - lastHeartbeat >= 15_000) {
            lastHeartbeat = now
            send(message("hb"))
        }
        tick()
        handler.postDelayed(::loop, 1000)
    }

    private fun monitoringAllowed() =
        studyState == "studying" && session != null && SystemClock.elapsedRealtime() < leaseUntil

    private fun tick() {
        val allowed = monitoringAllowed()
        if (allowed != monitoring) {
            monitoring = allowed
            log.line(if (allowed) "monitoring on" else "monitoring off (state=$studyState, lease " +
                if (SystemClock.elapsedRealtime() < leaseUntil) "valid)" else "expired)")
            reported = null
            if (!allowed && (studyState != "studying" || session == null)) {
                inEpisode = false // the session really ended; the desktop closes its episode
            }
            if (allowed && !inEpisode) {
                selectedInFront = false
                lastQueryWall = System.currentTimeMillis() - 120_000 // establish what's in front
            }
            // A lease lapse inside a session keeps an open episode and the query position, so
            // when the lease comes back the first query catches up and, if the app has gone,
            // closes the episode with "cleared" (measured bug: it used to stay open forever).
        }
        if (!allowed) return // no usage queries outside a live session
        if (!hasUsageAccess()) {
            report("unavailable", "permission_revoked")
            inEpisode = false
            return
        }
        if (!getSystemService(PowerManager::class.java).isInteractive) {
            inEpisode = false // the desktop ends the episode itself on "dormant"
            selectedInFront = false
            report("dormant")
            return
        }
        report("active")
        readUsageEvents()
        val now = SystemClock.elapsedRealtime()
        val graceMillis = prefs.graceSeconds * 1000L
        if (selectedInFront && !inEpisode && now - selectedSince >= graceMillis) {
            inEpisode = true
            log.line("distraction: selected app in front for ${(now - selectedSince) / 1000.0} s")
            queue(Pending(0, "distraction", selectedSince, session))
        } else if (!selectedInFront && inEpisode) {
            inEpisode = false
            log.line("cleared")
            queue(Pending(0, "cleared", now, session))
        }
    }

    private fun readUsageEvents() {
        val usage = getSystemService(UsageStatsManager::class.java)
        val wallNow = System.currentTimeMillis()
        val events = usage.queryEvents(lastQueryWall, wallNow)
        lastQueryWall = wallNow
        val selected = prefs.selected
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            val isSelected = event.packageName in selected // compared, never stored
            when (event.eventType) {
                UsageEvents.Event.ACTIVITY_RESUMED -> {
                    if (isSelected && !selectedInFront) {
                        selectedInFront = true
                        selectedSince = SystemClock.elapsedRealtime() - (wallNow - event.timeStamp)
                    } else if (!isSelected) {
                        selectedInFront = false
                    }
                }
                UsageEvents.Event.ACTIVITY_PAUSED, UsageEvents.Event.ACTIVITY_STOPPED ->
                    if (isSelected) selectedInFront = false
            }
        }
    }

    private fun hasUsageAccess(): Boolean {
        val ops = getSystemService(AppOpsManager::class.java)
        return ops.unsafeCheckOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), packageName
        ) == AppOpsManager.MODE_ALLOWED
    }

    private fun report(state: String, reason: String? = null) {
        val key = if (reason == null) state else "$state:$reason"
        if (reported == key) return
        reported = key
        log.line("status $key")
        val extra = mutableMapOf("monitoring" to state)
        if (reason != null) extra["reason"] = reason
        queue(Pending(0, "status", SystemClock.elapsedRealtime(), extra = extra))
    }

    // -- Outbox: every event waits for its ack and is resent after a reconnect ----------

    private fun queue(pending: Pending) {
        seq++
        pending.seq = seq
        outbox.add(pending)
        link?.let { send(frame(pending)) }
    }

    private fun frame(p: Pending): JSONObject {
        val m = message(p.type, "seq" to p.seq)
        if (p.session != null) {
            m.put("session", p.session)
            m.put("age_ms", (SystemClock.elapsedRealtime() - p.detectedAt).coerceAtLeast(0))
        }
        for ((k, v) in p.extra) m.put(k, v)
        return m
    }

    private fun send(m: JSONObject) {
        val current = link ?: return
        io.execute {
            try {
                current.send(m)
            } catch (e: Exception) {
                handler.post { if (link === current) disconnected(current, e.javaClass.simpleName) }
            }
        }
    }

    // -- Connection ------------------------------------------------------------------------

    private fun connect(credential: Prefs.Credential) {
        connecting = true
        Thread {
            val result = try {
                Result.success(Link(credential.host, credential.port, credential.deviceId,
                    tlsPsk(credential.key)))
            } catch (e: Exception) {
                Result.failure(e)
            }
            handler.post {
                connecting = false
                result.onSuccess { connected(it) }.onFailure {
                    // Listener closed outside a session, Wi-Fi off, ...: retry on the next loop,
                    // at most every 5 s.
                    if (reportedConnectFailure != it.javaClass.simpleName) {
                        reportedConnectFailure = it.javaClass.simpleName
                        log.line("connect failed: ${it.javaClass.simpleName}")
                    }
                    connecting = true
                    handler.postDelayed({ connecting = false }, 5000)
                }
            }
        }.start()
    }

    private var reportedConnectFailure: String? = null

    private fun connected(newLink: Link) {
        reportedConnectFailure = null
        link = newLink
        log.line("connected ${newLink.version} ${newLink.cipher} in %.1f ms".format(newLink.handshakeMillis))
        send(message("hello", "v" to 1, "epoch" to epoch,
            "caps" to JSONArray(listOf("phone_use", "cleared"))))
        Thread {
            try {
                while (true) {
                    val m = newLink.receive(60_000)
                    handler.post { if (link === newLink) received(m) }
                }
            } catch (e: Exception) {
                handler.post { if (link === newLink) disconnected(newLink, e.javaClass.simpleName) }
            }
        }.start()
    }

    private fun disconnected(old: Link, why: String) {
        old.close()
        link = null
        log.line("disconnected ($why)")
    }

    private fun received(m: JSONObject) {
        when (m.getString("t")) {
            "welcome" -> {
                val acked = m.getInt("acked")
                outbox.removeAll { it.seq <= acked }
                outbox.forEach { send(frame(it)) }
            }
            "ack" -> outbox.removeAll { it.seq == m.getInt("seq") }
            "study" -> {
                studyState = m.getString("state")
                session = m.optString("session").ifEmpty { null }
                leaseUntil = SystemClock.elapsedRealtime() + m.getInt("lease") * 1000L
                if (studyState != "studying") outbox.removeAll { it.session != null }
                if (studyState == "idle") {
                    stop("study session ended")
                    return
                }
                tick()
            }
            "bye" -> {
                val reason = m.getString("reason")
                log.line("bye $reason")
                if (reason == "unpaired") {
                    prefs.credential = null
                    stop("unpaired by the desktop")
                }
            }
        }
    }

    private fun stop(why: String) {
        log.line("stopping: $why")
        monitoring = false
        link?.close()
        link = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    companion object {
        const val ACTION_STOP = "dev.ankibully.spike.STOP"
    }
}
