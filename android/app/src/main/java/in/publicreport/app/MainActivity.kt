package `in`.publicreport.app

import android.Manifest
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.location.Location
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.view.CameraController
import androidx.camera.view.LifecycleCameraController
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlin.coroutines.resume
import kotlin.math.roundToInt

class MainActivity : ComponentActivity() {
    private enum class Step { DESCRIPTION, CATEGORY, LANDMARK, ADDRESS_REVIEW, PHOTO, COMPLETE }

    private lateinit var languageTools: ReportLanguage
    private lateinit var recorder: ReportRecorder
    private lateinit var location: ReportLocation
    private lateinit var queue: ReportQueue
    private val service = ReportService()
    private var closeVoice: (() -> Unit)? = null
    private var replyVersion = 0
    private var step = Step.DESCRIPTION
    private var language: String? = null
    private var replyLanguage: String? = null
    private var preferredLanguage: String? = null
    private var category = ""
    private var description = ""
    private var landmark = ""
    private var gps: Location? = null
    private var gpsCapture: CompletableDeferred<Unit>? = null
    private var gpsAttempted = false
    private var receipt = ""
    private var pending = false
    private var busy = false
    private var instruction = ""
    private var camera: LifecycleCameraController? = null
    private var cameraUnavailable = false

    private lateinit var mic: ImageButton
    private lateinit var brand: TextView
    private lateinit var screenTitle: TextView
    private lateinit var history: Button
    private lateinit var settings: Button
    private lateinit var typeAnswer: Button
    private lateinit var fixDescription: Button
    private lateinit var fixLandmark: Button
    private lateinit var retryGps: Button
    private lateinit var approve: Button
    private lateinit var heading: TextView
    private lateinit var details: TextView
    private lateinit var preview: PreviewView
    private lateinit var shutter: Button
    private lateinit var pickPhoto: Button
    private lateinit var upload: Button
    private lateinit var repeat: Button
    private lateinit var again: Button

