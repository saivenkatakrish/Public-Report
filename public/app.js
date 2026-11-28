import { addressReview, categories, classifyComplaint, confirmsAddress, deviceMessages, guessTypedLanguage, interfaceText, isVagueLocation, languages, matchesSpokenText, potholePrompts, words } from './language.js';
import { checkPhoto, openCamera, phoneLocation, recognizeSpeech, recordSpeech, VoicePlayer } from './devices.js';
import { listReports, saveReport } from './storage.js';

const element = (id) => document.getElementById(id);
const mic = element('mic');
const textForm = element('text-form');
const textInput = element('text-input');
const camera = element('camera');
const video = element('camera-video');
const photoInput = element('photo-file');
const reportDialog = element('reports-dialog');
const steps = Array.from(document.querySelectorAll('.report-steps li'));
const voice = new VoicePlayer(element('reply-audio'));
const filter = element('filter');
const urls = new Set();

let stage = 'describe';
let recordingControls = null;
let busy = false;
let recording = false;
let cameraRequest = 0;
let stream = null;
let promptNumber = 0;
let listRequest = 0;
let instruction = '';
let replyLanguage = null;
const deviceLanguage = navigator.language?.split('-')[0].toLowerCase();
let preferredLanguage = languages[deviceLanguage] ? deviceLanguage : 'en';
let draft = newDraft();
const draftKey = 'public-report-pothole-draft';

function newDraft() {
  return {
    id: crypto.randomUUID(),
    language: null,
    category: null,
    description: '',
    location: '',
    gps: null,
    gpsPending: null,
    photo: null,
    sample: false,
  };
}

function currentWords() {
  return words[screenLanguage()];
}

function screenLanguage() {
  return draft.language || replyLanguage || preferredLanguage;
}

const staticLabels = {
  'brand-name': 'brand', 'main-title': 'title', 'main-summary': 'summary', instruction: 'start',
  'toggle-text': 'type', 'text-label': 'input', 'text-send': 'next', sample: 'sample', 'sample-photo': 'demoImage',
  'retry-save': 'retrySave', 'preview-title': 'preview', 'category-label': 'category', 'description-label': 'description',
  'location-label': 'landmark', 'gps-label': 'gps', 'photo-preview-label': 'photo', privacy: 'privacy',
  'staff-label': 'staff', 'saved-label': 'saved', 'reports-title': 'saved', 'filter-label': 'category',
  'edit-description': 'editDescription', 'edit-location': 'editLocation', 'retry-gps': 'gpsRetry',
};

function rememberDraft() {
  if (draft.sample) return;
  const { id, language, category, description, location, gps } = draft;
  try {
    sessionStorage.setItem(draftKey, JSON.stringify({ id, language, category, description, location, gps }));
  } catch {
    // Keep the intake in the current tab when session storage is unavailable.
  }
}

function recoverDraft() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(draftKey));
    if (saved?.category !== 'pothole' || !languages[saved.language] || !saved.location || !saved.description) return;
    draft = { ...draft, ...saved };
    draft.gpsAttempted = !draft.gps;
    stage = 'review';
    preferredLanguage = draft.language;
    instruction = addressReview[draft.language].prompt;
  } catch {
    // A new report remains available if no intake can be read.
  }
}

function clearDraft() {
  try { sessionStorage.removeItem(draftKey); } catch { /* storage is unavailable */ }
}

function status(text, error = false) {
  const region = element('status');
  region.textContent = text;
  region.classList.toggle('error', error);
  region.lang = screenLanguage();
}

function deviceProblem(kind, speak = true) {
  const message = deviceMessages[screenLanguage()][kind];
  status(message, true);
  if (speak && draft.language) void say(message);
}

function categoryName(key, language = 'en') {
  return categories[key]?.labels[language] || '—';
}

