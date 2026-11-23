package com.quantumflex.sentinel

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.nio.charset.StandardCharsets

private const val SETTLEMENT_ACTION = "com.quantumflex.sentinel.SETTLEMENT_REQUEST"
private const val SETTLEMENT_LOG_TAG = "QFSettlement"

class MainActivity : Activity() {

    private lateinit var cockpitWebView: WebView
    private lateinit var sentinelPanel: ScrollView
    private lateinit var statusTextView: TextView
    private lateinit var tabCockpitBtn: Button
    private lateinit var tabSentinelBtn: Button
    private lateinit var enrollBannerView: TextView

    private var pendingAudioPermissionRequest: PermissionRequest? = null

    /** StrongBox signing is slow; never on the UI thread. One at a time, in order. */
    private val signingExecutor = java.util.concurrent.Executors.newSingleThreadExecutor()

    companion object {
        private const val REQ_POST_NOTIFICATIONS = 1001
        private const val REQ_RECORD_AUDIO = 1002
        private const val LOCAL_COCKPIT_ORIGIN = "https://localhost/index.html"
        /** Legacy enrollment trigger: now refused and recorded, never honoured. */
        private const val ENROLL_EXTRA = "qf_enroll_challenge"
        /** One-shot challenge file in filesDir, written over USB via `run-as`. */
        private const val ENROLL_REQUEST_FILE = "qf_enroll_request"
        private val ENROLL_CHALLENGE_RE = Regex("^[0-9a-f]{64}$")
        private const val ENROLL_REQUEST_MAX_AGE_MS = 120_000L
        private val ALLOWED_HOSTS = setOf(
            "localhost",
            "127.0.0.1",
            "100.72.3.123",
            "quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net"
        )
    }

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        @Suppress("DEPRECATION")
        window.statusBarColor = Color.parseColor("#060911")
        @Suppress("DEPRECATION")
        window.navigationBarColor = Color.parseColor("#060911")

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#060911"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            fitsSystemWindows = true
        }

        // Top mode switcher bar with >= 48dp accessible touch targets
        val topTabs = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#090E19"))
            setPadding(dp(8), dp(4), dp(8), dp(4))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }

        tabCockpitBtn = Button(this).apply {
            text = "COMMAND COCKPIT"
            textSize = 12f
            isAllCaps = true
            minHeight = dp(48)
            minimumHeight = dp(48)
            setBackgroundColor(Color.parseColor("#00F5D4"))
            setTextColor(Color.parseColor("#060911"))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(4)
            }
            setOnClickListener { showCockpitTab() }
        }

        tabSentinelBtn = Button(this).apply {
            text = "SENTINEL CORE"
            textSize = 12f
            isAllCaps = true
            minHeight = dp(48)
            minimumHeight = dp(48)
            setBackgroundColor(Color.parseColor("#0D1422"))
            setTextColor(Color.parseColor("#94A3B8"))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(4)
            }
            setOnClickListener {
                showSentinelTab()
                Thread { displayLedgerStatus() }.start()
            }
        }

        topTabs.addView(tabCockpitBtn)
        topTabs.addView(tabSentinelBtn)
        root.addView(topTabs)

        enrollBannerView = TextView(this).apply {
            visibility = View.GONE
            setBackgroundColor(Color.parseColor("#112633"))
            setTextColor(Color.parseColor("#00F5D4"))
            textSize = 12f
            setPadding(dp(12), dp(8), dp(12), dp(8))
        }
        root.addView(enrollBannerView)

        val contentFrame = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        }

        cockpitWebView = WebView(this).apply {
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor("#060911"))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = false
                allowContentAccess = false
                mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            }
            // Must be registered before the first loadUrl so the channel is injected at
            // document start of https://localhost only.
            installSigningChannel(this)
            webViewClient = object : WebViewClient() {
                override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                    super.onPageStarted(view, url, favicon)
                }

                override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                    val url = request?.url?.toString()
                    val blocked = !isTrustedUrl(url)
                    if (blocked) {
                        SecurityEventRecorder.recordUntrusted(this@MainActivity,
                            SecurityEventRecorder.WEBVIEW_NAVIGATION_BLOCKED, InvariantDecision.DENY,
                            "host" to (request?.url?.host ?: "none"))
                    }
                    return blocked
                }

                override fun shouldInterceptRequest(
                    view: WebView?,
                    request: WebResourceRequest?
                ): WebResourceResponse? {
                    val uri = request?.url ?: return super.shouldInterceptRequest(view, request)
                    if (uri.scheme == "https" && uri.host == "localhost") {
                        return serveLocalCockpitAsset(uri)
                    }
                    return super.shouldInterceptRequest(view, request)
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest?) {
                    if (request == null) return
                    val wantsAudio = request.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                    if (!wantsAudio) {
                        SecurityEventRecorder.recordUntrusted(this@MainActivity,
                            SecurityEventRecorder.WEBVIEW_PERMISSION_DENIED, InvariantDecision.DENY,
                            "resource" to (request.resources.firstOrNull()?.substringAfterLast('.') ?: "none"))
                        request.deny()
                        return
                    }
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        SecurityEventRecorder.recordUntrusted(this@MainActivity,
                            SecurityEventRecorder.WEBVIEW_MIC_GRANTED, InvariantDecision.ALLOW,
                            "origin" to (request.origin?.host ?: "none"))
                        request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                    } else {
                        pendingAudioPermissionRequest?.deny()
                        pendingAudioPermissionRequest = request
                        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD_AUDIO)
                    }
                }
            }
        }

        sentinelPanel = ScrollView(this).apply {
            visibility = View.GONE
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        val sentinelLayout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(16), dp(16), dp(24))
        }

        val actionRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 0, 0, dp(12))
        }

        val refreshBtn = Button(this).apply {
            text = "Refresh Telemetry"
            minHeight = dp(48)
            minimumHeight = dp(48)
            setBackgroundColor(Color.parseColor("#0D2430"))
            setTextColor(Color.parseColor("#00F5D4"))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(6)
            }
            setOnClickListener { Thread { displayLedgerStatus() }.start() }
        }

        val restartServiceBtn = Button(this).apply {
            text = "Re-Run Sentinel Gate"
            minHeight = dp(48)
            minimumHeight = dp(48)
            setBackgroundColor(Color.parseColor("#11261E"))
            setTextColor(Color.parseColor("#00FF88"))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(6)
            }
            setOnClickListener {
                startForegroundService(Intent(this@MainActivity, SentinelService::class.java))
                Thread {
                    Thread.sleep(1600)
                    displayLedgerStatus()
                }.start()
            }
        }

        actionRow.addView(refreshBtn)
        actionRow.addView(restartServiceBtn)
        sentinelLayout.addView(actionRow)

        val title = TextView(this).apply {
            text = "QuantumFlex Mobile Sentinel v0.4.0"
            textSize = 18f
            setTextColor(Color.parseColor("#00F5D4"))
            setPadding(0, 0, 0, dp(10))
        }
        sentinelLayout.addView(title)

        statusTextView = TextView(this).apply {
            text = "Initializing Durable SQLite WAL Audit & StrongBox Core..."
            textSize = 13.5f
            setTextColor(Color.parseColor("#E2E8F0"))
            setLineSpacing(dp(4).toFloat(), 1f)
            gravity = Gravity.START
        }
        sentinelLayout.addView(statusTextView)
        sentinelPanel.addView(sentinelLayout)

        contentFrame.addView(cockpitWebView)
        contentFrame.addView(sentinelPanel)
        root.addView(contentFrame)
        setContentView(root)

        showCockpitTab()
        requestNotificationPermissionIfNeeded()

        rejectEnrollExtra(intent)
        val enrollChallenge = takeEnrollRequest()
        if (enrollChallenge != null) {
            handleEnrollAndBoot(enrollChallenge)
        } else {
            startForegroundService(Intent(this, SentinelService::class.java))
            cockpitWebView.loadUrl(LOCAL_COCKPIT_ORIGIN)
            Thread {
                Thread.sleep(1500)
                displayLedgerStatus()
            }.start()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        rejectEnrollExtra(intent)
        takeEnrollRequest()?.let { handleEnrollAndBoot(it) }
    }

    /**
     * Enrollment used to trigger on an intent extra. This activity is exported, so any
     * app on the device could delete and replace the operator key with one intent.
     * The extra is now refused outright and the attempt is recorded.
     */
    private fun rejectEnrollExtra(intent: Intent?) {
        if (intent?.hasExtra(ENROLL_EXTRA) != true) return
        intent.removeExtra(ENROLL_EXTRA)
        SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.STRONGBOX_ENROLL_INTENT_REJECTED,
            InvariantDecision.DENY, "referrer" to (referrer?.host ?: "unknown"))
    }

    /**
     * Returns a one-shot enrollment challenge written into this app's private storage,
     * or null. Only this app's uid can write there; from outside, that takes
     * `adb shell run-as` (debuggable build, authorised USB debugging), which is what
     * scripts/enroll_pixel_key.py does. The file is deleted before it is validated so
     * a challenge can never be replayed.
     */
    private fun takeEnrollRequest(): String? {
        val f = java.io.File(filesDir, ENROLL_REQUEST_FILE)
        if (!f.exists()) return null
        val ageMs = System.currentTimeMillis() - f.lastModified()
        val raw = try { f.readText().trim() } catch (e: Exception) { "" }
        if (!f.delete()) {
            SecurityEventRecorder.record(this, SecurityEventRecorder.STRONGBOX_ENROLL_REQUEST_REJECTED,
                InvariantDecision.DENY, "reason" to "undeletable")
            return null
        }
        // A request left behind by an interrupted run must not enroll later with a
        // challenge the host no longer expects: the new key would never be pinned.
        if (ageMs !in 0..ENROLL_REQUEST_MAX_AGE_MS) {
            SecurityEventRecorder.record(this, SecurityEventRecorder.STRONGBOX_ENROLL_REQUEST_REJECTED,
                InvariantDecision.DENY, "reason" to "expired", "age_s" to (ageMs / 1000).toString())
            return null
        }
        if (!ENROLL_CHALLENGE_RE.matches(raw)) {
            SecurityEventRecorder.record(this, SecurityEventRecorder.STRONGBOX_ENROLL_REQUEST_REJECTED,
                InvariantDecision.DENY, "reason" to "malformed")
            return null
        }
        return raw
    }

    /**
     * Enrollment deletes the existing operator key. If one exists, an on-screen
     * confirmation is required first: USB authorisation alone must not let a
     * compromised host rotate the out-of-band signer's identity.
     */
    private fun handleEnrollAndBoot(challengeHex: String) {
        if (!HardwareAdapter.isKeyEnrolled()) {
            performEnrollment(challengeHex)
            return
        }
        val fp = HardwareAdapter.getPublicKeyFingerprintSha256().take(16)
        AlertDialog.Builder(this)
            .setTitle("Replace operator key?")
            .setMessage(
                "An enrollment request arrived over USB.\n\n" +
                "Continuing permanently destroys the current StrongBox operator key " +
                "(SPKI $fp…) and creates a new one. Checkpoints signed by the old key " +
                "will no longer verify against the new pin.\n\n" +
                "Only continue if you started this enrollment yourself."
            )
            .setCancelable(false)
            .setNegativeButton("Keep current key") { _, _ ->
                Thread {
                    SecurityEventRecorder.record(this, SecurityEventRecorder.STRONGBOX_KEY_ROTATION_DECLINED,
                        InvariantDecision.DENY, "spki" to fp)
                }.start()
                startForegroundService(Intent(this, SentinelService::class.java))
                cockpitWebView.loadUrl(LOCAL_COCKPIT_ORIGIN)
            }
            .setPositiveButton("Replace key") { _, _ -> performEnrollment(challengeHex) }
            .show()
    }

    private fun performEnrollment(challengeHex: String) {
        enrollBannerView.visibility = View.VISIBLE
        enrollBannerView.text = "Attesting Titan M3 StrongBox key (qflex_edge_identity)..."

        Thread {
            val enrollJson = HardwareAdapter.enrollWithChallenge(this, challengeHex)
            val err = enrollJson.optString("error", "")
            // Enrollment deletes and regenerates the operator key: always on the record,
            // and before the service starts so its key check sees an updated baseline.
            SecurityEventRecorder.recordEnrollment(this, err)
            startForegroundService(Intent(this, SentinelService::class.java))
            runOnUiThread {
                if (err.isNotEmpty()) {
                    enrollBannerView.text = "Enrollment error: $err"
                } else {
                    enrollBannerView.text = "StrongBox attestation ready (files/qf_enroll.json). Loading Cockpit..."
                    cockpitWebView.loadUrl(LOCAL_COCKPIT_ORIGIN)
                }
            }
            Thread.sleep(1500)
            displayLedgerStatus()
        }.start()
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_POST_NOTIFICATIONS)
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_RECORD_AUDIO) {
            val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
            val req = pendingAudioPermissionRequest
            pendingAudioPermissionRequest = null
            if (req != null) {
                if (granted) {
                    SecurityEventRecorder.record(this, SecurityEventRecorder.WEBVIEW_MIC_GRANTED,
                        InvariantDecision.ALLOW, "origin" to (req.origin?.host ?: "none"), "via" to "user_prompt")
                    req.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                } else {
                    SecurityEventRecorder.record(this, SecurityEventRecorder.WEBVIEW_MIC_DENIED,
                        InvariantDecision.DENY, "origin" to (req.origin?.host ?: "none"), "via" to "user_prompt")
                    req.deny()
                }
            }
        }
    }

    private fun isTrustedUrl(url: String?): Boolean {
        if (url.isNullOrBlank()) return false
        val uri = Uri.parse(url)
        return (uri.scheme == "https" || uri.scheme == "http") && (uri.host in ALLOWED_HOSTS)
    }

    private fun serveLocalCockpitAsset(uri: Uri): WebResourceResponse {
        val rawPath = uri.path.orEmpty().trimStart('/').ifEmpty { "index.html" }
        val safePath = when {
            rawPath == "index.html" || rawPath.isEmpty() -> "cockpit/index.html"
            rawPath == "style.css" || rawPath == "cockpit/style.css" || rawPath == "ui/style.css" -> "cockpit/style.css"
            rawPath == "app.js" || rawPath == "cockpit/app.js" || rawPath == "ui/app.js" -> "cockpit/app.js"
            rawPath == "icon.svg" || rawPath == "cockpit/icon.svg" -> "cockpit/icon.svg"
            rawPath == "manifest_cockpit.json" || rawPath == "manifest.json" -> "cockpit/manifest_cockpit.json"
            rawPath == "sw_cockpit.js" || rawPath == "sw.js" || rawPath == "ui/sw.js" -> "cockpit/sw_cockpit.js"
            else -> {
                val candidate = if (rawPath.startsWith("cockpit/")) rawPath else "cockpit/$rawPath"
                try {
                    assets.open(candidate).close()
                    candidate
                } catch (_: Exception) {
                    return WebResourceResponse(
                        "text/plain",
                        "utf-8",
                        404,
                        "Not Found",
                        emptyMap(),
                        ByteArrayInputStream("Not Found: $rawPath".toByteArray(StandardCharsets.UTF_8))
                    )
                }
            }
        }
        val mime = when {
            safePath.endsWith(".html") -> "text/html"
            safePath.endsWith(".css") -> "text/css"
            safePath.endsWith(".js") -> "application/javascript"
            safePath.endsWith(".json") -> "application/manifest+json"
            safePath.endsWith(".svg") -> "image/svg+xml"
            else -> "application/octet-stream"
        }
        return try {
            val stream = assets.open(safePath)
            WebResourceResponse(mime, "utf-8", stream)
        } catch (e: Exception) {
            WebResourceResponse(
                "text/plain",
                "utf-8",
                404,
                "Asset Missing",
                emptyMap(),
                ByteArrayInputStream((e.message ?: "Missing asset").toByteArray(StandardCharsets.UTF_8))
            )
        }
    }

    private fun showCockpitTab() {
        cockpitWebView.visibility = View.VISIBLE
        sentinelPanel.visibility = View.GONE
        tabCockpitBtn.setBackgroundColor(Color.parseColor("#00F5D4"))
        tabCockpitBtn.setTextColor(Color.parseColor("#060911"))
        tabSentinelBtn.setBackgroundColor(Color.parseColor("#0D1422"))
        tabSentinelBtn.setTextColor(Color.parseColor("#94A3B8"))
    }

    private fun showSentinelTab() {
        cockpitWebView.visibility = View.GONE
        sentinelPanel.visibility = View.VISIBLE
        tabSentinelBtn.setBackgroundColor(Color.parseColor("#00F5D4"))
        tabSentinelBtn.setTextColor(Color.parseColor("#060911"))
        tabCockpitBtn.setBackgroundColor(Color.parseColor("#0D1422"))
        tabCockpitBtn.setTextColor(Color.parseColor("#94A3B8"))
    }

    @Suppress("OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        if (cockpitWebView.visibility == View.VISIBLE && cockpitWebView.canGoBack()) {
            cockpitWebView.goBack()
        } else {
            @Suppress("DEPRECATION")
            super.onBackPressed()
        }
    }

    /**
     * Operator-key channel. Replaces addJavascriptInterface("QFSentinelKey"), which was
     * callable from every frame and gated on a cross-thread flag set in onPageStarted:
     * sign() runs on the JavaBridge thread 30-300 ms after page start with nothing
     * ordering the two, so a trusted page could be refused (or, in principle, the flag
     * could lag a navigation). addWebMessageListener injects the channel only into
     * documents whose origin matches the rule, and the engine reports each message's real
     * source origin and frame. No WEB_MESSAGE_LISTENER support => no key bridge at all.
     */
    private fun installSigningChannel(view: WebView) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            android.util.Log.e("QFKeyChannel", "WEB_MESSAGE_LISTENER unsupported: operator-key channel disabled (fail closed)")
            return
        }
        WebViewCompat.addWebMessageListener(
            view, SigningChannelPolicy.CHANNEL_NAME, setOf(SigningChannelPolicy.TRUSTED_ORIGIN)
        ) { _, message, sourceOrigin, isMainFrame, replyProxy ->
            handleKeyRequest(message.data, sourceOrigin.toString(), isMainFrame, replyProxy)
        }
    }

    private fun handleKeyRequest(raw: String?, origin: String, isMainFrame: Boolean, reply: JavaScriptReplyProxy) {
        when (val d = SigningChannelPolicy.evaluate(raw, origin, isMainFrame)) {
            is SigningChannelPolicy.Decision.Reject -> {
                SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.OPERATOR_KEY_REQUEST_REJECTED,
                    InvariantDecision.DENY, "reason" to d.reason, "origin" to origin, "main" to isMainFrame.toString())
                d.id?.let { replyTo(reply, JSONObject().put("id", it).put("error", "rejected: ${d.reason}")) }
            }
            is SigningChannelPolicy.Decision.Accept -> when (val r = d.request) {
                is SigningChannelPolicy.Request.Status -> replyTo(reply, keyStatusJson().put("id", r.id))
                is SigningChannelPolicy.Request.Sign -> signingExecutor.execute {
                    val out = signOperatorMessage(r.message).put("id", r.id)
                    runOnUiThread { replyTo(reply, out) }
                }
                is SigningChannelPolicy.Request.Settle ->
                    confirmSettlement(r.id, r.settlement, "channel") { replyTo(reply, it) }
            }
        }
    }

    private fun replyTo(reply: JavaScriptReplyProxy, obj: JSONObject) {
        try { reply.postMessage(obj.toString()) } catch (e: Exception) {
            android.util.Log.w("QFKeyChannel", "reply failed: ${e.message}")
        }
    }

    private fun keyStatusJson(): JSONObject = JSONObject()
        .put("deviceId", "pixel-11-pro")
        .put("keyAlias", HardwareAdapter.KEY_ALIAS)
        .put("enrolled", HardwareAdapter.isKeyEnrolled())
        .put("strongBox", HardwareAdapter.hasStrongBox(this))
        .put("fingerprint", HardwareAdapter.getPublicKeyFingerprintSha256())

    /** Signs an already policy-checked QF1 message. Runs on [signingExecutor]. */
    private fun signOperatorMessage(message: String): JSONObject {
        val obj = JSONObject()
        val msgDigest = SecurityEventRecorder.digest16(message)
        if (!HardwareAdapter.isKeyEnrolled()) {
            SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.OPERATOR_KEY_SIGN_NOT_ENROLLED,
                InvariantDecision.DENY, "msg" to msgDigest)
            return obj.put("error", "operator key not enrolled")
        }
        return try {
            val sig = HardwareAdapter.signMessageBase64(message)
            // Fail closed: an operator-key signature leaves the device only once its use
            // is on the production ledger.
            if (!SecurityEventRecorder.record(this, SecurityEventRecorder.OPERATOR_KEY_SIGN,
                    InvariantDecision.ALLOW, "msg" to msgDigest)) {
                return obj.put("error", "audit ledger unavailable; signature withheld")
            }
            obj.put("deviceId", "pixel-11-pro").put("keyAlias", HardwareAdapter.KEY_ALIAS).put("signature", sig)
        } catch (e: Exception) {
            SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.OPERATOR_KEY_SIGN_FAILED,
                InvariantDecision.DENY, "msg" to msgDigest)
            obj.put("error", "signing failed: ${e.message}")
        }
    }

    @Volatile private var settlementDialogOpen = false

    /**
     * Settlement proposals from the Yoga over adb (scripts/pixel_settlement_approve.py).
     * Registered only while this activity is in the foreground, and guarded by
     * android.permission.DUMP, which the adb shell holds and ordinary apps cannot.
     * The proposal goes through the same parser and the same Approve dialog as the
     * cockpit channel; the result is written to logcat (tag QFSettlement) for adb to read.
     */
    private val settlementReceiver = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: android.content.Context, intent: Intent) {
            val id = intent.getStringExtra("id")?.takeIf { Regex("^[A-Za-z0-9_-]{1,64}$").matches(it) } ?: return
            val fields = try {
                String(android.util.Base64.decode(intent.getStringExtra("fields_b64") ?: "", android.util.Base64.DEFAULT))
            } catch (e: IllegalArgumentException) { "" }
            val emit: (JSONObject) -> Unit = { o -> android.util.Log.i(SETTLEMENT_LOG_TAG, o.toString()) }
            val settlement = SigningChannelPolicy.parseSettlement(fields)
            if (settlement == null) {
                SecurityEventRecorder.recordUntrusted(this@MainActivity, SecurityEventRecorder.OPERATOR_KEY_REQUEST_REJECTED,
                    InvariantDecision.DENY, "reason" to "not_settlement", "source" to "adb")
                emit(JSONObject().put("id", id).put("error", "rejected: not_settlement"))
                return
            }
            confirmSettlement(id, settlement, "adb", emit)
        }
    }

    override fun onResume() {
        super.onResume()
        val filter = android.content.IntentFilter(SETTLEMENT_ACTION)
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(settlementReceiver, filter, Manifest.permission.DUMP, null, RECEIVER_EXPORTED)
        } else {
            registerReceiver(settlementReceiver, filter, Manifest.permission.DUMP, null)
        }
    }

    override fun onPause() {
        try { unregisterReceiver(settlementReceiver) } catch (e: IllegalArgumentException) { }
        super.onPause()
    }

    /**
     * Settlement approval. The page only proposes fields; the app checks them, computes the
     * EIP-712 digest itself, shows what will be signed in a native dialog (which page script
     * cannot draw over or click), and signs only on an explicit Approve. One at a time.
     */
    private fun confirmSettlement(
        id: String, s: SettlementDigest.Settlement, source: String, respond: (JSONObject) -> Unit,
    ) {
        val now = System.currentTimeMillis() / 1000
        val problems = SettlementDigest.problems(s, now)
        val digest = SettlementDigest.digest(s)
        val digestHex = SettlementDigest.hex(digest)
        val tag = SecurityEventRecorder.digest16(digestHex)
        if (problems.isNotEmpty() || settlementDialogOpen || !HardwareAdapter.isKeyEnrolled()) {
            val why = when {
                problems.isNotEmpty() -> problems.joinToString("; ")
                settlementDialogOpen -> "another settlement is awaiting approval"
                else -> "operator key not enrolled"
            }
            SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.OPERATOR_KEY_SETTLEMENT_REFUSED,
                InvariantDecision.DENY, "digest" to tag, "reason" to why, "source" to source)
            respond(JSONObject().put("id", id).put("error", "refused: $why"))
            return
        }
        settlementDialogOpen = true
        val deadline = java.text.SimpleDateFormat("yyyy-MM-dd HH:mm", java.util.Locale.US)
            .format(java.util.Date(s.deadline * 1000))
        val text = """
            Pay ${s.amountDisplay()} USDC
            to ${s.recipient}

            Network: ${SettlementDigest.ALLOWED_CHAINS[s.chainId]} (${s.chainId})
            Settler: ${s.settler}
            Job: ${s.jobId}
            Valid until: $deadline

            Digest: ${digestHex.take(18)}…
        """.trimIndent()
        android.app.AlertDialog.Builder(this)
            .setTitle("Approve settlement?")
            .setMessage(text)
            .setCancelable(false)
            .setNegativeButton("Decline") { _, _ ->
                settlementDialogOpen = false
                SecurityEventRecorder.record(this, SecurityEventRecorder.OPERATOR_KEY_SETTLEMENT_DECLINED,
                    InvariantDecision.DENY, "digest" to tag, "source" to source)
                respond(JSONObject().put("id", id).put("error", "declined by operator"))
            }
            .setPositiveButton("Approve") { _, _ ->
                settlementDialogOpen = false
                signingExecutor.execute {
                    val out = signSettlement(digest, tag, source).put("id", id).put("digest", digestHex)
                    runOnUiThread { respond(out) }
                }
            }
            .show()
    }

    /** Signs an operator-approved settlement digest. Runs on [signingExecutor]. */
    private fun signSettlement(digest: ByteArray, tag: String, source: String): JSONObject {
        val obj = JSONObject()
        return try {
            val xy = HardwareAdapter.getPublicKeyXY() ?: return obj.put("error", "operator key unreadable")
            val raw = SettlementDigest.toLowSRaw(HardwareAdapter.signChallenge(digest))
            // Fail closed, as for QF1: the signature leaves only once its use is on the ledger.
            if (!SecurityEventRecorder.record(this, SecurityEventRecorder.OPERATOR_KEY_SETTLEMENT_SIGN,
                    InvariantDecision.ALLOW, "digest" to tag, "source" to source)) {
                return obj.put("error", "audit ledger unavailable; signature withheld")
            }
            obj.put("r", SettlementDigest.hex(raw.copyOfRange(0, 32)))
                .put("s", SettlementDigest.hex(raw.copyOfRange(32, 64)))
                .put("qx", xy.first).put("qy", xy.second)
        } catch (e: Exception) {
            SecurityEventRecorder.recordUntrusted(this, SecurityEventRecorder.OPERATOR_KEY_SIGN_FAILED,
                InvariantDecision.DENY, "digest" to tag)
            obj.put("error", "signing failed: ${e.message}")
        }
    }

    private fun displayLedgerStatus() {
        NativeBridge.initialize()
        val version = NativeBridge.getVersion()
        val ledger = DurableAuditLedger.getInstance(this)
        val report = ledger.verifyIntegrity()
        val diagReport = DurableAuditLedger.getDiagnosticInstance(this).verifyIntegrity()
        val aiReport = QuantumFlexIntelligenceAssurance.getHardwareCapabilities(this)
        val keyEnrolled = HardwareAdapter.isKeyEnrolled()
        val keyFp = HardwareAdapter.getPublicKeyFingerprintSha256().ifEmpty { "NONE (Run enroll_pixel_key.py over USB)" }

        val textReport = """
            • Core Version: $version
            • Unified Shell: Command Cockpit + Native Sentinel Core
            
            [HARDWARE ROOT OF TRUST]
            • Hardware Signer: ${HardwareAdapter.getStrongBoxModel()} StrongBox (ECDSA P-256)
            • KeyStore Alias: ${HardwareAdapter.KEY_ALIAS} (${if (keyEnrolled) "PRESENT" else "MISSING"})
            • Key SPKI SHA-256: $keyFp

            [PHASE 6.1: DURABLE AUDIT & SECURITY HARDENING]
            • Production Ledger: ${DurableAuditLedger.DB_NAME} (real events; checkpointed to witness)
            • Cryptographic SHA-256 Hash Chain: ${if (report.valid) "VERIFIED" else "CORRUPT"}
            • Total Hash-Chained Events: ${report.count}
            • Hash Chain Genesis: ${DurableAuditLedger.GENESIS_HASH.take(16)}...
            • Hash Chain Head: ${report.headHash.take(16)}...
            • Diagnostic Ledger: ${DurableAuditLedger.DIAGNOSTIC_DB_NAME} (self-tests; never checkpointed)
            • Diagnostic Chain: ${if (diagReport.valid) "VERIFIED" else "CORRUPT"}, ${diagReport.count} events
            • Monotonic / Op-Binding / Node-ID Gates: ACTIVE

            [PHASE 6.2: INTELLIGENCE ASSURANCE LAYER (QIAL)]
            • Active Accelerator: ${aiReport.activeBackend}
            • CPU Baseline (ARMv9 NEON): ${if (aiReport.cpuSupported) "READY" else "UNAVAILABLE"}
            • GPU Compute (Vulkan): ${if (aiReport.gpuSupported) "SUPPORTED" else "UNSUPPORTED"}
            • Tachyon NPU (Edge TPU): ${if (aiReport.npuSupported) "ONLINE (Tachyon AiCore Ready)" else "OFFLINE"}
            • Free RAM / Thermal: ${aiReport.freeRamMb} MB / ${aiReport.thermalStatus}

            [STAGE 6.4: EXTERNAL TRUST ANCHORING (QETA)]
            • Witness Anchor: Yoga 7 (Tailscale Mesh 100.72.3.123:8080)
            • Cockpit Command HUD: https://quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net
            • Persistence Guarantee: Survives am force-stop & Reboot
        """.trimIndent()

        runOnUiThread {
            statusTextView.text = textReport
        }
    }
}
