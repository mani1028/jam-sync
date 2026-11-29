'use strict';

const localList = document.getElementById('offline-tracks');
const savedList = document.getElementById('saved-tracks');
const fileInput = document.getElementById('local-tracks-input');
const saveTrackButton = document.getElementById('save-track');
const lyricsButton = document.getElementById('open-lyrics');
const lyricsPanel = document.getElementById('lyrics-panel');
const lyricsInput = document.getElementById('lyrics-input');
const lyricsList = document.getElementById('lyrics-lines');
const removeLyricsButton = document.getElementById('remove-lyrics');

let libraryConnection;
let savedTracks = new Map();
let lyricTimes = [];
let activeLyric = -1;
let lyricsRequest = 0;
let importingAudio = false;

function openLibrary() {
    if (!libraryConnection) {
        libraryConnection = new Promise((resolve, reject) => {
            const request = indexedDB.open('jamsync-library', 1);
            request.onupgradeneeded = () => {
                for (const name of ['audio', 'favorites', 'lyrics']) request.result.createObjectStore(name, { keyPath: 'id' });
            };
            request.onsuccess = () => {
                request.result.onversionchange = () => {
                    request.result.close();
                    libraryConnection = null;
                };
                resolve(request.result);
            };
            request.onerror = () => reject(request.error);
        }).catch(error => {
            libraryConnection = null;
            throw error;
        });
    }
    return libraryConnection;
}

async function libraryRequest(store, method, value) {
    const db = await openLibrary();
    const mode = method === 'put' || method === 'delete' ? 'readwrite' : 'readonly';
    return new Promise((resolve, reject) => {
        const transaction = db.transaction(store, mode);
        const request = transaction.objectStore(store)[method](value);
        transaction.oncomplete = () => resolve(request.result);
        transaction.onabort = () => reject(transaction.error || request.error);
    });
}

function setLibraryEmpty(container, message) {
    const row = document.createElement('li');
    row.className = 'empty-state';
    row.textContent = message;
    container.replaceChildren(row);
}

function renderSavedTracks() {
    setLibraryEmpty(savedList, 'Save a track from Now playing to find it here.');
    if (!savedTracks.size) return;
    savedList.replaceChildren();
    for (const track of savedTracks.values()) {
        const row = document.createElement('li');
        row.className = 'playlist-item';
        row.append(trackButton(track, () => {
            if (!navigator.onLine) {
                showToast('Connect to the internet to play saved online tracks.');
                return;
            }
            addSongToPlaylist(track);
            playSong(track);
            /* keep current tab — open full player via the mini bar */
        }), trackAction('fa-times', 'Unsave ' + track.title, () => updateFavorite(track, false)));
        savedList.append(row);
    }
}

async function renderOfflineTracks() {
    const db = await openLibrary();
    // Read display metadata without loading every audio blob into memory.
    const rows = await new Promise((resolve, reject) => {
        const transaction = db.transaction('audio', 'readonly');
        const results = [];
        const request = transaction.objectStore('audio').openCursor();
        request.onsuccess = () => {
            const cursor = request.result;
            if (!cursor) return;
            const { id, title } = cursor.value;
            results.push({ id, title });
            cursor.continue();
        };
        transaction.oncomplete = () => resolve(results);
        transaction.onabort = () => reject(transaction.error);
    });
    if (!rows.length) {
        setLibraryEmpty(localList, 'Import audio files to listen without a connection.');
        return;
    }
    localList.replaceChildren();
    for (const track of rows.reverse()) {
        const row = document.createElement('li');
        row.className = 'playlist-item';
        row.append(trackButton({ ...track, artist: 'On this device' }, async () => {
            try {
                const stored = await libraryRequest('audio', 'get', track.id);
                if (!stored) return renderOfflineTracks();
                if (jamId || jamToggle.disabled) {
                    showToast('Leave the jam room to play a file from this device.');
                    return;
                }
                playLocalTrack(stored);
                /* keep current tab — open full player via the mini bar */
            } catch {
                showToast('Could not open this file.');
            }
        }), trackAction('fa-times', 'Remove ' + track.title, async () => {
            try {
                await new Promise((resolve, reject) => {
                    const transaction = db.transaction(['audio', 'lyrics'], 'readwrite');
                    transaction.objectStore('audio').delete(track.id);
                    transaction.objectStore('lyrics').delete(track.id);
                    transaction.oncomplete = resolve;
                    transaction.onabort = () => reject(transaction.error);
                });
                if (audioPlayer.currentSong?.id === track.id) resetPlayerUI();
                await renderOfflineTracks();
            } catch {
                showToast('Could not remove this file.');
            }
        }));
        localList.append(row);
    }
}