function render() {
  const locale = screenLanguage();
  const ui = interfaceText[locale];
  const copy = currentWords();
  const finished = stage === 'complete';
  const takingPhoto = stage === 'camera';
  const micLabel = recording ? copy.listening : (instruction || ui.tap);

  document.documentElement.lang = locale;
  document.title = ui.brand + ' · ' + ui.title;
  for (const [id, key] of Object.entries(staticLabels)) element(id).textContent = ui[key];
  textInput.placeholder = ui.input;
  element('reply-audio').setAttribute('aria-label', ui.voice);
  element('close-reports').setAttribute('aria-label', ui.close);
  if (filter.options.length) filter.options[0].textContent = categoryName('pothole', locale);

  element('report-flow').dataset.stage = stage;
  const shownStep = { category: 'describe', review: 'location' }[stage] || stage;
  const activeStep = finished ? steps.length : steps.findIndex((item) => item.dataset.step === shownStep);
  steps.forEach((item, index) => {
    item.textContent = ui.steps[index];
    if (index === activeStep) item.setAttribute('aria-current', 'step');
    else item.removeAttribute('aria-current');
    item.classList.toggle('done', index < activeStep);
  });
  steps[0].parentElement.setAttribute('aria-label', ui.progress);
  mic.classList.toggle('recording', recording);
  mic.setAttribute('aria-label', recording ? ui.stop : ui.tap);
  mic.setAttribute('aria-pressed', String(recording));
  mic.disabled = busy;
  mic.hidden = finished || takingPhoto || draft.sample;
  element('stage-title').hidden = finished;
  element('stage-title').textContent = micLabel;
  element('stage-title').lang = locale;
  element('instruction').hidden = Boolean(instruction || draft.language) || finished;
  element('repeat').hidden = finished || !instruction || !(draft.language || replyLanguage);
  element('repeat').textContent = copy.repeat;
  element('repeat').disabled = busy || (recording && stage !== 'review');
  element('entry-options').hidden = finished;
  element('sample').hidden = stage !== 'describe';
  element('sample').disabled = recording || busy;
  element('toggle-text').disabled = recording || busy;
  element('toggle-text').hidden = stage === 'review' || takingPhoto;
  element('text-send').disabled = recording || busy;
  if (finished) showTextEntry(false);

  camera.hidden = !takingPhoto;
  camera.lang = locale;
  element('camera-title').textContent = copy.camera;
  element('shutter').textContent = copy.camera;
  element('shutter').disabled = !stream || !video.videoWidth || recording || busy;
  element('photo-label').textContent = copy.pick;
  photoInput.disabled = recording || busy;
  element('sample-photo').hidden = !draft.sample;
  element('sample-photo').disabled = busy;
  element('retry-save').hidden = !draft.photo || finished;
  element('retry-save').disabled = busy;
  element('discard-draft').textContent = copy.newReport;
  element('discard-draft').hidden = stage !== 'review' && !takingPhoto;
  element('discard-draft').disabled = busy || recording;
  element('completion').hidden = !finished;
  element('completion').lang = locale;
  element('complete-title').textContent = copy.saved;
  element('new-report').textContent = copy.newReport;

  element('category-value').textContent = categoryName(draft.category, locale);
  element('description-value').textContent = draft.description || '—';
  element('location-value').textContent = draft.location || '—';
  for (const id of ['category-value', 'description-value', 'location-value']) {
    element(id).lang = locale;
  }
  element('gps-value').textContent = draft.gps
    ? draft.gps.latitude.toFixed(5) + ', ' + draft.gps.longitude.toFixed(5) + ' (±' + Math.ceil(draft.gps.accuracyMeters) + ' m)'
    : draft.gpsPending ? ui.gpsWorking : draft.gpsAttempted ? ui.gpsMissing : '—';
  element('gps-value').title = draft.gps ? ui.accuracy + ' ±' + Math.ceil(draft.gps.accuracyMeters) + ' m' : '';
  element('photo-value').textContent = draft.photo ? ui.attached : '—';
  const heard = element('heard-transcript');
  const reviewAddress = stage === 'review' || takingPhoto;
  heard.textContent = reviewAddress ? draft.location : draft.description;
  heard.hidden = finished || !heard.textContent || !textForm.hidden;
  element('approve-location').textContent = addressReview[locale].approve;
  element('approve-location').hidden = stage !== 'review';
  element('edit-description').hidden = finished || draft.sample || !draft.description || stage === 'describe';
  element('edit-location').hidden = !reviewAddress || draft.sample || !draft.location;
  element('retry-gps').hidden = !reviewAddress || draft.sample || Boolean(draft.gpsPending || (draft.gps && draft.gps.accuracyMeters <= 50));
  for (const id of ['approve-location', 'edit-description', 'edit-location', 'retry-gps']) {
    element(id).disabled = busy || Boolean(draft.createdAt);
  }
}

