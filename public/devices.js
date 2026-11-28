import { languages } from './language.js';

export class VoicePlayer {
  context = null;
  source = null;
  mediaUrl = null;
  finishMedia = null;
  generation = 0;
  cache = new Map();

  constructor(player) {
    this.player = player;
  }

  async unlock() {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    this.context ??= new Context();
    if (this.context.state === 'suspended') await this.context.resume();
  }

  stop() {
    this.generation += 1;
    if (this.source) {
      this.source.stop();
      this.source = null;
    }
    this.finishMedia?.(false);
    if (this.mediaUrl) {
      this.player.pause();
      this.player.hidden = true;
      this.player.removeAttribute('src');
      URL.revokeObjectURL(this.mediaUrl);
      this.mediaUrl = null;
    }
    window.speechSynthesis?.cancel();
  }

  async speak(text, language) {
    this.stop();
    const generation = this.generation;
    let audio;
    try {
      const key = language + '|' + text;
      audio = this.cache.get(key);
      if (!audio) {
        const response = await fetch('/api/speak', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, language }),
          signal: AbortSignal.timeout(20_000),
        });
        if (!response.ok) throw new Error('Speech service unavailable');
        audio = await response.blob();
        if (this.cache.size >= 24) this.cache.delete(this.cache.keys().next().value);
        this.cache.set(key, audio);
      }
    } catch {
      if (generation !== this.generation) return false;
      return this.speakInstalledVoice(text, language, generation);
    }
    if (generation !== this.generation) return false;
    if (this.context?.state === 'running') {
      try {
        const buffer = await this.context.decodeAudioData(await audio.arrayBuffer());
        if (generation !== this.generation) return false;
        const source = this.context.createBufferSource();
        source.buffer = buffer;
        source.connect(this.context.destination);
        source.start();
        this.source = source;
        const played = await new Promise((resolve) => {
          const timeout = setTimeout(() => {
            source.onended = null;
            if (this.source === source) {
              this.source = null;
              source.stop();
            }
            resolve(false);
          }, (buffer.duration + 4) * 1000);
          source.onended = () => {
            clearTimeout(timeout);
            if (this.source === source) this.source = null;
            resolve(generation === this.generation);
          };
        });
        if (played || generation !== this.generation) return played;
      } catch {
        if (generation !== this.generation) return false;
      }
    }
    return this.playMedia(audio, generation);
  }

  playMedia(audio, generation) {
    const player = this.player;
    this.mediaUrl = URL.createObjectURL(audio);
    player.src = this.mediaUrl;
    return new Promise((resolve) => {
      const finish = (played) => {
        if (this.finishMedia !== finish) return;
        this.finishMedia = null;
        clearTimeout(timer);
        player.onended = null;
        player.onerror = null;
        resolve(played && generation === this.generation);
      };
      const timer = setTimeout(() => {
        player.hidden = false;
        finish(false);
      }, 45_000);
      this.finishMedia = finish;
      player.onended = () => finish(true);
      player.onerror = () => finish(false);
      player.play().catch(() => {
        if (generation === this.generation) player.hidden = false;
        finish(false);
      });
    });
  }

  speakInstalledVoice(text, language, generation) {
    const synthesis = window.speechSynthesis;
    const voice = synthesis?.getVoices().find((candidate) =>
      candidate.localService && candidate.lang.split('-')[0].toLowerCase() === language);
    if (!voice || !window.SpeechSynthesisUtterance) return false;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = languages[language].locale;
    utterance.voice = voice;
    utterance.rate = 0.9;
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        if (generation === this.generation) synthesis.cancel();
        resolve(false);
      }, 35_000);
      utterance.onend = () => {
        clearTimeout(timer);
        resolve(generation === this.generation);
      };
      utterance.onerror = () => {
        clearTimeout(timer);
        resolve(false);
      };
      synthesis.speak(utterance);
    });
  }
}