function refreshPlayerExtras() {
    const track = audioPlayer.currentSong;
    lyricsButton.hidden = !track;
    saveTrackButton.hidden = !track || track.source === 'local';
    const saved = !!track && savedTracks.has(track.id);
    saveTrackButton.setAttribute('aria-pressed', String(saved));
    saveTrackButton.querySelector('span').textContent = saved ? 'Saved' : 'Save track';
    saveTrackButton.querySelector('i').className = saved ? 'fa-check' : 'fa-plus';
    if (!lyricsPanel.hidden) renderLyrics();
}

async function updateFavorite(track, save) {
    saveTrackButton.disabled = true;
    try {
        if (save) {
            const record = slimSong(track);
            await libraryRequest('favorites', 'put', record);
            savedTracks.set(record.id, record);
        } else {
            await libraryRequest('favorites', 'delete', track.id);
            savedTracks.delete(track.id);
        }
        renderSavedTracks();
        refreshPlayerExtras();
    } catch {
        showToast('Could not update saved tracks.');
    } finally {
        saveTrackButton.disabled = false;
    }
}

function parseLrc(raw) {
    const offset = Number(raw.match(/^\s*\[offset:([+-]?\d+)\]/im)?.[1] || 0) / 1000;
    const lines = [];
    for (const line of raw.split(/\r?\n/)) {
        const stamps = [...line.matchAll(/\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g)];
        if (!stamps.length) continue;
        const last = stamps.at(-1);
        const text = line.slice(last.index + last[0].length).trim();
        if (!text) continue;
        for (const [, minutes, seconds, fraction = '0'] of stamps) {
            if (+seconds >= 60) continue;
            lines.push({ time: Math.max(0, Number(minutes) * 60 + Number(seconds) + Number('0.' + fraction) + offset), text });
        }
    }
    return lines.sort((a, b) => a.time - b.time);
}

function highlightLyrics() {
    if (lyricsPanel.hidden || !lyricTimes.length) return;
    const position = audioPlayer.currentTime;
    let low = 0;
    let high = lyricTimes.length;
    while (low < high) {
        const middle = (low + high) >>> 1;
        if (lyricTimes[middle] <= position) low = middle + 1;
        else high = middle;
    }
    const index = low - 1;
    if (index === activeLyric) return;
    lyricsList.children[activeLyric]?.firstElementChild.removeAttribute('aria-current');
    activeLyric = index;
    const line = lyricsList.children[index]?.firstElementChild;
    if (line) {
        line.setAttribute('aria-current', 'true');
        line.scrollIntoView({ block: 'nearest' });
    }
}

async function renderLyrics() {
    const track = audioPlayer.currentSong;
    if (!track) {
        closeLyrics();
        return;
    }
    const request = ++lyricsRequest;
    document.getElementById('lyrics-track').textContent = track.title;
    lyricTimes = [];
    activeLyric = -1;
    removeLyricsButton.hidden = true;
    setLibraryEmpty(lyricsList, 'Loading lyrics…');
    let record;
    try {
        record = await libraryRequest('lyrics', 'get', track.id);
    } catch {
        if (request === lyricsRequest) setLibraryEmpty(lyricsList, 'Storage is unavailable in this browser.');
        return;
    }
    if (request !== lyricsRequest) return;
    if (!record?.lines.length) {
        setLibraryEmpty(lyricsList, 'Import a timestamped .lrc file for this version of the track.');
        return;
    }
    removeLyricsButton.hidden = false;
    lyricTimes = record.lines.map(line => line.time);
    const list = document.createDocumentFragment();
    for (const { time, text } of record.lines) {
        const row = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'lyric-line';
        button.textContent = text;
        button.addEventListener('click', () => seekTo(time));
        row.append(button);
        list.append(row);
    }
    lyricsList.replaceChildren(list);
    highlightLyrics();
}