function showTextEntry(show) {
  textForm.hidden = !show;
  element('toggle-text').setAttribute('aria-expanded', String(show));
  if (show) textInput.focus();
  if (!element('heard-transcript').hidden && show) element('heard-transcript').hidden = true;
}

async function say(text, listen = false, language = draft.language) {
  const ticket = ++promptNumber;
  instruction = text;
  replyLanguage = language;
  render();
  if (!language) return;
  const spoken = await voice.speak(text, language);
  if (spoken && listen && ticket === promptNumber && !recording && !busy && textForm.hidden) {
    await new Promise((resolve) => setTimeout(resolve, 300));
    if (ticket === promptNumber && textForm.hidden) await beginRecording(true);
  }
}

async function retryRecording(candidate) {
  const locale = draft.language || (languages[candidate] ? candidate : null)
    || preferredLanguage;
  mic.classList.add('retry');
  status('');
  await say(words[locale].retry, false, locale);
}

async function beginRecording(autoStop = false) {
  if (busy || stage === 'complete' || stage === 'camera' || draft.sample) return;
  if (recording) {
    recordingControls?.stop();
    return;
  }
  ++promptNumber;
  voice.stop();
  mic.classList.remove('retry');
  busy = true;
  status(currentWords().listening);
  render();
  try {
    recordingControls = await recordSpeech({
      autoStop,
      confirmation: stage === 'review',
      context: voice.context,
      onStop: (audio) => void receiveRecording(audio),
    });
    recording = true;
    status(currentWords().listening);
  } catch {
    deviceProblem('mic');
    showTextEntry(true);
  } finally {
    busy = false;
    render();
  }
}

async function receiveRecording(audio) {
  recording = false;
  recordingControls = null;
  busy = true;
  status(currentWords().processing);
  render();
  let result;
  const recordingStage = stage;
  const recordingDraft = draft;
  try {
    result = await recognizeSpeech(audio, draft.language, recordingStage === 'review' ? 'confirmation' : recordingStage);
  } catch (error) {
    if (error.message === 'voice_unavailable') {
      status(interfaceText[screenLanguage()].voiceError, true);
      showTextEntry(true);
    }
  } finally {
    busy = false;
    render();
  }
  if (recordingDraft !== draft || recordingStage !== stage) return;

  if (!result) {
    if (textForm.hidden) await retryRecording();
    return;
  }
  if (!result.text || (!draft.language && !languages[result.language])) {
    await retryRecording(result.language);
    return;
  }
  await applyAnswer(result.text, result.language, true);
}

