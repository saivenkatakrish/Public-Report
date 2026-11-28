FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_XET=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends espeak-ng libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
ARG SPEECH_MODEL=small
RUN python -c "from faster_whisper.utils import download_model; download_model('${SPEECH_MODEL}', output_dir='/opt/roadreport-model')"
RUN python -c "from faster_whisper.utils import download_model; download_model('ukta-app/whisper-telugu-ct2', output_dir='/opt/roadreport-telugu')"
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('polvallverdu/voxlingua107-onnx', local_dir='/opt/roadreport-lid', allow_patterns=['voxlingua107.onnx','lang_map.json'])"
COPY fetch_photo_model.py .
RUN python fetch_photo_model.py /opt/public-report-photo
COPY speech.py fetch_voices.py ./
COPY android/app/src/main/assets/report-language.json /tmp/report-language.json
RUN python fetch_voices.py /opt/public-report-voice --prompts /tmp/report-language.json

ENV ROADREPORT_MODEL=/opt/roadreport-model \
    ROADREPORT_TELUGU_MODEL=/opt/roadreport-telugu \
    ROADREPORT_LANGUAGE_MODEL=/opt/roadreport-lid \
    PUBLIC_REPORT_PHOTO_MODEL=/opt/public-report-photo \
    PUBLIC_REPORT_NEURAL_VOICES=/opt/public-report-voice \
    ROADREPORT_HOST=0.0.0.0 \
    HF_HUB_OFFLINE=1
COPY server.py speech_models.py reports.py firebase_reports.py photo_check.py ./
COPY public public
RUN mkdir /data && chown 65534:65534 /data
ENV PUBLIC_REPORT_DB=/data/reports.sqlite3
USER 65534:65534
EXPOSE 8000
CMD ["python", "server.py"]
