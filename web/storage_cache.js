/**
 * Bounded client caches: artwork, track metadata/stream URLs, and saved playlists.
 * Artwork ≤ 10 MB, metadata ≤ 4 MB, playlists ≤ 3 MB (approx.).
 * Does not store copyrighted audio blobs — only metadata + HTTPS stream URLs.
 */
(function (global) {
  'use strict';

  const DB_NAME = 'jamsync-cache';
  const DB_VERSION = 2;
  const ART_STORE = 'artwork';
  const META_STORE = 'metadata';
  const PLAYLIST_STORE = 'playlists';
  const ART_MAX = 10 * 1024 * 1024;
  const META_MAX = 4 * 1024 * 1024;
  const PLAYLIST_MAX = 3 * 1024 * 1024;
  const STREAM_TTL_MS = 6 * 60 * 60 * 1000; // 6h CDN URL freshness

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
        if (!db.objectStoreNames.contains(PLAYLIST_STORE)) {
          db.createObjectStore(PLAYLIST_STORE, { keyPath: 'id' }).createIndex('at', 'at');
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

  async function getMetadata(id) {
    if (!id) return null;
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(META_STORE, 'readwrite');
      const store = tx.objectStore(META_STORE);
      const req = store.get(id);
      req.onsuccess = () => {
        const row = req.result;
        if (!row) return resolve(null);
        row.at = Date.now();
        store.put(row);
        resolve(row.payload);
      };
      req.onerror = () => reject(req.error);
    });
  }

  async function putTrackCache(track) {
    if (!track?.id) return false;
    const payload = {
      kind: 'track',
      track: {
        id: track.id,
        source: track.source,
        title: track.title,
        artist: track.artist,
        duration: track.duration || 0,
        thumbnail: track.thumbnail || null,
        video_id: track.video_id || null,
        audio_url: track.audio_url || null,
      },
      streamUrl: track.audio_url || null,
      streamExpires: track.audio_url ? Date.now() + STREAM_TTL_MS : 0,
    };
    return putMetadata('track:' + track.id, payload);
  }

  async function getTrackCache(id) {
    const payload = await getMetadata('track:' + id);
    if (!payload || payload.kind !== 'track') return null;
    return payload;
  }

  async function putStreamUrl(id, url, ttlMs) {
    if (!id || !url) return false;
    const existing = (await getTrackCache(id)) || { kind: 'track', track: { id } };
    existing.streamUrl = url;
    existing.streamExpires = Date.now() + (ttlMs || STREAM_TTL_MS);
    if (existing.track) existing.track.audio_url = url;
    return putMetadata('track:' + id, existing);
  }

  async function getStreamUrl(id) {
    const payload = await getTrackCache(id);
    if (!payload?.streamUrl) return null;
    if (payload.streamExpires && payload.streamExpires < Date.now()) return null;
    return payload.streamUrl;
  }

  async function putPlaylist(playlist) {
    if (!playlist?.id) return false;
    const record = {
      id: playlist.id,
      name: String(playlist.name || 'Playlist').slice(0, 80),
      source: playlist.source || 'manual',
      externalId: playlist.externalId || null,
      tracks: (playlist.tracks || []).slice(0, 80),
      at: Date.now(),
      updatedAt: playlist.updatedAt || Date.now(),
    };
    if (estimateBytes(record) > PLAYLIST_MAX) {
      record.tracks = record.tracks.slice(0, 40);
    }
    const db = await openDb();
    const tx = db.transaction(PLAYLIST_STORE, 'readwrite');
    tx.objectStore(PLAYLIST_STORE).put(record);
    await txDone(tx);
    await evictLru(PLAYLIST_STORE, PLAYLIST_MAX);
    return true;
  }

  async function listPlaylists() {
    const rows = await allRecords(PLAYLIST_STORE);
    return rows
      .sort((a, b) => (b.updatedAt || b.at || 0) - (a.updatedAt || a.at || 0))
      .map((row) => ({
        id: row.id,
        name: row.name,
        source: row.source,
        externalId: row.externalId,
        updatedAt: row.updatedAt || row.at,
        tracks: row.tracks || [],
      }));
  }

  async function deletePlaylist(id) {
    if (!id) return;
    const db = await openDb();
    const tx = db.transaction(PLAYLIST_STORE, 'readwrite');
    tx.objectStore(PLAYLIST_STORE).delete(id);
    await txDone(tx);
  }

  async function clearAll(options = {}) {
    const keepPlaylists = options.keepPlaylists !== false;
    const db = await openDb();
    const stores = keepPlaylists ? [ART_STORE, META_STORE] : [ART_STORE, META_STORE, PLAYLIST_STORE];
    for (const name of stores) {
      if (!db.objectStoreNames.contains(name)) continue;
      const tx = db.transaction(name, 'readwrite');
      tx.objectStore(name).clear();
      await txDone(tx);
    }
  }

  async function usageSummary() {
    let art = 0;
    let meta = 0;
    let playlists = 0;
    try {
      art = await storeTotal(ART_STORE);
      meta = await storeTotal(META_STORE);
      if ((await openDb()).objectStoreNames.contains(PLAYLIST_STORE)) {
        playlists = await storeTotal(PLAYLIST_STORE);
      }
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
    return {
      artworkBytes: art,
      metadataBytes: meta,
      playlistBytes: playlists,
      usage,
      quota,
      artMax: ART_MAX,
      metaMax: META_MAX,
      playlistMax: PLAYLIST_MAX,
    };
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
    getMetadata,
    putTrackCache,
    getTrackCache,
    putStreamUrl,
    getStreamUrl,
    putPlaylist,
    listPlaylists,
    deletePlaylist,
    clearAll,
    usageSummary,
    formatBytes,
    ART_MAX,
    META_MAX,
    PLAYLIST_MAX,
    STREAM_TTL_MS,
  };
})(typeof window !== 'undefined' ? window : globalThis);