async function applyAnswer(answer, language, spoken = false) {
  const text = answer.trim().slice(0, 400);
  if (!text) return;
  const locale = draft.language || (languages[language] ? language : guessTypedLanguage(text));
  status('');
  if (stage === 'review') {
    if (confirmsAddress(text, locale)) await openConfirmedAddress();
    else await say(addressReview[locale].prompt);
    return;
  }
  if (stage === 'describe' || stage === 'category') {
    const category = classifyComplaint(text);
    if (draft.category !== 'pothole' && category && category !== 'pothole') {
      stage = 'category';
      draft.description = text;
      await say(potholePrompts[locale].scope, false, locale);
      return;
    }
    draft.language = preferredLanguage = locale;
    draft.category = 'pothole';
    draft.description = text;
    if (draft.location) {
      await reviewAddress(spoken);
      return;
    }
    stage = 'location';
    await say(currentWords().location, spoken);
    return;
  }
  if (stage !== 'location') return;
  if (isVagueLocation(text) || confirmsAddress(text, locale) || (spoken &&
    [instruction, currentWords().location, draft.description].some((value) => matchesSpokenText(text, value)))) {
    await say(currentWords().precise, spoken);
    return;
  }
  draft.location = text;
  await reviewAddress(spoken);
}

async function reviewAddress(spoken) {
  stage = 'review';
  rememberDraft();
  if (!draft.gpsAttempted) captureGps();
  const review = addressReview[screenLanguage()];
  await say(review.prompt, spoken);
}

async function openConfirmedAddress() {
  if (stage !== 'review' || busy || !draft.location) return;
  const active = draft;
  cancelRecording();
  ++promptNumber;
  voice.stop();
  showTextEntry(false);
  const cameraReady = await enterCamera();
  if (stage !== 'camera' || draft !== active || busy) return;
  await say(cameraReady ? currentWords().photo : deviceMessages[draft.language].camera);
}

function captureGps() {
  const active = draft;
  if (active.sample || active.gpsPending || !active.location || (active.gps && active.gps.accuracyMeters <= 50)) return;
  active.gpsPending = phoneLocation().then((position) => {
    active.gpsPending = null;
    active.gpsAttempted = true;
    if (position && (!active.gps || position.accuracyMeters < active.gps.accuracyMeters)) active.gps = position;
    if (draft === active) {
      rememberDraft();
      render();
    }
  });
  render();
}

async function enterCamera() {
  stage = 'camera';
  render();
  if (draft.sample) return false;
  if (!draft.gpsAttempted) captureGps();
  return showCamera();
}

async function showCamera() {
  if (stream) return true;
  const request = ++cameraRequest;
  try {
    const nextStream = await openCamera();
    if (stage !== 'camera' || request !== cameraRequest) {
      nextStream.getTracks().forEach((track) => track.stop());
      return false;
    }
    stream = nextStream;
    video.srcObject = stream;
    video.hidden = false;
    await video.play();
    return true;
  } catch {
    if (request === cameraRequest) {
      closeCamera();
      deviceProblem('camera', false);
    }
    return false;
  } finally {
    render();
  }
}

function closeCamera() {
  ++cameraRequest;
  stream?.getTracks().forEach((track) => track.stop());
  stream = null;
  video.srcObject = null;
  video.hidden = true;
}

function correctAnswer(field) {
  if (busy || draft.createdAt) return;
  cancelRecording();
  closeCamera();
  draft.photo = null;
  stage = field;
  status('');
  const ui = interfaceText[screenLanguage()];
  textInput.value = field === 'describe' ? draft.description : draft.location;
  showTextEntry(true);
  void voice.unlock().catch(() => {});
  void say(field === 'describe' ? ui.editDescription : ui.editLocation, false, screenLanguage());
}

function cancelRecording() {
  recordingControls?.cancel();
  recordingControls = null;
  recording = false;
}

async function takeImage(source, width, height) {
  if (busy || recording || stage !== 'camera') return;
  busy = true;
  render();
  try {
    draft.photo = await checkPhoto(source, width, height);
  } catch {
    draft.photo = null;
  } finally {
    busy = false;
  }
  if (!draft.photo) {
    status(currentWords().retake, true);
    await say(currentWords().retake);
    return;
  }
  await persistDraft();
}