    private val micPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed) startRecording()
        else showInstruction(languageTools.deviceMessage(displayLanguage, "mic"))
    }
    private val cameraPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed && step == Step.PHOTO) openCamera()
        else if (step == Step.PHOTO) cameraFailed()
    }
    private val gallery = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null && step == Step.PHOTO) {
            busy = true
            render()
            lifecycleScope.launch {
                val file = withContext(Dispatchers.IO) {
                    runCatching {
                        val photo = File.createTempFile("public-gallery-", ".jpg", cacheDir)
                        try {
                            contentResolver.openInputStream(uri)?.use { input ->
                                photo.outputStream().use { output ->
                                    val buffer = ByteArray(8192)
                                    var total = 0
                                    while (true) {
                                        val size = input.read(buffer)
                                        if (size < 0) break
                                        total += size
                                        require(total <= 20 * 1024 * 1024)
                                        output.write(buffer, 0, size)
                                    }
                                }
                            } ?: error("Photo is unavailable")
                            photo
                        } catch (error: Exception) {
                            photo.delete()
                            throw error
                        }
                    }.getOrNull()
                }
                if (file == null) say(languageTools.deviceMessage(displayLanguage, "image"))
                else checkPhoto(file)
            }
        }
    }
    private val locationPermission = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (step == Step.PHOTO || step == Step.ADDRESS_REVIEW) {
            requestGps()
            if (step == Step.PHOTO && camera == null && !cameraUnavailable) requestCamera()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        volumeControlStream = AudioManager.STREAM_MUSIC
        languageTools = ReportLanguage(this)
        recorder = ReportRecorder(cacheDir)
        location = ReportLocation(this)
        queue = ReportQueue(this)
        restorePotholeDraft()
        service.address = BuildConfig.HOSTED_SERVER.ifBlank {
            getPreferences(MODE_PRIVATE).getString("server", BuildConfig.DEFAULT_SERVER).orEmpty()
        }
        setContentView(buildScreen())
        render()
        if (BuildConfig.HOSTED_SERVER.isNotBlank()) {
            lifecycleScope.launch(Dispatchers.IO) {
                // Start the hosted server while the user begins the report.
                runCatching { service.unavailableServices(readTimeoutMs = 75_000) }
            }
        }
    }

    override fun onStop() {
        if (recorder.isRecording) {
            recorder.cancel()
            instruction = ""
        }
        closeVoice?.invoke()
        replyVersion++
        super.onStop()
    }

    override fun onStart() {
        super.onStart()
        if (::heading.isInitialized) render()
    }

    override fun onDestroy() {
        location.close()
        closeCamera()
        super.onDestroy()
    }

    private val displayLanguage: String
        get() = language ?: replyLanguage ?: preferredLanguage ?: Locale.getDefault().language.takeIf(languageTools::supports) ?: "en"

    private fun buildScreen(): View {
        val scrolling = ScrollView(this).apply {
            setBackgroundColor(Color.rgb(247, 246, 241))
            isFillViewport = true
        }
        ViewCompat.setOnApplyWindowInsetsListener(scrolling) { view, insets ->
            val safeArea = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(safeArea.left, safeArea.top, safeArea.right, safeArea.bottom)
            insets
        }
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(22), dp(24), dp(28))
        }
        scrolling.addView(column)
        brand = text("", 30, strong = true).apply {
            gravity = Gravity.START
            letterSpacing = -.027f
        }
        column.addView(brand, LinearLayout.LayoutParams(-1, -2))
        val utilities = LinearLayout(this).apply { gravity = Gravity.END }
        history = action("") { showHistory() }
        settings = action("") { showSettings() }
        utilities.addView(history)
        if (BuildConfig.HOSTED_SERVER.isEmpty()) utilities.addView(settings)
        column.addView(utilities, LinearLayout.LayoutParams(-1, -2).apply {
            topMargin = dp(5)
            bottomMargin = dp(13)
        })
        screenTitle = text("", 23, strong = true).apply { gravity = Gravity.START }
        column.addView(screenTitle, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(12) })

        val voiceCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(19), dp(28), dp(19), dp(25))
            background = GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                intArrayOf(Color.rgb(27, 53, 70), Color.rgb(19, 42, 63)),
            ).apply { cornerRadius = dp(24).toFloat() }
        }
        column.addView(voiceCard, LinearLayout.LayoutParams(-1, -2))

        mic = ImageButton(this).apply {
            setImageResource(R.drawable.ic_public_report)
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
            setPadding(0, 0, 0, 0)
            this.background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.rgb(74, 105, 94))
            }
            setPadding(dp(7), dp(7), dp(7), dp(7))
            setOnClickListener { tapMic() }
        }
        voiceCard.addView(mic, LinearLayout.LayoutParams(dp(132), dp(132)))
        heading = text("", 21, strong = true).apply { setTextColor(Color.rgb(249, 250, 246)) }
        voiceCard.addView(heading, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })
        details = text("", 16).apply {
            setPadding(dp(14), dp(12), dp(14), dp(12))
            background = panelBackground(Color.WHITE)
        }
        column.addView(details, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })

        preview = PreviewView(this).apply { implementationMode = PreviewView.ImplementationMode.COMPATIBLE }
        column.addView(preview, LinearLayout.LayoutParams(-1, dp(230)).apply { topMargin = dp(14) })
        shutter = action("", solid = true) {
            if (camera == null) requestCamera() else takePhoto()
        }
        pickPhoto = action("") { gallery.launch("image/*") }
        repeat = action("") {
            val message = when (step) {
                Step.LANDMARK -> "location"
                Step.PHOTO -> "photo"
                else -> null
            }
            if (step == Step.CATEGORY) say(languageTools.pothole(displayLanguage, "scope"))
            else if (step == Step.ADDRESS_REVIEW) {
                recorder.cancel()
                say(languageTools.prompt(displayLanguage, "locationLabel") + ". " + landmark.take(150), autoRecord = true)
            }
            else message?.let { deliver(it, autoRecord = step != Step.PHOTO) }
        }
        upload = action("Retry upload") { if (receipt.isNotBlank()) retryUpload(receipt) }
        again = action("", solid = true) { resetReport() }
        typeAnswer = action("") { showTypedAnswer() }
        fixDescription = action("") { showTypedAnswer(Step.DESCRIPTION) }
        fixLandmark = action("") { showTypedAnswer(Step.LANDMARK) }
        retryGps = action("") { requestGpsPermission() }
        approve = action("", solid = true) { openPhotoStep() }
        for (button in listOf(approve, shutter, pickPhoto, repeat, typeAnswer, fixDescription, fixLandmark, retryGps, upload, again)) {
            column.addView(button, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(7) })
        }
        return scrolling
    }

    private fun text(value: String, size: Int, strong: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(Color.rgb(23, 40, 67))
        gravity = Gravity.CENTER
        if (strong) setTypeface(typeface, Typeface.BOLD)
    }

    private fun action(label: String, solid: Boolean = false, select: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        textSize = 16f
        minHeight = dp(48)
        val fill = if (solid) Color.rgb(38, 82, 73) else Color.WHITE
        background = RippleDrawable(ColorStateList.valueOf(0x22478771), panelBackground(fill), null)
        setTextColor(if (solid) Color.WHITE else Color.rgb(23, 40, 67))
        setPadding(dp(13), dp(8), dp(13), dp(8))
        setOnClickListener { select() }
    }

    private fun panelBackground(fill: Int) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(14).toFloat()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

    private fun render() {
        val locale = displayLanguage
        brand.text = languageTools.ui(locale, "brand")
        screenTitle.text = languageTools.ui(locale, "title")
        history.text = languageTools.ui(locale, "saved")
        settings.text = languageTools.ui(locale, "settings")
        mic.visibility = if (step in listOf(Step.COMPLETE, Step.PHOTO)) View.GONE else View.VISIBLE
        mic.isEnabled = !busy
        mic.alpha = if (busy) .45f else 1f
        val tap = languageTools.ui(locale, "tap")
        mic.contentDescription = if (recorder.isRecording) languageTools.ui(locale, "stop") else tap
        heading.text = instruction.ifEmpty { tap }
        val label = languageTools.label(locale, category)
        val gpsLabel = gps?.let {
            locationDetails(locale, it.latitude, it.longitude, it.accuracy.toDouble())
        } ?: when {
            gpsCapture != null -> languageTools.ui(locale, "gpsWorking")
            gpsAttempted -> languageTools.ui(locale, "gpsMissing")
            else -> ""
        }
        details.text = if (step == Step.COMPLETE) languageTools.ui(locale, "id") + " " + receipt.take(8).uppercase(Locale.ROOT)
        else listOf(label, description, landmark, gpsLabel).filter(String::isNotBlank).joinToString("\n")
        details.visibility = if (details.text.isEmpty()) View.GONE else View.VISIBLE
        preview.visibility = if (step == Step.PHOTO && camera != null) View.VISIBLE else View.GONE
        shutter.text = languageTools.prompt(locale, "camera")
        shutter.visibility = if (step == Step.PHOTO) View.VISIBLE else View.GONE
        shutter.isEnabled = !busy
        pickPhoto.text = languageTools.prompt(locale, "pick")
        pickPhoto.visibility = if (step == Step.PHOTO) View.VISIBLE else View.GONE
        pickPhoto.isEnabled = !busy
        repeat.text = languageTools.prompt(locale, "repeat")
        repeat.visibility = if (language != null && step !in listOf(Step.DESCRIPTION, Step.COMPLETE)) View.VISIBLE else View.GONE
        repeat.isEnabled = !busy && (!recorder.isRecording || step == Step.ADDRESS_REVIEW)
        again.text = languageTools.prompt(locale, "newReport")
        again.visibility = if (step in listOf(Step.COMPLETE, Step.PHOTO, Step.ADDRESS_REVIEW)) View.VISIBLE else View.GONE
        again.isEnabled = !busy
        typeAnswer.text = languageTools.ui(locale, "type")
        typeAnswer.visibility = if (step in listOf(Step.COMPLETE, Step.PHOTO, Step.ADDRESS_REVIEW)) View.GONE else View.VISIBLE
        fixDescription.text = languageTools.ui(locale, "editDescription")
        fixDescription.visibility = if (description.isNotBlank() && step in listOf(Step.CATEGORY, Step.LANDMARK, Step.ADDRESS_REVIEW, Step.PHOTO)) View.VISIBLE else View.GONE
        fixLandmark.text = languageTools.ui(locale, "editLocation")
        fixLandmark.visibility = if (step == Step.PHOTO || step == Step.ADDRESS_REVIEW) View.VISIBLE else View.GONE
        retryGps.text = languageTools.ui(locale, "gpsRetry")
        retryGps.visibility = if (step in listOf(Step.PHOTO, Step.ADDRESS_REVIEW) && (gps?.accuracy ?: Float.MAX_VALUE) > 50 && gpsCapture == null) View.VISIBLE else View.GONE
        approve.text = languageTools.address(locale, "approve")
        approve.visibility = if (step == Step.ADDRESS_REVIEW) View.VISIBLE else View.GONE
        typeAnswer.isEnabled = !busy && !recorder.isRecording
        for (button in listOf(approve, fixDescription, fixLandmark, retryGps)) button.isEnabled = !busy
        upload.text = languageTools.ui(locale, "retrySave")
        upload.visibility = if (step == Step.COMPLETE && pending) View.VISIBLE else View.GONE
        upload.isEnabled = !busy
    }

    private fun showInstruction(value: String) {
        instruction = value
        render()
    }

    private fun tapMic() {
        android.util.Log.i("PublicReportMic", "Mic tapped. recording=${recorder.isRecording}")
        when {
            recorder.isRecording -> recorder.stop()
            busy -> Unit
            service.address.isBlank() -> showSettings()
            hasPermission(Manifest.permission.RECORD_AUDIO) -> startRecording()
            else -> micPermission.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    private fun hasPermission(permission: String) = ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED

    private fun startRecording() {
        if (busy || recorder.isRecording || step in listOf(Step.COMPLETE, Step.PHOTO) ||
            !lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
        ) return
        try {
            cancelReply()
            recorder.start(automatic = true, confirmation = step == Step.ADDRESS_REVIEW) { file ->
                if (file == null) showInstruction(languageTools.deviceMessage(displayLanguage, "mic"))
                else recognize(file)
            }
            showInstruction(languageTools.prompt(displayLanguage, "listening"))
        } catch (error: Exception) {
            android.util.Log.w("PublicReportMic", "Could not start recording: ${error.javaClass.simpleName}")
            showInstruction(languageTools.deviceMessage(displayLanguage, "mic"))
        }
    }

    private fun recognize(file: File) {
        busy = true
        val recordedStep = step
        showInstruction(languageTools.prompt(displayLanguage, "processing"))
        lifecycleScope.launch {
            val result = withContext(Dispatchers.IO) {
                try {
                    runCatching { service.transcribe(file, language, recordedStep == Step.ADDRESS_REVIEW) }.getOrNull()
                } finally {
                    file.delete()
                }
            }
            busy = false
            if (step != recordedStep) return@launch
            if (result == null) {
                showInstruction(languageTools.ui(displayLanguage, "voiceError"))
                return@launch
            }
            if (result.optString("reason") == "quiet") {
                showInstruction(languageTools.deviceMessage(displayLanguage, "mic"))
                return@launch
            }
            val heard = result.optString("text").trim()
            val detected = result.optString("language")
            if (heard.isBlank() || !languageTools.supports(detected)) {
                reportUnclear(detected)
                return@launch
            }
            acceptAnswer(heard, detected, spoken = true)
        }
    }

    private fun acceptAnswer(heard: String, detected: String, spoken: Boolean) {
        val locale = language ?: detected
        when (step) {
            Step.DESCRIPTION, Step.CATEGORY -> {
                val label = languageTools.classify(heard)
                if (category != "pothole" && label != null && label != "pothole") {
                    step = Step.CATEGORY
                    description = heard
                    say(languageTools.pothole(locale, "scope"), locale = locale)
                    return
                }
                language = locale
                preferredLanguage = locale
                category = "pothole"
                description = heard
                if (landmark.isNotBlank()) {
                    reviewAddress(spoken)
                    return
                }
                step = Step.LANDMARK
                deliver("location", autoRecord = spoken)
            }
            Step.LANDMARK -> {
                val echo = spoken && listOf(instruction, description, languageTools.prompt(locale, "location"))
                    .any { languageTools.matchesSpeech(heard, it) }
                if (languageTools.isVague(heard) || languageTools.confirmsAddress(heard, locale) || echo) deliver("precise", autoRecord = spoken)
                else {
                    landmark = heard
                    reviewAddress(spoken)
                }
            }
            Step.ADDRESS_REVIEW -> {
                if (languageTools.confirmsAddress(heard, locale)) openPhotoStep()
                else say(languageTools.address(locale, "prompt"))
            }
            Step.PHOTO, Step.COMPLETE -> Unit
        }
    }

    private fun reviewAddress(spoken: Boolean) {
        step = Step.ADDRESS_REVIEW
        savePotholeDraft()
        if (!gpsAttempted && hasLocationPermission()) requestGps()
        val locale = displayLanguage
        say(languageTools.address(locale, "prompt"), autoRecord = spoken)
    }

    private fun openPhotoStep() {
        if (step != Step.ADDRESS_REVIEW || landmark.isBlank() || busy) return
        recorder.cancel()
        cancelReply()
        step = Step.PHOTO
        render()
        requestLocationAndCamera()
    }

    private fun showTypedAnswer(field: Step = step) {
        val locale = displayLanguage
        recorder.cancel()
        cancelReply()
        val previous = if (field == Step.LANDMARK) landmark else description
        val input = EditText(this).apply {
            hint = languageTools.ui(locale, "input")
            filters = arrayOf(android.text.InputFilter.LengthFilter(400))
            setText(previous)
            setSelection(text.length)
        }
        AlertDialog.Builder(this).setTitle(languageTools.ui(locale, "type")).setView(input)
            .setNegativeButton(languageTools.ui(locale, "close"), null)
            .setPositiveButton(languageTools.ui(locale, "next")) { _, _ ->
                val value = input.text.toString().trim()
                if (value.isNotBlank()) {
                    if (step == Step.PHOTO) closeCamera()
                    step = field
                    acceptAnswer(value, languageTools.typedLanguage(value), spoken = false)
                }
            }.show()
    }

    private fun cancelReply() {
        replyVersion++
        closeVoice?.invoke()
    }

    private fun reportUnclear(candidate: String? = null) {
        val locale = language ?: candidate?.takeIf(languageTools::supports) ?: displayLanguage
        say(languageTools.prompt(locale, "retry"), locale = locale)
    }

    private fun deliver(key: String, autoRecord: Boolean = false) {
        say(languageTools.prompt(displayLanguage, key), autoRecord)
    }

    private fun say(message: String, autoRecord: Boolean = false, locale: String = displayLanguage) {
        cancelReply()
        val version = replyVersion
        busy = false
        replyLanguage = locale
        showInstruction(message)
        lifecycleScope.launch {
            val audio = withContext(Dispatchers.IO) { runCatching { service.speak(locale, message) }.getOrNull() }
            if (version != replyVersion) return@launch
            val active = lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
            val heard = active && audio != null && playVoice(audio, version)
            if (autoRecord && heard && hasPermission(Manifest.permission.RECORD_AUDIO)) {
                delay(300)
                if (version == replyVersion) startRecording()
            }
        }
    }

    private suspend fun playVoice(audio: ByteArray, version: Int): Boolean {
        val file = withContext(Dispatchers.IO) {
            runCatching { File.createTempFile("public-reply-", ".wav", cacheDir).apply { writeBytes(audio) } }.getOrNull()
        } ?: return false
        if (version != replyVersion) {
            file.delete()
            return false
        }
        return suspendCancellableCoroutine { continuation ->
            val player = MediaPlayer()
            var released = false
            fun end(heard: Boolean) {
                if (released) return
                released = true
                closeVoice = null
                player.release()
                file.delete()
                if (continuation.isActive) continuation.resume(heard)
            }
            closeVoice = { end(false) }
            continuation.invokeOnCancellation { runOnUiThread { end(false) } }
            runCatching {
                player.setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build())
                player.setDataSource(file.path)
                player.setOnPreparedListener { prepared ->
                    runCatching { prepared.start() }.onFailure { end(false) }
                }
                player.setOnCompletionListener { end(true) }
                player.setOnErrorListener { _, _, _ ->
                    end(false)
                    true
                }
                player.prepareAsync()
            }.onFailure { end(false) }
        }
    }

    private fun requestLocationAndCamera() {
        if (hasLocationPermission()) {
            requestGps()
            requestCamera()
        } else {
            requestGpsPermission()
        }
    }

    private fun hasLocationPermission() = hasPermission(Manifest.permission.ACCESS_COARSE_LOCATION) || hasPermission(Manifest.permission.ACCESS_FINE_LOCATION)

    private fun requestGpsPermission() {
        if (hasLocationPermission()) requestGps()
        else locationPermission.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
    }

    private fun requestGps() {
        if ((gps?.accuracy ?: Float.MAX_VALUE) <= 50 || gpsCapture != null) return
        gpsAttempted = true
        if (!hasPermission(Manifest.permission.ACCESS_COARSE_LOCATION) && !hasPermission(Manifest.permission.ACCESS_FINE_LOCATION)) {
            render()
            return
        }
        val capture = CompletableDeferred<Unit>()
        gpsCapture = capture
        render()
        location.request(onFix = { fix ->
            if (fix.accuracy < (gps?.accuracy ?: Float.MAX_VALUE)) gps = fix
            savePotholeDraft()
            render()
        }, onComplete = {
            gpsCapture = null
            capture.complete(Unit)
            render()
        })
    }

    private fun requestCamera() {
        if (hasPermission(Manifest.permission.CAMERA)) openCamera()
        else cameraPermission.launch(Manifest.permission.CAMERA)
    }

    private fun openCamera() {
        if (camera != null || step != Step.PHOTO) return
        try {
            val controller = LifecycleCameraController(this).apply {
                cameraSelector = CameraSelector.DEFAULT_BACK_CAMERA
                setEnabledUseCases(CameraController.IMAGE_CAPTURE)
                bindToLifecycle(this@MainActivity)
            }
            camera = controller
            preview.controller = controller
            cameraUnavailable = false
            deliver("photo")
            preview.post { preview.requestRectangleOnScreen(android.graphics.Rect(0, 0, preview.width, preview.height), false) }
        } catch (_: Exception) {
            closeCamera()
            cameraFailed()
        }
    }

    private fun cameraFailed() {
        cameraUnavailable = true
        say(languageTools.deviceMessage(displayLanguage, "camera"))
    }

    private fun closeCamera() {
        camera?.unbind()
        if (::preview.isInitialized) preview.controller = null
        camera = null
    }

    private fun takePhoto() {
        val controller = camera ?: return
        val photo = runCatching { File.createTempFile("public-photo-", ".jpg", cacheDir) }.getOrNull() ?: return
        busy = true
        render()
        val callback = object : ImageCapture.OnImageSavedCallback {
            override fun onImageSaved(result: ImageCapture.OutputFileResults) = checkPhoto(photo)
            override fun onError(error: ImageCaptureException) = discardPhoto(photo)
        }
        runCatching {
            controller.takePicture(ImageCapture.OutputFileOptions.Builder(photo).build(), ContextCompat.getMainExecutor(this), callback)
        }.onFailure { discardPhoto(photo) }
    }

    private fun discardPhoto(photo: File) {
        photo.delete()
        deliver("retake")
    }

    private fun checkPhoto(file: File) {
        lifecycleScope.launch {
            val image = withContext(Dispatchers.IO) {
                try {
                    runCatching { ReportPhoto.checkedJpeg(file) }.getOrNull()
                } finally {
                    file.delete()
                }
            }
            if (image == null) {
                deliver("retake")
                return@launch
            }
            showInstruction(languageTools.pothole(displayLanguage, "checking"))
            val verdict = withContext(Dispatchers.IO) {
                runCatching { service.checkPhoto(image) }.getOrDefault("unavailable")
            }
            if (verdict != "match") {
                val message = if (verdict == "mismatch" || verdict == "uncertain") verdict else "unavailable"
                say(languageTools.pothole(displayLanguage, message))
                return@launch
            }
            gpsCapture?.await()
            val time = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }
            val report = JSONObject().put("id", UUID.randomUUID().toString())
                .put("category", category).put("language", displayLanguage)
                .put("description", description.take(1200)).put("landmark", landmark.take(1200))
                .put("gps", gpsRecord()).put("reportedAt", time.format(Date())).put("photo", image)
            val saved = withContext(Dispatchers.IO) { runCatching { queue.save(report, pending = true) }.isSuccess }
            if (!saved) {
                say(languageTools.deviceMessage(displayLanguage, "save"))
                return@launch
            }
            closeCamera()
            location.close()
            queue.clearIntake()
            showReceipt(report)
        }
    }

    private fun gpsRecord(): Any = gps?.let {
        JSONObject().put("latitude", it.latitude).put("longitude", it.longitude)
            .put("accuracyMeters", it.accuracy.toDouble())
    } ?: JSONObject.NULL

    private fun savePotholeDraft() {
        val intake = JSONObject().put("language", displayLanguage)
            .put("description", description).put("landmark", landmark).put("gps", gpsRecord())
        runCatching { queue.saveIntake(intake) }
    }

    private fun restorePotholeDraft() {
        val intake = queue.readIntake() ?: return
        val locale = intake.optString("language")
        val details = intake.optString("description")
        val place = intake.optString("landmark")
        if (!languageTools.supports(locale) || details.isBlank() || place.isBlank()) return
        language = locale
        description = details
        landmark = place
        category = "pothole"
        step = Step.ADDRESS_REVIEW
        instruction = languageTools.address(locale, "prompt")
        gps = intake.optJSONObject("gps")?.let { coordinates ->
            Location("draft").apply {
                latitude = coordinates.getDouble("latitude")
                longitude = coordinates.getDouble("longitude")
                accuracy = coordinates.getDouble("accuracyMeters").toFloat()
            }
        }
    }

    private fun showReceipt(report: JSONObject) {
        receipt = report.getString("id")
        step = Step.COMPLETE
        pending = true
        busy = true
        render()
        lifecycleScope.launch {
            pending = !withContext(Dispatchers.IO) {
                runCatching {
                    service.submit(report) && queue.save(report, pending = false).let { true }
                }.getOrDefault(false)
            }
            if (pending) say(pendingText(displayLanguage))
            else deliver("saved")
        }
    }

    private fun retryUpload(id: String) {
        busy = true
        render()
        lifecycleScope.launch {
            val record = withContext(Dispatchers.IO) { queue.record(id) }
            if (record == null) {
                busy = false
                render()
                return@launch
            }
            val report = record.getJSONObject("report")
            location.close()
            closeCamera()
            language = report.getString("language")
            showReceipt(report)
        }
    }

    private fun resetReport() {
        cancelReply()
        closeCamera()
        location.close()
        gpsCapture?.cancel()
        gpsCapture = null
        gpsAttempted = false
        queue.clearIntake()
        language = null
        replyLanguage = null
        category = ""
        description = ""
        landmark = ""
        receipt = ""
        gps = null
        pending = false
        cameraUnavailable = false
        step = Step.DESCRIPTION
        showInstruction("")
    }

    private fun showHistory() {
        if (busy || recorder.isRecording) return
        lifecycleScope.launch {
            val locale = displayLanguage
            val records = withContext(Dispatchers.IO) { queue.recent() }
            val close = languageTools.ui(locale, "close")
            val dialog = AlertDialog.Builder(this@MainActivity).setTitle(languageTools.ui(locale, "saved"))
                .setNegativeButton(close, null)
            if (records.isEmpty()) dialog.setMessage(languageTools.ui(locale, "empty"))
            else {
                val labels = records.map { record ->
                    val report = record.getJSONObject("report")
                    val name = languageTools.label(locale, report.getString("category"))
                    val state = if (record.getBoolean("pending")) "Waiting to upload" else "Saved"
                    "$name · $state\n${report.getString("landmark")}"
                }
                dialog.setItems(labels.toTypedArray()) { _, index ->
                    val record = records[index]
                    val report = record.getJSONObject("report")
                    val id = report.getString("id")
                    if (record.getBoolean("pending")) retryUpload(id)
                    else showReportDetails(report, labels[index], locale)
                }
            }
            dialog.show()
        }
    }

    private fun showReportDetails(summary: JSONObject, title: String, locale: String) {
        lifecycleScope.launch {
            val bitmap = withContext(Dispatchers.IO) {
                val record = queue.record(summary.getString("id")) ?: return@withContext null
                val photo = record.getJSONObject("report").optString("photo")
                runCatching {
                    val bytes = android.util.Base64.decode(photo, android.util.Base64.DEFAULT)
                    android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                }.getOrNull()
            }
            if (!lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return@launch
            val fix = summary.optJSONObject("gps")
            val position = fix?.let {
                locationDetails(locale, it.getDouble("latitude"), it.getDouble("longitude"), it.getDouble("accuracyMeters"))
            } ?: languageTools.ui(locale, "gpsMissing")
            val description = languageTools.ui(locale, "description") + "\n" + summary.getString("description")
            val landmark = languageTools.ui(locale, "landmark") + "\n" + summary.getString("landmark")
            val content = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(24), dp(12), dp(24), dp(16))
                addView(TextView(this@MainActivity).apply {
                    text = listOf(description, landmark, position).joinToString("\n\n")
                    textSize = 16f
                })
                if (bitmap != null) {
                    addView(android.widget.ImageView(this@MainActivity).apply {
                        setImageBitmap(bitmap)
                        scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
                        contentDescription = languageTools.ui(locale, "photo")
                    }, LinearLayout.LayoutParams(-1, dp(240)).apply { topMargin = dp(12) })
                }
            }
            val scroll = ScrollView(this@MainActivity).apply { addView(content) }
            AlertDialog.Builder(this@MainActivity).setTitle(title).setView(scroll)
                .setPositiveButton(languageTools.ui(locale, "close"), null).show()
        }
    }

    private fun locationDetails(locale: String, latitude: Double, longitude: Double, accuracy: Double): String =
        languageTools.ui(locale, "gps") + "\n" +
            "%.5f, %.5f (±%d m)".format(Locale.ROOT, latitude, longitude, kotlin.math.ceil(accuracy).toInt())

    private fun showSettings() {
        if (busy || recorder.isRecording) return
        val input = EditText(this).apply {
            setSingleLine(true)
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_URI
            hint = BuildConfig.DEFAULT_SERVER.ifBlank { "http://192.168.1.20:8000" }
            setText(service.address)
        }
        val panel = LinearLayout(this).apply {
            setPadding(dp(24), 0, dp(24), 0)
            addView(input, LinearLayout.LayoutParams(-1, -2))
        }
        val builder = AlertDialog.Builder(this).setTitle("Test server")
            .setMessage("Enter the server address supplied with the APK. Use a trusted Wi-Fi network for a local demo.")
            .setView(panel).setNegativeButton("Cancel", null).setPositiveButton("Save", null)
        if (BuildConfig.DEFAULT_SERVER.isNotBlank()) builder.setNeutralButton("Use laptop address", null)
        val dialog = builder.show()
        fun connect(address: String) {
            service.address = address
            getPreferences(MODE_PRIVATE).edit().putString("server", address).apply()
            dialog.dismiss()
            checkConnection()
        }
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL)?.setOnClickListener {
            ReportService.validateAddress(BuildConfig.DEFAULT_SERVER)?.let(::connect)
        }
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val address = ReportService.validateAddress(input.text.toString())
            if (address == null) input.error = "Enter an HTTPS or local network address with its port."
            else connect(address)
        }
    }

    private fun checkConnection() {
        busy = true
        showInstruction("Checking the test server…")
        lifecycleScope.launch {
            val result = withContext(Dispatchers.IO) { runCatching { service.unavailableServices() } }
            busy = false
            val message = result.fold(
                onSuccess = { missing ->
                    if (missing.isEmpty()) "Connected to the Public Report server."
                    else "Server reached. Unavailable services: ${missing.joinToString()}."
                },
                onFailure = { error ->
                    val reason = when (error) {
                        is SocketTimeoutException -> "The server did not respond"
                        is ConnectException -> "Could not connect"
                        else -> "Connection failed (${error.javaClass.simpleName})"
                    }
                    "$reason at ${service.address}. Check that Public Report has Wi-Fi access."
                },
            )
            showInstruction(message)
        }
    }

    private fun pendingText(locale: String) = when (locale) {
        "te" -> "నివేదిక ఫోన్‌లో సేవ్ అయింది. ఇంకా పంపబడలేదు."
        "hi" -> "रिपोर्ट फ़ोन में सेव है। अभी भेजी नहीं गई है।"
        "kn" -> "ವರದಿ ಫೋನ್‌ನಲ್ಲಿ ಉಳಿದಿದೆ. ಇನ್ನೂ ಕಳುಹಿಸಲಾಗಿಲ್ಲ."
        "ta" -> "புகார் போனில் சேமிக்கப்பட்டுள்ளது. இன்னும் அனுப்பப்படவில்லை."
        "mr" -> "तक्रार फोनमध्ये जतन झाली आहे. अजून पाठवलेली नाही."
        "bn" -> "অভিযোগ ফোনে সংরক্ষিত আছে। এখনও পাঠানো হয়নি।"
        else -> "Your report is saved on this phone and waiting to upload."
    }
}
