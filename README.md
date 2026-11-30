# Public Report

Public Report is a native Android app for reporting potholes by voice. A person describes the issue and gives a landmark in their own language, takes a photo, and hears a confirmation after the report saves. The Round 2 demo covers potholes. The planned full version includes blocked drains, broken streetlights, missed garbage collection, and delivery to participating municipal teams.

## Build and run the Android app

### Install the Android APK

[Download the Public Report Android APK](./Public-Report-Android.apk) (Android 6.0 or later). On GitHub, open the file link and choose **Download raw file**.

1. Open the downloaded APK on your Android phone and tap **Install**.
2. Open Public Report, go to **Settings**, and save the hosted backend address: `https://public-report-446419863216.us-central1.run.app`.
3. Tap the microphone to start a voice report.

### Build from source

Open `android/` in Android Studio with JDK 17 and Android SDK 35. The app uses Kotlin and CameraX and supports Android 6.0 or later.

On Windows, open a terminal in `android/` and run the following command.

```powershell
.\gradlew.bat :app:assembleDebug
```

Gradle writes the installable APK to `android/app/build/outputs/apk/debug/`. Install it on your phone and enter the running backend address in the app’s **Settings**. The app opens its main screen without credentials. A build can prefill the address using `-PpublicReportServer=http://192.168.1.20:8000`. Substitute your backend’s actual address.

For an APK that connects automatically, build with `-PpublicReportHostedServer=https://api.example.com` using your deployed backend's HTTPS origin. The hosted address takes precedence over saved test addresses, and the app removes the server settings button from that build.

For a phone test over trusted Wi-Fi, bind the backend to the LAN and make its port reachable on that network. For a USB test, use `adb reverse tcp:8000 tcp:8000` and enter `http://127.0.0.1:8000` in the app.

## Backend and judge preview

Start Docker with a Linux container engine. Open a terminal in this folder and run the command below.

```sh
docker compose up --build
```

Open the [reporting screen](http://localhost:8000) and the [staff queue](http://localhost:8000/staff.html). The first build downloads the public models and dependencies. Those downloads and local inference require no API keys. The container saves real demo reports and photos in a persistent SQLite volume. Stop it with Ctrl+C.

1. Tap the microphone, describe a pothole, and pause, or tap the microphone again. The app switches the reporting screen to the detected language and asks for the address or nearest named landmark.
2. Say the address or landmark. The app shows it for review and starts looking for the device’s location. Use the correction buttons to edit the existing description or address if a word was misheard.
3. Say yes or choose **Use this address**. The camera opens and the app asks for a photo. If the device provides a location, the report stores its coordinates and accuracy alongside the spoken address. Use the location retry button if needed.
4. Take a picture or choose a file. The app checks brightness and sharpness, then checks how well the image matches a pothole. A clear but unrelated photo triggers a spoken retry. An unclear match keeps the intake as a draft.
5. A matching report saves automatically and gets an ID. In the staff queue, select **Refresh** to see the saved description, landmark, device location if available, and photo.

The reporting screen also has a text fallback and an explicitly labelled sample walkthrough. The sample stays in the browser. Real submissions use the photo check and staff queue.

### Hosted Android demo

Deploy the Dockerfile to Cloud Run with `PUBLIC_REPORT_FIREBASE_PROJECT` set to your Firebase project ID and `PUBLIC_REPORT_FIREBASE_BUCKET` set to the bucket name. Attach a Cloud Run service account that can write to the project's Firestore database and create objects in its Storage bucket. The backend uses the service account credentials provided by Cloud Run.

The hosted backend writes to the Firestore collection `public_reports`. A document with `saved: true` has its verified JPEG in Storage at the `photoObject` path. View hosted reports and photos in the Firebase console. The local Docker demo stores its reports in the SQLite volume and exposes its staff queue on localhost.

### Run the backend directly

Install Python 3.10 or 3.11 and eSpeak NG, then install the Python packages with `python -m pip install -r requirements.txt`. Use the following public model setup, run from the project root.

```sh
python -c "from faster_whisper.utils import download_model; download_model('small', output_dir='models/whisper')"
python -c "from faster_whisper.utils import download_model; download_model('ukta-app/whisper-telugu-ct2', output_dir='models/telugu')"
python -c "from huggingface_hub import snapshot_download; snapshot_download('polvallverdu/voxlingua107-onnx', local_dir='models/language', allow_patterns=['voxlingua107.onnx', 'lang_map.json'])"
python fetch_photo_model.py
python fetch_voices.py
```

Set `ROADREPORT_MODEL` to `models/whisper`, `ROADREPORT_TELUGU_MODEL` to `models/telugu`, and `ROADREPORT_LANGUAGE_MODEL` to `models/language`. On Windows, if you use the eSpeak library as a fallback, set `ROADREPORT_ESPEAK_DLL` to its DLL path with eSpeak data next to it. Run `python server.py`. The launcher binds to localhost by default and uses `models/photo` for the image model and `models/voice` for the voices.

## Review the code

| Path | Responsibility |
| --- | --- |
| `android/app/src/main/java/in/publicreport/app/` | Native screens and reporting state, hardware access, server calls, and private drafts |
| `public/app.js` and `public/language.js` | Browser reporting flow and translated prompts |
| `server.py` and `reports.py` | Speech and photo endpoints, report validation, and duplicate-safe storage |
| `photo_check.py` | Local image relevance check with a separate uncertain outcome |
| `Dockerfile` and `docker-compose.yml` | Key-free judge startup and persistent report storage |

Run the report API regression check with `python -m unittest discover -s tests -v` after installing requirements.

## Dependencies and limits

Speech recognition runs locally with VoxLingua107, Faster Whisper, and a Telugu-tuned Whisper model. Accents, very short speech, mixed languages, and traffic noise can affect recognition. Check the transcript before approving the address. [VoxLingua107](https://huggingface.co/speechbrain/lang-id-voxlingua107-ecapa), [Faster Whisper](https://github.com/SYSTRAN/faster-whisper), [Telugu model](https://huggingface.co/ukta-app/whisper-telugu-ct2)

Telugu, Hindi, and English replies use the Padmavathi, Priyamvada, and Lessac Piper voices. Kannada, Tamil, Marathi, and Bengali replies use the female AI4Bharat Rasa speakers. The Rasa model is licensed under CC BY 4.0 and runs through the pinned quantized ONNX export. eSpeak NG is the fallback when a model is unavailable. [Piper voice cards](https://huggingface.co/rhasspy/piper-voices), [AI4Bharat Rasa model](https://huggingface.co/ai4bharat/vits_rasa_13), [ONNX release](https://github.com/h2210316651/indic-tts/releases/tag/v1.0.0), [eSpeak NG](https://github.com/espeak-ng/espeak-ng)

The photo check compares the full image and overlapping road crops with pothole and unrelated descriptions using a [pinned ONNX export of CLIP](https://huggingface.co/Xenova/clip-vit-base-patch32/tree/4c1807b705b1d015fb032789cc4d221b23025a6f). Its scores are heuristic. Obscured or unusual damage can need a retake even when the photo is sharp. The user keeps their draft when the model is uncertain or unavailable. Reporting data stays in the prototype's own server database.