document.getElementById('add-local-tracks').addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', async () => {
    if (importingAudio) return;
    importingAudio = true;
    const files = [...fileInput.files];
    fileInput.value = '';
    let count = 0;
    try {
        for (const file of files) {
            if (!file.size || file.size > 150 * 1024 * 1024 || !/\.(mp3|m4a|wav|ogg|opus|flac|aac|aiff|webm)$/i.test(file.name)) continue;
            const id = 'local:' + file.name + ':' + file.size + ':' + file.lastModified;
            await libraryRequest('audio', 'put', { id, title: file.name.replace(/\.[^.]+$/, ''), file });
            count++;
        }
        showToast(count ? 'Imported ' + count + ' of ' + files.length + ' audio files.' : 'Choose a supported audio file under 150 MB.');
    } catch {
        showToast(count
            ? 'Storage filled after importing ' + count + ' file' + (count === 1 ? '' : 's') + '. Remaining files were skipped.'
            : 'Storage is unavailable or full. Nothing was imported.');
    } finally {
        importingAudio = false;
        renderOfflineTracks().catch(() => setLibraryEmpty(localList, 'Local storage is unavailable.'));
    }
});

saveTrackButton.addEventListener('click', () => {
    const track = audioPlayer.currentSong;
    if (track && track.source !== 'local') updateFavorite(track, !savedTracks.has(track.id));
});
function closeLyrics(restoreFocus = false) {
    lyricsPanel.hidden = true;
    lyricsButton.setAttribute('aria-expanded', 'false');
    if (restoreFocus) lyricsButton.focus();
}

lyricsButton.addEventListener('click', () => {
    if (!lyricsPanel.hidden) {
        closeLyrics(true);
        return;
    }
    lyricsPanel.hidden = false;
    lyricsButton.setAttribute('aria-expanded', 'true');
    renderLyrics();
});
document.getElementById('close-lyrics').addEventListener('click', () => closeLyrics(true));
document.getElementById('import-lyrics').addEventListener('click', () => lyricsInput.click());
lyricsInput.addEventListener('change', async () => {
    const track = audioPlayer.currentSong;
    const file = lyricsInput.files[0];
    lyricsInput.value = '';
    if (!file || !track) return;
    if (file.size > 256 * 1024) {
        setLibraryEmpty(lyricsList, 'Choose an .lrc file under 256 KB.');
        return;
    }
    try {
        const lines = parseLrc(await file.text()).slice(0, 3000);
        if (!lines.length) {
            setLibraryEmpty(lyricsList, 'This file has no timestamped lyric lines.');
            return;
        }
        await libraryRequest('lyrics', 'put', { id: track.id, lines });
        await renderLyrics();
    } catch {
        setLibraryEmpty(lyricsList, 'Could not save these lyrics.');
    }
});
removeLyricsButton.addEventListener('click', async () => {
    const track = audioPlayer.currentSong;
    if (!track) return;
    try {
        await libraryRequest('lyrics', 'delete', track.id);
        await renderLyrics();
    } catch {
        setLibraryEmpty(lyricsList, 'Could not remove these lyrics.');
    }
});

document.addEventListener('jamsync:track', refreshPlayerExtras);
document.addEventListener('jamsync:position', highlightLyrics);
libraryRequest('favorites', 'getAll').then(records => {
    savedTracks = new Map(records.map(item => [item.id, item]));
    renderSavedTracks();
    refreshPlayerExtras();
}).catch(() => setLibraryEmpty(savedList, 'Local storage is unavailable.'));
renderOfflineTracks().catch(() => setLibraryEmpty(localList, 'Local storage is unavailable.'));
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(error => console.warn('Offline app shell could not be installed', error));
