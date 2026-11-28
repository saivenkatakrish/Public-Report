const status = document.querySelector('#status');
const reports = document.querySelector('#reports');
const refresh = document.querySelector('#refresh');
let current = [];

function element(tag, text, className) {
  const child = document.createElement(tag);
  if (text) child.textContent = text;
  if (className) child.className = className;
  return child;
}

function render() {
  status.textContent = current.length ? `${current.length} ${current.length === 1 ? 'report' : 'reports'}` : 'No reports in this view.';
  reports.replaceChildren(...current.map((report) => {
    const article = element('article');
    const details = element('div');
    const date = new Date(report.reportedAt).toLocaleString();
    details.append(
      element('p', `Pothole · ${report.status} · ${report.id.slice(0, 8).toUpperCase()}`, 'metadata'),
      element('h2', report.landmark),
      element('p', report.description),
      element('p', date, 'metadata'),
    );
    if (report.gps) {
      const { latitude, longitude, accuracyMeters } = report.gps;
      details.append(element('p', `Phone GPS ${latitude.toFixed(5)}, ${longitude.toFixed(5)} · ±${Math.round(accuracyMeters)} m`, 'metadata'));
    }
    const photo = element('img');
    photo.loading = 'lazy';
    photo.alt = 'Photo attached to this report';
    photo.src = '/api/reports/' + encodeURIComponent(report.id) + '/photo';
    article.append(details, photo);
    return article;
  }));
}

async function load() {
  refresh.disabled = true;
  status.textContent = 'Loading reports…';
  try {
    const response = await fetch('/api/reports');
    if (response.status === 403) {
      reports.replaceChildren();
      status.textContent = 'Open the staff queue on the computer running Public Report.';
      return;
    }
    if (!response.ok) throw new Error('Report list unavailable');
    const data = await response.json();
    current = data.reports;
    render();
  } catch {
    status.textContent = 'Could not refresh the report list. Try again.';
  } finally {
    refresh.disabled = false;
  }
}

refresh.addEventListener('click', load);
load();