async function persistDraft() {
  if (!draft.photo || busy || stage !== 'camera') return;
  busy = true;
  status(potholePrompts[draft.language].checking);
  render();
  await draft.gpsPending;
  if (!draft.createdAt) {
    draft.createdAt = new Date().toISOString();
    draft.uploadGps = draft.gps;
  }
  const { gpsPending, uploadGps, ...report } = draft;
  report.gps = uploadGps;
  try {
    if (report.sample) {
      await saveReport(report);
    } else {
      await uploadReport(report);
      await saveReport(report).catch(() => {});
    }
  } catch (error) {
    busy = false;
    const prompts = potholePrompts[report.language];
    const correction = {
      photo_mismatch: prompts.mismatch,
      photo_uncertain: prompts.uncertain,
      photo_check_unavailable: prompts.unavailable,
      invalid_photo: currentWords().retake,
    }[error.message];
    if (correction) {
      if (error.message !== 'photo_check_unavailable') {
        draft.photo = null;
        draft.createdAt = null;
      }
      status(correction, true);
      await say(correction);
    } else {
      deviceProblem('save');
    }
    render();
    return;
  }
  stage = 'complete';
  busy = false;
  if (!report.sample) clearDraft();
  closeCamera();
  element('saved-id').textContent = interfaceText[report.language].id + ' ' + report.id.slice(0, 8).toUpperCase();
  status('');
  void say(currentWords().saved);
  void updateCount();
  element('new-report').focus();
}

async function uploadReport(report) {
  const bytes = new Uint8Array(await report.photo.arrayBuffer());
  let binary = '';
  for (let offset = 0; offset < bytes.length; offset += 8192) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  }
  const response = await fetch('/api/reports', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      id: report.id,
      category: report.category,
      description: report.description,
      language: report.language,
      landmark: report.location,
      gps: report.gps,
      reportedAt: report.createdAt,
      photo: btoa(binary),
    }),
    signal: AbortSignal.timeout(45_000),
  });
  const result = await response.json();
  if (!response.ok || result.id !== report.id) throw new Error(result.error || 'save_failed');
}

async function readPhoto(file) {
  const bitmap = await createImageBitmap(file);
  try {
    await takeImage(bitmap, bitmap.width, bitmap.height);
  } finally {
    bitmap.close();
  }
}

function runSample() {
  void voice.unlock().catch(() => {});
  draft.language = 'en';
  draft.category = 'pothole';
  draft.description = 'A water-filled pothole in the left lane.';
  draft.location = 'Just past the bus stop at Gandhi Market.';
  draft.sample = true;
  showTextEntry(false);
  void enterCamera();
  void say('The sample report is ready. Use the demo image to finish it.');
}

function sampleImage() {
  const canvas = document.createElement('canvas');
  canvas.width = 640;
  canvas.height = 400;
  const painter = canvas.getContext('2d');
  painter.fillStyle = '#768078';
  painter.fillRect(0, 0, 640, 400);
  for (let x = 8; x < 640; x += 12) {
    painter.fillStyle = x % 5 ? '#849089' : '#4d554e';
    for (let y = 5; y < 400; y += 14) painter.fillRect(x, y, 3, 3);
  }
  painter.fillStyle = '#2b4b52';
  painter.beginPath();
  painter.ellipse(310, 215, 149, 57, -.1, 0, 2 * Math.PI);
  painter.fill();
  painter.fillStyle = 'white';
  painter.font = '25px system-ui';
  painter.fillText('DEMO IMAGE', 23, 50);
  return canvas;
}

async function updateCount() {
  try {
    const reports = await listReports();
    element('report-count').textContent = reports.length ? String(reports.length) : '';
  } catch {
    element('report-count').textContent = '';
  }
}

