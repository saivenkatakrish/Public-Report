let ready;

function database() {
  ready ??= new Promise((resolve, reject) => {
    const request = indexedDB.open('public-report-round2', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('reports', { keyPath: 'id' });
    request.onerror = () => reject(request.error);
    request.onsuccess = () => resolve(request.result);
  });
  return ready;
}

export async function saveReport(report) {
  const db = await database();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('reports', 'readwrite');
    transaction.objectStore('reports').put(report);
    transaction.oncomplete = resolve;
    transaction.onabort = () => reject(transaction.error);
  });
}

export async function listReports() {
  const db = await database();
  return new Promise((resolve, reject) => {
    const request = db.transaction('reports').objectStore('reports').getAll();
    request.onsuccess = () => resolve(request.result.sort((a, b) => b.createdAt.localeCompare(a.createdAt)));
    request.onerror = () => reject(request.error);
  });
}