export async function recordSpeech({ context, autoStop, confirmation = false, onStop }) {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    throw new Error('Microphone recording is unavailable');
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  let recorder;
  try {
    recorder = new MediaRecorder(stream);
  } catch (error) {
    stream.getTracks().forEach((track) => track.stop());
    throw error;
  }
  const chunks = [];
  let source;
  let monitor;
  let timer;
  let discarded = false;
  const stop = () => {
    if (recorder.state === 'recording') recorder.stop();
  };
  recorder.ondataavailable = ({ data }) => {
    if (data.size > 0) chunks.push(data);
  };
  recorder.onstop = () => {
    clearTimeout(timer);
    clearInterval(monitor);
    source?.disconnect();
    stream.getTracks().forEach((track) => track.stop());
    if (!discarded) onStop(new Blob(chunks, { type: recorder.mimeType }));
  };
  try {
    recorder.start();
  } catch (error) {
    stream.getTracks().forEach((track) => track.stop());
    throw error;
  }

  if (autoStop && context && context.state !== 'closed') {
    const analyser = context.createAnalyser();
    const samples = new Float32Array(analyser.fftSize);
    source = context.createMediaStreamSource(stream);
    source.connect(analyser);
    const started = performance.now();
    let lastSpeech = null;
    let activeFrames = 0;
    monitor = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const level = Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length);
      const now = performance.now();
      activeFrames = level > .007 ? activeFrames + 1 : 0;
      if (activeFrames >= 2) lastSpeech = now;
      if (lastSpeech && now - lastSpeech > (confirmation ? 650 : 1700)) stop();
      else if (!lastSpeech && now - started > (confirmation ? 7_000 : 12_000)) stop();
    }, 100);
  }
  timer = setTimeout(stop, confirmation ? 8_000 : 20_000);
  return { stop, cancel() { discarded = true; stop(); } };
}

export async function recognizeSpeech(blob, language, phase) {
  const headers = { 'Content-Type': blob.type || 'application/octet-stream' };
  if (language) headers['X-RoadReport-Language'] = language;
  if (phase === 'confirmation') headers['X-RoadReport-Phase'] = 'confirmation';
  const response = await fetch('/api/transcribe', {
    method: 'POST',
    headers,
    body: blob,
    signal: AbortSignal.timeout(45_000),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

export function phoneLocation() {
  if (!navigator.geolocation) return Promise.resolve(null);
  return new Promise((resolve) => {
    const geolocation = navigator.geolocation;
    let watch;
    let best = null;
    let finished = false;
    const timer = setTimeout(finish, 15_000);

    function finish() {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      if (watch !== undefined) geolocation.clearWatch(watch);
      resolve(best);
    }

    function update({ coords }) {
      if (finished || !Number.isFinite(coords.accuracy) || coords.accuracy < 0 || coords.accuracy > 100_000) return;
      if (best && best.accuracyMeters <= coords.accuracy) return;
      best = {
        latitude: coords.latitude,
        longitude: coords.longitude,
        accuracyMeters: coords.accuracy,
      };
      if (coords.accuracy <= 50) finish();
    }

    try {
      const onError = (error) => { if (error.code === 1) finish(); };
      geolocation.getCurrentPosition(update, onError, { timeout: 8_000, maximumAge: 5000 });
      if (finished) return;
      watch = geolocation.watchPosition(update, onError, { enableHighAccuracy: true, timeout: 13_000, maximumAge: 0 });
      if (finished) geolocation.clearWatch(watch);
    } catch {
      finish();
    }
  });
}

export function openCamera() {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera unavailable');
  return navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: 'environment' } },
    audio: false,
  });
}

export function checkPhoto(source, width, height) {
  if (Math.min(width, height) < 96) return null;
  const canvas = document.createElement('canvas');
  const ratio = Math.min(1, 1280 / Math.max(width, height));
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const drawing = canvas.getContext('2d');
  drawing.drawImage(source, 0, 0, canvas.width, canvas.height);

  const sample = document.createElement('canvas');
  sample.width = 128;
  sample.height = 96;
  const context = sample.getContext('2d', { willReadFrequently: true });
  context.drawImage(canvas, 0, 0, sample.width, sample.height);
  const pixels = context.getImageData(0, 0, sample.width, sample.height).data;
  const luminance = new Float32Array(sample.width * sample.height);
  for (let index = 0; index < luminance.length; index += 1) {
    luminance[index] = pixels[4 * index] * .2126 + pixels[4 * index + 1] * .7152 + pixels[4 * index + 2] * .0722;
  }
  const brightness = luminance.reduce((sum, value) => sum + value, 0) / luminance.length;
  const contrast = luminance.reduce((sum, value) => sum + (value - brightness) ** 2, 0) / luminance.length;
  let edges = 0;
  for (let y = 1; y < sample.height - 1; y += 1) {
    for (let x = 1; x < sample.width - 1; x += 1) {
      const index = y * sample.width + x;
      const delta = 4 * luminance[index] - luminance[index - 1] - luminance[index + 1]
        - luminance[index - sample.width] - luminance[index + sample.width];
      edges += delta ** 2;
    }
  }
  const sharpness = edges / ((sample.width - 2) * (sample.height - 2));
  if (brightness < 18 || brightness > 248 || contrast < 60 || sharpness < 3) return null;
  return new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .82));
}