async function showReports() {
  const locale = screenLanguage();
  const ui = interfaceText[locale];
  const ticket = ++listRequest;
  const list = element('reports-list');
  try {
    const reports = await listReports();
    if (ticket !== listRequest) return;
    for (const url of urls) URL.revokeObjectURL(url);
    urls.clear();
    list.textContent = '';
    for (const report of reports) {
      if (filter.value && report.category !== filter.value) continue;
      const card = document.createElement('article');
      card.className = 'report';
      const title = document.createElement('h3');
      title.textContent = categoryName(report.category, locale);
      const location = document.createElement('p');
      location.textContent = report.location;
      const description = document.createElement('p');
      description.textContent = report.description;
      location.lang = description.lang = report.language;
      const metadata = document.createElement('small');
      metadata.textContent = new Date(report.createdAt).toLocaleString(languages[locale].locale) + (report.sample ? ' · ' + ui.sampleTag : '');
      card.append(title, location, description, metadata);
      if (report.gps) {
        const coordinates = document.createElement('p');
        coordinates.textContent = ui.gps + ' ' + report.gps.latitude.toFixed(5)
          + ', ' + report.gps.longitude.toFixed(5);
        card.append(coordinates);
      }
      if (report.photo) {
        const photo = document.createElement('img');
        photo.src = URL.createObjectURL(report.photo);
        urls.add(photo.src);
        photo.alt = report.sample ? ui.demoImage : ui.photo;
        card.append(photo);
      }
      list.append(card);
    }
    if (!list.children.length) list.textContent = ui.empty;
  } catch {
    if (ticket === listRequest) list.textContent = ui.listError;
  }
}

mic.addEventListener('click', () => {
  if (recording) {
    recordingControls?.stop();
    return;
  }
  void voice.unlock().catch(() => {});
  void beginRecording(true);
});
element('repeat').addEventListener('click', () => {
  void voice.unlock().catch(() => {});
  if (stage === 'review') {
    cancelRecording();
    const readback = currentWords().locationLabel + '. ' + draft.location.slice(0, 150);
    void say(readback, true);
    return;
  }
  void say(instruction, stage === 'location' || stage === 'review', draft.language || replyLanguage);
});
element('toggle-text').addEventListener('click', () => {
  showTextEntry(textForm.hidden);
  render();
});
textForm.addEventListener('submit', (event) => {
  event.preventDefault();
  if (busy || recording) return;
  void voice.unlock().catch(() => {});
  const text = textInput.value;
  textInput.value = '';
  showTextEntry(false);
  void applyAnswer(text, guessTypedLanguage(text));
});
element('shutter').addEventListener('click', () => {
  if (video.videoWidth) void takeImage(video, video.videoWidth, video.videoHeight);
});
video.addEventListener('loadedmetadata', render);
photoInput.addEventListener('change', () => {
  const file = photoInput.files[0];
  photoInput.value = '';
  if (!file) return;
  void voice.unlock().catch(() => {});
  void readPhoto(file).catch(() => deviceProblem('image'));
});
element('sample').addEventListener('click', runSample);
element('sample-photo').addEventListener('click', () => {
  const canvas = sampleImage();
  void takeImage(canvas, canvas.width, canvas.height);
});
element('retry-save').addEventListener('click', () => void persistDraft());
element('edit-description').addEventListener('click', () => correctAnswer('describe'));
element('edit-location').addEventListener('click', () => correctAnswer('location'));
element('approve-location').addEventListener('click', () => {
  void voice.unlock().catch(() => {});
  void openConfirmedAddress();
});
element('retry-gps').addEventListener('click', captureGps);
function startNewReport() {
  ++promptNumber;
  cancelRecording();
  voice.stop();
  closeCamera();
  clearDraft();
  draft = newDraft();
  stage = 'describe';
  instruction = '';
  replyLanguage = null;
  textInput.value = '';
  showTextEntry(false);
  mic.classList.remove('retry');
  status('');
  render();
  mic.focus();
}
element('new-report').addEventListener('click', startNewReport);
element('discard-draft').addEventListener('click', startNewReport);
filter.add(new Option(categories.pothole.labels.en, 'pothole'));
filter.addEventListener('change', () => void showReports());
element('open-reports').addEventListener('click', () => {
  reportDialog.showModal();
  void showReports();
});
recoverDraft();
render();
void updateCount();
