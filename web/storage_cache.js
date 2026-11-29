/**
 * Bounded client caches for artwork metadata references (not audio).
 * Limits: artwork ≤ 10 MB, metadata ≤ 2 MB (approximate UTF-16/byte estimates).
 */
(function (global) {
  'use strict';

  const DB_NAME = 'jamsync-cache';
  const DB_VERSION = 1;
  const ART_STORE = 'artwork';
  const META_STORE = 'metadata';
  const ART_MAX = 10 * 1024 * 1024;
  const META_MAX = 2 * 1024 * 1024;

  let dbPromise;

  function openDb() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(ART_STORE)) {
          db.createObjectStore(ART_STORE, { keyPath: 'id' }).createIndex('at', 'at');
        }
        if (!db.objectStoreNames.contains(META_STORE)) {
          db.createObjectStore(META_STORE, { keyPath: 'id' }).createIndex('at', 'at');
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    }).catch((err) => {
      dbPromise = null;
      throw err;
    });
    return dbPromise;
  }

  function txDone(tx) {
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error || new Error('aborted'));
    });
  }

  async function allRecords(storeName) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, 'readonly');
      const req = tx.objectStore(storeName).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  }

  function estimateBytes(record) {
    if (record.blob && typeof record.blob.size === 'number') return record.blob.size;
    try {
      return new Blob([JSON.stringify(record)]).size;
    } catch {
      return JSON.stringify(record).length * 2;
    }
  }

  async function storeTotal(storeName) {
    const rows = await allRecords(storeName);
    return rows.reduce((sum, row) => sum + estimateBytes(row), 0);
  }

  async function evictLru(storeName, maxBytes) {
    let total = await storeTotal(storeName);
    if (total <= maxBytes) return total;
    const rows = (await allRecords(storeName)).sort((a, b) => (a.at || 0) - (b.at || 0));
    const db = await openDb();
    for (const row of rows) {
      if (total <= maxBytes) break;
      const tx = db.transaction(storeName, 'readwrite');
      tx.objectStore(storeName).delete(row.id);
      await txDone(tx);
      total -= estimateBytes(row);
    }
    return total;
  }

  async function putArtwork(id, blob) {
    if (!id || !blob || blob.size > ART_MAX) return false;
    const db = await openDb();
    const tx = db.transaction(ART_STORE, 'readwrite');
    tx.objectStore(ART_STORE).put({ id, blob, at: Date.now(), size: blob.size });
    await txDone(tx);
    await evictLru(ART_STORE, ART_MAX);
    return true;
  }

  async function getArtwork(id) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(ART_STORE, 'readwrite');
      const store = tx.objectStore(ART_STORE);
      const req = store.get(id);
      req.onsuccess = () => {
        const row = req.result;
        if (!row) return resolve(null);
        row.at = Date.now();
        store.put(row);
        resolve(row.blob);
      };
      req.onerror = () => reject(req.error);
    });
  }

  async function putMetadata(id, payload) {
    const record = { id, payload, at: Date.now() };
    if (estimateBytes(record) > META_MAX) return false;
    const db = await openDb();
    const tx = db.transaction(META_STORE, 'readwrite');
    tx.objectStore(META_STORE).put(record);
    await txDone(tx);
    await evictLru(META_STORE, META_MAX);
    return true;
  }

  async function clearAll() {
    const db = await openDb();
    for (const name of [ART_STORE, META_STORE]) {
      const tx = db.transaction(name, 'readwrite');
      tx.objectStore(name).clear();
      await txDone(tx);
    }
  }

  async function usageSummary() {
    let art = 0;
    let meta = 0;
    try {
      art = await storeTotal(ART_STORE);
      meta = await storeTotal(META_STORE);
    } catch {
      /* Storage may be unavailable. */
    }
    let quota = null;
    let usage = null;
    try {
      if (navigator.storage?.estimate) {
        const est = await navigator.storage.estimate();
        quota = est.quota || null;
        usage = est.usage || null;
      }
    } catch { /* ignore */ }
    return { artworkBytes: art, metadataBytes: meta, usage, quota, artMax: ART_MAX, metaMax: META_MAX };
  }

  function formatBytes(n) {
    if (n == null || !Number.isFinite(n)) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / (1024 * 1024)).toFixed(2) + ' MB';
  }

  global.JamSyncStorage = {
    putArtwork,
    getArtwork,
    putMetadata,
    clearAll,
    usageSummary,
    formatBytes,
    ART_MAX,
    META_MAX,
  };
})(typeof window !== 'undefined' ? window : globalThis);
