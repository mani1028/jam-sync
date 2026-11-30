// Get DOM elements
const playPauseButton = document.getElementById('play-pause-button');
const playPauseIcon = document.getElementById('play-pause-icon');
const progressBar = document.getElementById('progress-bar');
const currentTimeSpan = document.getElementById('current-time');
const totalTimeSpan = document.getElementById('total-time');
const volumeBar = document.getElementById('volume-bar');
const trackTitle = document.getElementById('track-title');
const artistName = document.getElementById('artist-name');
const albumArt = document.getElementById('album-art');
const barArt = document.getElementById('bar-art');
const barTitle = document.getElementById('bar-title');
const barArtist = document.getElementById('bar-artist');
const playbackStatus = document.getElementById('playback-status');
const jamDialog = document.getElementById('jam-dialog');
const jamName = document.getElementById('jam-name');
const jamNameSubmit = document.getElementById('jam-name-submit');
const shell = document.querySelector('.app-shell');
const localAudio = document.getElementById('local-audio');
let localSource = null;
const playlistContainer = document.getElementById('playlist-container');
const playerQueueContainer = document.getElementById('player-queue-container');
const queueCountBadge = document.getElementById('queue-count-badge');
const nextButton = document.getElementById('next-button');
const rewindButton = document.getElementById('rewind-button');
const forwardButton = document.getElementById('forward-button');
const autoplayToggle = document.getElementById('autoplay-toggle');
const playRandomButton = document.getElementById('play-random-button');
const managePlaylistButton = document.getElementById('manage-playlist-button');
const unifiedSearchModal = document.getElementById('unified-search-modal');
const unifiedSearchInput = document.getElementById('unified-search-input');
const unifiedSearchResults = document.getElementById('unified-search-results');
const shuffleButton = document.getElementById('shuffle-button');
const repeatButton = document.getElementById('repeat-button');
const prevButton = document.getElementById('prev-button');
const jamCodeInput = document.getElementById('jam-code-input');
const jamJoinCode = document.getElementById('jam-join-code');
const jamCodeDisplay = document.getElementById('jam-code-display');
const jamSyncQuality = document.getElementById('jam-sync-quality');
const jamNowMeta = document.getElementById('jam-now-meta');
const jamNowName = document.getElementById('jam-now-name');
const jamNowSync = document.getElementById('jam-now-sync');
const barProgressFill = document.getElementById('bar-progress-fill');
const controlModeSelect = document.getElementById('control-mode-select');
const participantCountEl = document.getElementById('participant-count');

// Jam Session elements
const jamToggle = document.getElementById('jam-toggle');
const jamStatusText = document.getElementById('jam-status-text');
const syncDot = document.getElementById('sync-dot');
const syncStatusText = document.getElementById('sync-status-text');
const trendingGrid = document.getElementById('trending-grid');
const jamHostControls = document.getElementById('jam-host-controls');
const jamLinkInput = document.getElementById('jam-link-input');
const jamCopyLink = document.getElementById('jam-copy-link');
const jamGuestInfo = document.getElementById('jam-guest-info');
const participantsContainer = document.getElementById('participants-container');
const participantsList = document.getElementById('participants-list');
const reconnectContainer = document.getElementById('reconnect-container');
const cancelReconnectButton = document.getElementById('cancel-reconnect');

// Chat elements
const chatSection = document.getElementById('chat-section');
const chatInput = document.getElementById('chat-input');
const sendChatButton = document.getElementById('send-chat-button');
const chatContainer = document.getElementById('chat-container');

let currentPlaylist = [];
let currentSongIndex = -1;
let isPlaying = false;
let jamSocket = null;
let isHost = false;
let jamId = null;
let syncInterval;
let heartbeatInterval;
let reconnectAttempts = 0;
let maxReconnectAttempts = 5;
let reconnectTimeout = null;
let username = "Guest";
let autoplayEnabled = false;
let isRotationMode = false;
let isSeeking = false;
let ytPlayer = null;
let ytReady = false;
let pendingPlayback = null;
let progressTimer = null;
let applyingRemoteSync = false;
let wsHasConnectedBefore = false;
let playRetryCount = 0;
let consecutivePlayFailures = 0;
let lastLoadedVideoId = null;
const failedVideoIds = new Set();
const SEEK_SYNC_THRESHOLD = 0.25;
const SEEK_SYNC_THRESHOLD_PLAYING = 0.12;
const SEEK_SYNC_THRESHOLD_YT = 1.6;
const SEEK_SYNC_THRESHOLD_YT_PLAYING = 1.2;
const MAX_AUTO_SKIP_FAILURES = 4;

const TRENDING_CACHE_KEY = 'jamsync_trending_te_audius_v1';
let youtubeApiPromise;
let autoplayBlocked = false;
let searchRequest = 0;
let activeView = 'home';
let previousView = 'home';
let pendingJamInvite = null;
let inviteToken = null;
let participantId = null;
let clientSeq = 0;
let shuffleEnabled = false;
let shuffleOrder = null;
let repeatMode = 'off';
let sleepTimerId = null;
const syncClient = window.JamSyncEngine ? new window.JamSyncEngine.SyncClient() : null;
let clockTimer = null;
let driftTimer = null;
let scheduledPlayTimer = null;


function loadPreference(key) {
    try { return localStorage.getItem(key); } catch { return null; }
}

function savePreference(key, value) {
    try { localStorage.setItem(key, value); } catch { /* Playback works without storage. */ }
}

const storedVolume = Number(loadPreference('jamsync-volume') ?? 100);
let volume = Number.isFinite(storedVolume) ? Math.max(0, Math.min(100, storedVolume)) : 100;
let trendingSongs = [];

function dataModePreference() {
    const forced = loadPreference('jamsync-data-mode') || 'auto';
    const lowToggle = loadPreference('jamsync-low-data') === 'true';
    if (forced === 'low' || lowToggle) return 'low';
    if (forced === 'full') return 'full';
    return 'auto';
}

function networkLooksSlow() {
    const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    if (!c) return false;
    if (c.saveData) return true;
    return ['slow-2g', '2g', '3g'].includes(c.effectiveType);
}

/** Solo | jam-lite | jam-full — product bandwidth modes */
function connectionMode() {
    const pref = dataModePreference();
    // Explicit low-data preference always wins.
    if (pref === 'low') return jamId ? 'jam-lite' : 'solo-low';

    const rtt = syncClient?.clock?.rttMs || 0;
    const jitter = syncClient?.clock?.jitterMs || 0;
    const measuredOk = rtt > 0 && rtt <= 100 && jitter <= 45;
    const measuredBad = rtt > 140 || jitter > 55;

    if (jamId) {
        // Prefer measured room RTT over Network Information API guesses (often wrong on mobile).
        if (measuredOk) return 'jam-full';
        if (measuredBad) return 'jam-lite';
        if (pref === 'auto' && networkLooksSlow()) return 'jam-lite';
        return 'jam-full';
    }
    if (pref === 'auto' && networkLooksSlow()) return 'solo-low';
    return 'solo';
}

function isSlowConnection() {
    const mode = connectionMode();
    return mode === 'solo-low' || mode === 'jam-lite' || dataModePreference() === 'low';
}

function getSyncIntervalMs() {
    const mode = connectionMode();
    if (mode === 'jam-lite' || mode === 'solo-low') return 1600;
    return 700;
}

function getFetchTimeoutMs() {
    return isSlowConnection() ? 20000 : 12000;
}

function getDriftIntervalMs() {
    return connectionMode() === 'jam-full' ? 500 : 1200;
}

function thumbUrl(vid) {
    const size = isSlowConnection() ? 'default' : 'mqdefault';
    return `https://i.ytimg.com/vi/${vid}/${size}.jpg`;
}

function applyDataModeUi() {
    shell?.classList.toggle('low-data', isSlowConnection());
    const modeEl = document.getElementById('data-mode-select');
    const toggle = document.getElementById('low-data-toggle');
    if (modeEl) modeEl.value = loadPreference('jamsync-data-mode') || 'auto';
    if (toggle) toggle.checked = loadPreference('jamsync-low-data') === 'true';
}

function slimSong(song) {
    if (!song || song.source === 'local') return null;
    if (isStreamTrack(song)) return normalizeSong(song);
    const vid = song.video_id || (song.id && song.id.startsWith('yt_') ? song.id.slice(3) : song.id);
    return {
        id: song.id || `yt_${vid}`,
        video_id: vid,
        title: song.title,
        artist: song.artist,
        duration: song.duration || 0,
        source: song.source || 'youtube',
    };
}

async function fetchJson(url, opts = {}) {
    const timeoutMs = opts.timeoutMs ?? getFetchTimeoutMs();
    const retries = opts.retries ?? (isSlowConnection() ? 1 : 2);
    let lastErr;
    for (let attempt = 0; attempt <= retries; attempt++) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), timeoutMs);
        try {
            const init = { signal: controller.signal, method: opts.method || 'GET' };
            if (opts.body != null) {
                init.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
                init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
            } else if (opts.headers) {
                init.headers = opts.headers;
            }
            const res = await fetch(url, init);
            if (!res.ok) {
                const body = await res.json().catch(() => null);
                const detail = body?.detail;
                throw new Error(typeof detail === 'string' ? detail : 'HTTP ' + res.status);
            }
            return await res.json();
        } catch (err) {
            lastErr = err;
            if (attempt < retries) await new Promise(r => setTimeout(r, 700 * (attempt + 1)));
        } finally {
            clearTimeout(timer);
        }
    }
    throw lastErr;
}

function songsMatch(a, b) {
    if (!a || !b) return false;
    const id = trackSyncId(a);
    return Boolean(id && id === trackSyncId(b));
}

function seekThreshold(playing) {
    const yt = !supportsRateCorrection();
    if (yt) return playing ? SEEK_SYNC_THRESHOLD_YT_PLAYING : SEEK_SYNC_THRESHOLD_YT;
    return playing ? SEEK_SYNC_THRESHOLD_PLAYING : SEEK_SYNC_THRESHOLD;
}

function applyPlaybackState(is_playing, position, sent_at) {
    if (pendingPlayback && !ytReady) {
        pendingPlayback.autoPlay = is_playing;
        pendingPlayback.seekTime = adjustedSyncPosition(position, is_playing, sent_at);
        setPlaying(is_playing);
        return;
    }
    if (is_playing && !isPlaying && !autoplayBlocked) {
        audioPlayer.play().catch(() => {});
        setPlaying(true);
    } else if (!is_playing && isPlaying) {
        audioPlayer.pause();
        setPlaying(false);
    }
    const targetPos = adjustedSyncPosition(position, is_playing, sent_at);
    const cur = audioPlayer.currentTime || 0;
    const threshold = seekThreshold(is_playing && isPlaying);
    if (Math.abs(cur - targetPos) > threshold) {
        audioPlayer.currentTime = targetPos;
    }
}

function applyAuthoritativePlayback(playback, actor) {
    if (!playback || !syncClient?.acceptPlayback(playback)) return;
    if (actor && actor === username) return;
    const track = playback.track;
    const expected = window.JamSyncEngine.expectedPosition(playback, serverNowMs());
    const delay = window.JamSyncEngine.scheduleDelay(playback.scheduled_at_ms, serverNowMs());
    clearTimeout(scheduledPlayTimer);

    const run = () => {
        beginRemoteSync();
        try {
            if (track) {
                if (!songsMatch(audioPlayer.currentSong, track)) {
                    loadTrack(track, expected, false);
                } else {
                    updateNowPlayingUI(normalizeSong(track));
                }
            } else {
                resetPlayerUI();
                return;
            }
            if (playback.playing) {
                const pos = window.JamSyncEngine.expectedPosition(playback, serverNowMs());
                applyPlaybackState(true, pos, Date.now());
            } else {
                applyPlaybackState(false, playback.ref_position_sec || 0, null);
            }
        } finally {
            endRemoteSync();
        }
        updateJamNowMeta();
    };

    // Tiny schedule leads feel like lag — run immediately and let drift catch up.
    if (delay > 60 && playback.playing) {
        if (track && !songsMatch(audioPlayer.currentSong, track)) {
            beginRemoteSync();
            try { loadTrack(track, playback.ref_position_sec || 0, false); }
            finally { endRemoteSync(); }
            if (jamSocket?.readyState === WebSocket.OPEN) {
                jamSocket.send(JSON.stringify({ type: 'ready', ready: true }));
            }
        }
        scheduledPlayTimer = setTimeout(run, delay);
    } else {
        run();
    }
}

function updateJamNowMeta() {
    if (!jamNowMeta) return;
    const on = Boolean(jamId);
    jamNowMeta.classList.toggle('hidden', !on);
    if (jamNowName) jamNowName.textContent = on ? (jamStatusText?.textContent || 'Jam') : '';
    updateSyncQualityUi();
}

function nextClientSeq() {
    clientSeq += 1;
    return clientSeq;
}

function sendJam(payload) {
    if (!jamSocket || jamSocket.readyState !== WebSocket.OPEN) return;
    jamSocket.send(JSON.stringify({ ...payload, client_seq: nextClientSeq(), event_id: `${participantId || 'x'}-${Date.now()}-${clientSeq}` }));
}

function startClockSyncLoop() {
    clearInterval(clockTimer);
    clearInterval(driftTimer);
    if (!jamId || !syncClient) return;
    const ping = () => {
        if (jamSocket?.readyState !== WebSocket.OPEN) return;
        // Burst samples until the clock is warm, then refresh on need.
        const warm = (syncClient.clock.samples?.length || 0) >= 5;
        if (!warm || syncClient.clock.needsRefresh()) {
            const t0 = syncClient.clock.beginSample();
            jamSocket.send(JSON.stringify({ type: 'clock_sync', t0 }));
        }
    };
    ping();
    let bursts = 0;
    clockTimer = setInterval(() => {
        ping();
        bursts += 1;
        // After warmup, slow the ping cadence; restartDrift keeps correction tight.
        if (bursts === 6) {
            clearInterval(clockTimer);
            clockTimer = setInterval(ping, 3000);
        }
    }, 700);
    driftTimer = setInterval(runDriftCorrection, getDriftIntervalMs());
}

function beginRemoteSync() {
    applyingRemoteSync = true;
}

function endRemoteSync() {
    setTimeout(() => { applyingRemoteSync = false; }, 180);
}

function serverNowMs() {
    return syncClient ? syncClient.clock.serverNow() : Date.now();
}

function adjustedSyncPosition(position, is_playing, sent_at) {
    const base = position || 0;
    if (!is_playing || !sent_at) return base;
    // sent_at may be seconds (legacy) or ms
    const sentMs = sent_at > 1e12 ? sent_at : sent_at * 1000;
    const elapsed = (serverNowMs() - sentMs) / 1000;
    return base + Math.max(0, Math.min(elapsed, 3));
}

function supportsRateCorrection() {
    return Boolean(localSource) || isStreamTrack(audioPlayer.currentSong);
}

function applyPlaybackRate(rate) {
    try {
        if (localSource) localAudio.playbackRate = rate;
        else if (ytPlayer && ytReady && ytPlayer.setPlaybackRate) ytPlayer.setPlaybackRate(rate);
    } catch {}
}

function runDriftCorrection() {
    if (!jamId || !syncClient?.playback || applyingRemoteSync) return;
    const pb = syncClient.playback;
    if (!pb.playing) return;
    const expected = window.JamSyncEngine.expectedPosition(pb, serverNowMs());
    const actual = audioPlayer.currentTime || 0;
    const yt = !supportsRateCorrection();
    const decision = syncClient.drift.evaluate(expected, actual, !yt);
    updateSyncQualityUi();
    if (decision.action === 'rate' && decision.rate != null) {
        applyPlaybackRate(decision.rate);
    } else if (decision.action === 'seek' && decision.seekTo != null) {
        beginRemoteSync();
        audioPlayer.currentTime = decision.seekTo;
        applyPlaybackRate(1);
        endRemoteSync();
    }
}

function updateSyncQualityUi() {
    if (!syncClient) return;
    const q = syncClient.drift.qualityLabel();
    const rtt = syncClient.clock.rttMs;
    const stats = syncClient.drift.stats || {};
    const yt = audioPlayer.currentSong && !supportsRateCorrection();
    const mode = connectionMode();
    const detailParts = [];
    if (rtt) detailParts.push(`${Math.round(rtt)} ms RTT`);
    if (stats.n >= 3) detailParts.push(`median ${Math.round(stats.median)} ms`);
    if (mode === 'jam-lite' || mode === 'solo-low') detailParts.push('Low data');
    if (yt) detailParts.push('YouTube best-effort');
    const detail = detailParts.join(' · ');
    const label = jamId ? q.label : 'Create or join a room';
    const full = jamId && detail ? `${q.label} · ${detail}` : label;
    if (jamSyncQuality) {
        jamSyncQuality.textContent = label;
        jamSyncQuality.title = full;
    }
    // Keep Jam header light — put details in the quality line tooltip only.
    const meta = document.getElementById('jam-sync-meta');
    if (meta) {
        meta.replaceChildren();
        meta.hidden = true;
    }
    if (jamSyncQuality && jamId && detail) {
        jamSyncQuality.textContent = `${q.label}${rtt ? ` · ${Math.round(rtt)} ms` : ''}`;
    }
    if (jamNowSync) {
        jamNowSync.textContent = yt ? q.label + ' · YT' : q.label;
        jamNowSync.title = full;
        jamNowSync.className = 'sync-badge ' + q.level;
    }
    if (syncStatusText && jamId) {
        // Honest: never claim "zero latency"; show measured quality class
        syncStatusText.textContent = q.label === 'Measuring…' ? 'Connected' : q.label;
    }
    const note = document.getElementById('sync-capability-note');
    if (note) {
        note.textContent = yt
            ? 'Current track uses YouTube embed sync (best-effort). Browser currentTime is not audible proof.'
            : 'HTML5 sources support finer drift correction. Reported drift is timeline estimate, not headphone A/B.';
    }
}

function broadcastPlaybackState() {
    if (applyingRemoteSync) return;
    if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
        sendJam({
            type: "player_state_update",
            is_playing: isPlaying,
            video_id: trackSyncId(audioPlayer.currentSong),
            position: audioPlayer.currentTime
        });
    }
}

const audioPlayer = {
    currentSong: null,
    get currentTime() {
        return localSource ? localAudio.currentTime : ytPlayer && ytReady ? ytPlayer.getCurrentTime() || 0 : 0;
    },
    set currentTime(value) {
        if (localSource) localAudio.currentTime = value;
        else if (ytPlayer && ytReady) ytPlayer.seekTo(value, true);
    },
    get duration() {
        return localSource ? (Number.isFinite(localAudio.duration) ? localAudio.duration : 0) : ytPlayer && ytReady ? ytPlayer.getDuration() || 0 : 0;
    },
    get volume() {
        return volume / 100;
    },
    set volume(value) {
        volume = Math.min(100, Math.max(0, Math.round(value * 100)));
        volumeBar.value = volume;
        localAudio.volume = volume / 100;
        if (ytPlayer && ytReady) ytPlayer.setVolume(volume);
    },
    pause() {
        if (localSource) localAudio.pause();
        else if (ytPlayer && ytReady) ytPlayer.pauseVideo();
    },
    play() {
        if (localSource) return localAudio.play();
        if (ytPlayer && ytReady) ytPlayer.playVideo();
        return Promise.resolve();
    }
};

function setPlaying(playing) {
    isPlaying = playing;
    shell.classList.toggle('is-playing', playing);
    playPauseIcon.className = playing ? 'fa-pause' : 'fa-play';
    playPauseButton.setAttribute('aria-label', playing ? 'Pause' : 'Play');
    playPauseButton.setAttribute('title', playing ? 'Pause' : 'Play');
    document.querySelectorAll('.transport-mirror[data-mirror="play-pause-button"]').forEach((btn) => {
        const icon = btn.querySelector('i');
        if (icon) icon.className = playing ? 'fa-pause' : 'fa-play';
        btn.setAttribute('aria-label', playing ? 'Pause' : 'Play');
        btn.setAttribute('title', playing ? 'Pause' : 'Play');
    });
    if (playing && (ytReady || localSource)) startProgressTimer();
    else {
        clearInterval(progressTimer);
        progressTimer = null;
    }
}

function ensureYouTubePlayer() {
    if (ytPlayer) return;
    if (!document.getElementById('youtube-player')) return;
    // Official embed only (no scraped audio URLs). Keep the frame tiny + request
    // the lowest available quality so YouTube fallback uses less data than a full watch page.
    ytPlayer = new YT.Player('youtube-player', {
        host: 'https://www.youtube-nocookie.com',
        height: '48',
        width: '48',
        playerVars: {
            autoplay: 0,
            controls: 0,
            disablekb: 1,
            fs: 0,
            rel: 0,
            playsinline: 1,
            modestbranding: 1,
            iv_load_policy: 3,
            enablejsapi: 1,
            origin: window.location.origin
        },
        events: {
            onReady: onYTReady,
            onStateChange: onYTStateChange,
            onError: onYTError,
            onAutoplayBlocked: () => {
                autoplayBlocked = true;
                setPlaying(false);
                setPlaybackStatus('Press play to start listening.');
            }
        }
    });
}

function bootYouTubePlayer() {
    if (window.YT?.Player) {
        ensureYouTubePlayer();
        return;
    }
    if (!youtubeApiPromise) {
        const script = document.createElement('script');
        script.src = 'https://www.youtube.com/iframe_api';
        youtubeApiPromise = new Promise((resolve, reject) => {
            const timeout = setTimeout(() => reject(new Error('YouTube API timed out')), 12000);
            window.onYouTubeIframeAPIReady = () => {
                clearTimeout(timeout);
                resolve();
            };
            script.onerror = () => {
                clearTimeout(timeout);
                reject(new Error('YouTube API could not load'));
            };
            document.head.appendChild(script);
        }).then(ensureYouTubePlayer).catch(error => {
            script.remove();
            youtubeApiPromise = null;
            setPlaying(false);
            setPlaybackStatus('YouTube could not load. Press play to retry.');
            console.warn(error);
        });
    }
}

function onYTReady() {
    ytReady = true;
    ytPlayer.setVolume(volume);
    if (pendingPlayback) {
        const { song, seekTime, autoPlay } = pendingPlayback;
        pendingPlayback = null;
        loadYouTubeVideo(song, seekTime, autoPlay);
    }
}

function applyLowBandwidthPlayback() {
    if (!ytPlayer || !ytReady) return;
    try {
        // Prefer the smallest progressive quality the embed still exposes.
        if (typeof ytPlayer.setPlaybackQuality === 'function') {
            for (const q of ['tiny', 'small', 'medium']) {
                try { ytPlayer.setPlaybackQuality(q); break; } catch { /* try next */ }
            }
        }
        if (typeof ytPlayer.setPlaybackQualityRange === 'function') {
            try { ytPlayer.setPlaybackQualityRange('tiny', 'small'); } catch { /* ignore */ }
        }
    } catch { /* quality hints are best-effort */ }
}

function setPlaybackStatus(message = '') {
    playbackStatus.textContent = message;
    playbackStatus.hidden = !message;
}

function onYTStateChange(event) {
    if (localSource || !audioPlayer.currentSong) return;
    const wasPlaying = isPlaying;
    if (event.data === YT.PlayerState.BUFFERING) {
        setPlaybackStatus('Buffering…');
    } else if (event.data === YT.PlayerState.PLAYING) {
        setPlaying(true);
        playRetryCount = 0;
        consecutivePlayFailures = 0;
        setPlaybackStatus();
        applyLowBandwidthPlayback();
        updateProgressBar();
    } else if (event.data === YT.PlayerState.PAUSED || event.data === YT.PlayerState.CUED) {
        setPlaying(false);
        setPlaybackStatus();
        updateProgressBar();
    } else if (event.data === YT.PlayerState.ENDED) {
        setPlaying(false);
        updateProgressBar();
        handleTrackEnded();
        return;
    }
    if (wasPlaying !== isPlaying) broadcastPlaybackState();
}

function isEmbedBlockedError(code) {
    return code === 100 || code === 101 || code === 150;
}

function rebuildShuffleOrder(preferIndex = -1) {
    shuffleOrder = currentPlaylist.map((_, index) => index);
    for (let i = shuffleOrder.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [shuffleOrder[i], shuffleOrder[j]] = [shuffleOrder[j], shuffleOrder[i]];
    }
    if (preferIndex >= 0 && shuffleOrder.length > 1) {
        const at = shuffleOrder.indexOf(preferIndex);
        if (at > 0) {
            shuffleOrder.splice(at, 1);
            shuffleOrder.unshift(preferIndex);
        }
    }
}

function nextQueueIndex(fromIndex, { allowWrap = true } = {}) {
    if (!currentPlaylist.length) return -1;
    if (shuffleEnabled) {
        if (!shuffleOrder || shuffleOrder.length !== currentPlaylist.length) {
            rebuildShuffleOrder(fromIndex);
        }
        const pos = shuffleOrder.indexOf(fromIndex);
        const at = pos >= 0 ? pos : 0;
        if (at + 1 < shuffleOrder.length) return shuffleOrder[at + 1];
        if (allowWrap && (repeatMode === 'all' || isRotationMode || autoplayEnabled)) {
            rebuildShuffleOrder(fromIndex);
            return shuffleOrder.find((index) => index !== fromIndex) ?? shuffleOrder[0];
        }
        return -1;
    }
    const next = fromIndex + 1;
    if (next < currentPlaylist.length) return next;
    if (allowWrap && (repeatMode === 'all' || isRotationMode)) return 0;
    return -1;
}

function playNextSkippingFailed() {
    if (!currentPlaylist.length) return resetPlayerUI();
    let idx = currentPlaylist.findIndex((song) => song.id === audioPlayer.currentSong?.id);
    if (idx < 0) idx = Math.max(0, currentSongIndex);
    let tried = 0;
    while (tried < currentPlaylist.length) {
        const allowWrap = repeatMode === 'all' || isRotationMode || tried > 0;
        const nextIdx = nextQueueIndex(idx, { allowWrap });
        if (nextIdx < 0) {
            pauseSong();
            setPlaybackStatus('Queue finished');
            if (tried === 0) showToast('Queue finished');
            return;
        }
        idx = nextIdx;
        currentSongIndex = idx;
        const song = currentPlaylist[idx];
        const vid = getVideoIdFromSong(song);
        const streamOk = isStreamTrack(song) && !failedStreamIds.has(song.id);
        if (streamOk || (vid && !failedVideoIds.has(vid))) {
            playSong(song);
            return;
        }
        tried++;
    }
    showToast('No playable tracks left in this queue.');
    isRotationMode = false;
    consecutivePlayFailures = 0;
}

function onYTError(event) {
    const code = event && event.data;
    console.warn('YouTube player error', code);
    showLoadingIndicator(false);
    if (localSource || !audioPlayer.currentSong) return;
    const vid = getVideoIdFromSong(audioPlayer.currentSong);
    setPlaying(false);

    const blocked = isEmbedBlockedError(code);
    if (!blocked && playRetryCount < 2 && audioPlayer.currentSong) {
        playRetryCount += 1;
        showToast('Slow connection — retrying audio…');
        setTimeout(() => {
            if (!localSource && ytPlayer && ytReady && vid === lastLoadedVideoId) {
                ytPlayer.loadVideoById({ videoId: vid, startSeconds: audioPlayer.currentTime || 0 });
            }
        }, 1200);
        return;
    }

    if (vid) failedVideoIds.add(vid);
    playRetryCount = 0;
    consecutivePlayFailures += 1;
    setPlaybackStatus(blocked ? "YouTube restricted this track." : "Playback failed. Try another track.");

    if (blocked) {
        showToast('This video blocks in-app playback — skipping');
    } else {
        showToast('Playback failed — skipping');
    }

    if (consecutivePlayFailures >= MAX_AUTO_SKIP_FAILURES) {
        showToast('Try another version or another track.');
        isRotationMode = false;
        consecutivePlayFailures = 0;
        autoplayEnabled = false;
        syncTransportUi();
        return;
    }

    if (autoplayEnabled || isRotationMode) {
        setTimeout(() => isRotationMode ? playNextAndRotate() : playNextSkippingFailed(), 800);
    }
}

function startProgressTimer() {
    if (!progressTimer) progressTimer = setInterval(updateProgressBar, 750);
}

function showToast(message) {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 3500);
}

function validVideoId(value) {
    return typeof value === 'string' && /^[a-zA-Z0-9_-]{11}$/.test(value) ? value : null;
}

function extractYouTubeVideoId(input) {
    const trimmed = input?.trim();
    if (!trimmed) return null;
    if (validVideoId(trimmed)) return trimmed;
    try {
        const url = new URL(trimmed);
        if (!['https:', 'http:'].includes(url.protocol)) return null;
        const host = url.hostname.replace(/^www[.]/, '');
        const [route, id] = url.pathname.split('/').filter(Boolean);
        if (host === 'youtu.be') return validVideoId(route);
        if (['youtube.com', 'm.youtube.com', 'music.youtube.com'].includes(host)) {
            return validVideoId(['shorts', 'embed', 'live'].includes(route) ? id : url.searchParams.get('v'));
        }
    } catch { /* Treat unrecognized input as a search query. */ }
    return null;
}

function getVideoIdFromSong(song) {
    if (isStreamTrack(song) || song?.source === 'local') return null;
    return validVideoId(song?.video_id) || validVideoId(song?.id?.replace(/^yt_/, '')) ||
        extractYouTubeVideoId(song?.url);
}

function buildYouTubeSong(item, videoId) {
    const id = videoId || item.video_id || item.id;
    return {
        id: `yt_${id}`,
        video_id: id,
        title: item.title || 'Unknown Title',
        artist: item.artist || item.uploader || 'YouTube',
        thumbnail: item.thumbnail || thumbUrl(id),
        duration: item.duration || 0,
        source: 'youtube'
    };
}

function isStreamTrack(song) {
    return song?.source === 'audius' || song?.source === 'jamendo' || song?.source === 'archive';
}

function trackSyncId(song) {
    return isStreamTrack(song) ? song.id : getVideoIdFromSong(song);
}

function normalizeSong(song) {
    if (!isStreamTrack(song)) return buildYouTubeSong(song, getVideoIdFromSong(song));
    const { id, source, title, artist, duration, thumbnail, audio_url, _youtubeFallback } = song;
    const out = { id, source, title, artist, duration, thumbnail, audio_url };
    if (_youtubeFallback) out._youtubeFallback = _youtubeFallback;
    return out;
}

const streamUrlCache = new Map();
const streamWarmProbes = new Map();
let lastQueuePreloadAt = 0;

function isAllowedStreamHost(hostname, source) {
    if (!hostname) return false;
    if (source === 'audius') return hostname.endsWith('.audius.co') || hostname.endsWith('.audius.org');
    if (source === 'jamendo') return hostname.endsWith('.jamendo.com');
    if (source === 'archive') return hostname === 'archive.org' || hostname.endsWith('.archive.org');
    return false;
}

function streamUrl(song) {
    if (song?.audio_url && (song.source === 'audius' || song.source === 'archive' || song.source === 'jamendo')) {
        try {
            const url = new URL(song.audio_url);
            if (url.protocol === 'https:' && isAllowedStreamHost(url.hostname, song.source) && !url.username && !url.password) {
                return url.href;
            }
        } catch { /* fall through */ }
    }
    const cached = streamUrlCache.get(song?.id);
    if (cached && cached.expires > Date.now()) return cached.url;
    const audius = /^audius_([A-Za-z0-9]+)$/.exec(song.id);
    if (song.source === 'audius' && audius) {
        return 'https://api.audius.co/v1/tracks/' + audius[1] + '/stream?app_name=JamSync';
    }
    if (song.source === 'jamendo' && /^jamendo_[0-9]+$/.test(song.id) && song.audio_url) {
        const url = new URL(song.audio_url);
        if (url.protocol === 'https:' && isAllowedStreamHost(url.hostname, 'jamendo') && !url.username && !url.password) {
            return url.href;
        }
    }
    throw new Error('Invalid stream link');
}

function rememberStreamUrl(songId, url) {
    if (!songId || !url) return;
    streamUrlCache.set(songId, { url, expires: Date.now() + 6 * 60 * 60 * 1000 });
    window.JamSyncStorage?.putStreamUrl?.(songId, url).catch(() => {});
}

async function resolveStreamUrl(song) {
    if (!isStreamTrack(song)) return null;
    if (song.source === 'jamendo' || song.source === 'archive') {
        const url = streamUrl(song);
        rememberStreamUrl(song.id, url);
        return url;
    }
    const hit = streamUrlCache.get(song.id);
    if (hit && hit.expires > Date.now()) return hit.url;
    try {
        const cached = await window.JamSyncStorage?.getStreamUrl?.(song.id);
        if (cached) {
            streamUrlCache.set(song.id, { url: cached, expires: Date.now() + 6 * 60 * 60 * 1000 });
            song.audio_url = cached;
            return cached;
        }
    } catch { /* ignore */ }
    try {
        const data = await fetchJson('/music/stream-url?id=' + encodeURIComponent(song.id), {
            retries: 0,
            timeoutMs: 3500,
        });
        if (data?.url) {
            rememberStreamUrl(song.id, data.url);
            song.audio_url = data.url;
            return data.url;
        }
    } catch { /* Browser can follow the API redirect. */ }
    return streamUrl(song);
}

async function cacheTracksForPlayback(tracks) {
    const list = (tracks || []).slice(0, 40);
    for (const item of list) {
        const song = normalizeSong(item);
        if (!song?.id) continue;
        try {
            await window.JamSyncStorage?.putTrackCache?.(song);
        } catch { /* ignore */ }
        if (isStreamTrack(song)) {
            // Resolve + warm in background so Play is instant next time.
            resolveStreamUrl(song).then((url) => {
                if (url) warmStream({ ...song, audio_url: url });
            }).catch(() => warmStream(song));
        } else {
            warmStream(song);
        }
    }
}

function trimWarmProbes(max = 14) {
    while (streamWarmProbes.size > max) {
        const oldest = streamWarmProbes.keys().next().value;
        const probe = streamWarmProbes.get(oldest);
        streamWarmProbes.delete(oldest);
        try {
            if (probe) {
                probe.removeAttribute('src');
                probe.load();
            }
        } catch { /* ignore */ }
    }
}

function warmStream(song) {
    if (!song) return;
    // Warm artwork for any source (cheap, helps perceived speed).
    const art = song.thumbnail || (getVideoIdFromSong(song) ? thumbUrl(getVideoIdFromSong(song)) : null);
    if (art && typeof Image !== 'undefined') {
        const img = new Image();
        img.decoding = 'async';
        img.src = art;
    }
    if (!isStreamTrack(song)) return;
    let url;
    try { url = streamUrl(song); } catch { return; }
    if (streamWarmProbes.has(url)) return;
    const probe = new Audio();
    probe.preload = 'auto';
    probe.src = url;
    try { probe.load(); } catch { /* ignore */ }
    streamWarmProbes.set(url, probe);
    trimWarmProbes();
    // Resolve CDN in background for the next play.
    if ((song.source === 'audius' || song.source === 'archive') && !streamUrlCache.has(song.id)) {
        resolveStreamUrl(song).then((cdn) => {
            if (!cdn || cdn === url || streamWarmProbes.has(cdn)) return;
            const cdnProbe = new Audio();
            cdnProbe.preload = 'auto';
            cdnProbe.src = cdn;
            try { cdnProbe.load(); } catch { /* ignore */ }
            streamWarmProbes.set(cdn, cdnProbe);
            trimWarmProbes();
        }).catch(() => {});
    }
}

/** Prefetch upcoming queue tracks so jam/next feels instant. */
function preloadPlaylistBackground(options = {}) {
    const preferNext = options.preferNext !== false;
    const force = Boolean(options.force);
    if (!currentPlaylist.length) return;
    const now = Date.now();
    if (!force && now - lastQueuePreloadAt < 2500) return;
    lastQueuePreloadAt = now;
    const currentId = audioPlayer.currentSong?.id;
    let start = currentPlaylist.findIndex((song) => song.id === currentId);
    if (start < 0) start = Math.max(0, currentSongIndex);
    const upcoming = [];
    if (preferNext) {
        for (let i = 1; i <= currentPlaylist.length && upcoming.length < 4; i++) {
            upcoming.push(currentPlaylist[(start + i) % currentPlaylist.length]);
        }
    } else {
        for (const song of currentPlaylist) {
            if (upcoming.length >= 6) break;
            if (song.id !== currentId) upcoming.push(song);
        }
    }
    upcoming.forEach((song, index) => {
        setTimeout(() => warmStream(song), index * 90);
    });
}

function isDesktopSidePlayer() {
    return window.matchMedia('(min-width: 1100px)').matches;
}

function syncSidePlayerLayout() {
    const player = document.getElementById('tab-player');
    const desktop = isDesktopSidePlayer();
    shell.classList.toggle('has-side-player', desktop);
    if (!player) return;
    if (desktop) {
        player.hidden = false;
        player.removeAttribute('hidden');
        if (shell.dataset.view === 'player') {
            const restore = previousView && previousView !== 'player' ? previousView : 'home';
            switchTab(restore);
            return;
        }
        const main = document.querySelector('.app-main');
        if (main) main.hidden = false;
        if (chatSection && jamId) chatSection.open = true;
    } else if (shell.dataset.view !== 'player') {
        player.hidden = true;
    }
}

function switchTab(tabName) {
    if (!tabName) return;
    const desktop = isDesktopSidePlayer();
    // On desktop the side player is always visible — keep browsing the content tabs.
    if (desktop && tabName === 'player') {
        document.getElementById('tab-player')?.scrollIntoView({ block: 'nearest' });
        return;
    }
    // Expose for gestures.js / future modules.
    if (activeView === tabName && tabName !== 'player') return;
    if (tabName === 'player' && activeView !== 'player') previousView = activeView;
    if (tabName !== 'player' && activeView === 'player' && !previousView) previousView = 'home';
    activeView = tabName;
    shell.dataset.view = tabName;
    const main = document.querySelector('.app-main');
    const player = document.getElementById('tab-player');
    if (main) main.hidden = tabName === 'player' && !desktop;
    if (player) {
        if (desktop) {
            player.hidden = false;
            player.removeAttribute('hidden');
        } else {
            player.hidden = tabName !== 'player';
        }
    }
    document.querySelectorAll('.tab-panel').forEach(panel => {
        if (panel.id === 'tab-player') return;
        const on = panel.id === 'tab-' + tabName;
        panel.classList.toggle('active', on);
        if (on) panel.hidden = false;
    });
    document.querySelectorAll('.nav-btn').forEach(button => {
        const tab = button.dataset.tab;
        if (!tab) return;
        // Full player keeps the last content tab highlighted in the nav.
        const navActive = tab === tabName || (tabName === 'player' && tab === previousView);
        button.classList.toggle('active', navActive);
        if (navActive) button.setAttribute('aria-current', 'page');
        else button.removeAttribute('aria-current');
    });
    if (desktop && tabName === 'jam' && chatSection && jamId) chatSection.open = true;
    window.scrollTo(0, 0);
}

function closePlayerView() {
    if (isDesktopSidePlayer()) return;
    switchTab(previousView || 'home');
}

function updateSyncStatus(connected) {
    syncDot.classList.toggle('live', connected);
    syncStatusText.textContent = connected ? 'Live' : jamId ? 'Connecting…' : 'Solo';
}

function updateControlPermissions() {
    updateSyncStatus(jamSocket?.readyState === WebSocket.OPEN);
}

function setArtwork(image, source) {
    if (!source) {
        image.hidden = true;
        image.removeAttribute('src');
    } else if (image.getAttribute('src') !== source) {
        image.hidden = false;
        image.src = source;
    }
}

function updateNowPlayingUI(song) {
    const previousId = audioPlayer.currentSong?.id;
    audioPlayer.currentSong = song;
    if (trackTitle.textContent !== song.title) trackTitle.textContent = barTitle.textContent = song.title;
    const artist = song.artist || 'YouTube';
    if (artistName.textContent !== artist) artistName.textContent = barArtist.textContent = artist;
    playPauseButton.disabled = false;
    rewindButton.disabled = forwardButton.disabled = true;
    const vid = getVideoIdFromSong(song);
    setArtwork(albumArt, song.thumbnail && !vid ? song.thumbnail : vid && 'https://i.ytimg.com/vi/' + vid + '/' + (isSlowConnection() ? 'default' : 'hqdefault') + '.jpg');
    setArtwork(barArt, vid ? thumbUrl(vid) : song.thumbnail);
    if (previousId !== song.id) {
        autoplayBlocked = false;
        progressBar.disabled = true;
        progressBar.value = 0;
        currentTimeSpan.textContent = '0:00';
        totalTimeSpan.textContent = formatTime(song.duration);
        renderPlaylist();
        highlightTrendingTrack();
        document.dispatchEvent(new Event('jamsync:track'));
    }
}

function setYouTubeVisible(visible) {
    const wrap = document.getElementById('youtube-player-wrap');
    // Never use [hidden]/display:none} — mobile Chrome/Safari often refuse YT playback then.
    wrap.hidden = false;
    wrap.classList.toggle('yt-active', visible);
    wrap.setAttribute('aria-hidden', visible ? 'false' : 'true');
    shell.classList.toggle('youtube-mode', visible);
}

function releaseLocalTrack() {
    if (!localSource) return;
    localAudio.pause();
    localAudio.removeAttribute('src');
    localAudio.load();
    if (localSource.startsWith('blob:')) URL.revokeObjectURL(localSource);
    localSource = null;
}

async function playLocalTrack(track) {
    if (jamId || jamToggle.disabled) {
        showToast('Leave the jam room to play a file from this device.');
        return;
    }
    releaseLocalTrack();
    pendingPlayback = null;
    localSource = URL.createObjectURL(track.file);
    if (ytReady) ytPlayer.stopVideo();
    setYouTubeVisible(false);
    setPlaying(false);
    setPlaybackStatus();
    updateNowPlayingUI({ id: track.id, title: track.title, artist: 'On this device', source: 'local' });
    localAudio.volume = volume / 100;
    localAudio.src = localSource;
    try { await localAudio.play(); } catch { setPlaybackStatus('Could not play this audio format.'); }
}

function loadTrack(song, seekTime = 0, autoPlay = true) {
    if (!isStreamTrack(song)) return loadYouTubeVideo(song, seekTime, autoPlay);
    const normalized = normalizeSong(song);
    // Use cached CDN if ready; otherwise play the API stream immediately (browser follows redirect).
    const url = streamUrl(normalized);
    if (normalized.source === 'audius' && !streamUrlCache.has(normalized.id)) {
        resolveStreamUrl(normalized).catch(() => {});
    }

    if (localSource?.startsWith('blob:')) releaseLocalTrack();
    else localAudio.pause();

    pendingPlayback = null;
    localSource = url;
    if (ytReady) ytPlayer.stopVideo();
    setYouTubeVisible(false);
    setPlaying(false);
    setPlaybackStatus(autoPlay ? 'Starting stream…' : '');
    updateNowPlayingUI(normalized);
    localAudio.preload = 'auto';
    if (localAudio.getAttribute('src') !== url) localAudio.src = url;

    const startPlayback = () => {
        if (localSource !== url) return;
        if (seekTime > 0) {
            try { localAudio.currentTime = seekTime; } catch { /* metadata may still be loading */ }
        }
        if (!autoPlay) {
            showLoadingIndicator(false);
            return;
        }
        localAudio.play().then(() => {
            showLoadingIndicator(false);
            setPlaybackStatus();
        }).catch(error => {
            if (localSource !== url || error.name === 'AbortError') return;
            setPlaying(false);
            autoplayBlocked = error.name === 'NotAllowedError';
            showLoadingIndicator(false);
            setPlaybackStatus(autoplayBlocked ? 'Press Play to start listening.' : 'This stream could not be played.');
        });
    };
    if (seekTime > 0) {
        localAudio.addEventListener('loadedmetadata', startPlayback, { once: true });
    }
    startPlayback();
    return normalized;
}

localAudio.addEventListener('play', () => {
    if (!localSource) return;
    setPlaying(true);
    showLoadingIndicator(false);
    setPlaybackStatus();
});
localAudio.addEventListener('playing', () => {
    showLoadingIndicator(false);
    setPlaybackStatus();
});
localAudio.addEventListener('pause', () => { if (localSource && localAudio.paused) setPlaying(false); });
localAudio.addEventListener('loadedmetadata', updateProgressBar);
const streamRefreshAttempts = new Set();
const failedStreamIds = new Set();
let streamRecovering = false;

async function recoverStreamWithYouTube(song) {
    if (!song?.id) return false;
    let yt = song._youtubeFallback;
    if (!yt || !getVideoIdFromSong(yt)) {
        const seed = String(song.title || '').split(/[-–(|_]/)[0].trim().slice(0, 60);
        if (!seed) return false;
        setPlaybackStatus('Stream failed — trying YouTube…');
        try {
            const results = await searchYouTube(seed);
            yt = (results || []).find((row) => getVideoIdFromSong(row));
        } catch {
            return false;
        }
    }
    const videoId = getVideoIdFromSong(yt);
    if (!videoId) return false;
    showToast('Switched to YouTube after stream failure');
    // Load YouTube directly — skip preferFree so we do not bounce back to a dead stream.
    showLoadingIndicator(true);
    const normalized = loadYouTubeVideo(buildYouTubeSong(yt, videoId), 0, true);
    const playlistIndex = currentPlaylist.findIndex((s) => s.id === song.id || s.id === normalized.id);
    if (playlistIndex !== -1) {
        currentPlaylist[playlistIndex] = normalized;
        currentSongIndex = playlistIndex;
    }
    if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
        sendJam({
            type: 'song_change',
            song: slimSong(normalized),
            is_playing: true,
            position: 0,
            schedule: true,
        });
    }
    showLoadingIndicator(false);
    return true;
}

localAudio.addEventListener('error', async () => {
    const song = audioPlayer.currentSong;
    if (!localSource || !isStreamTrack(song) || streamRecovering) return;
    const pos = localAudio.currentTime || 0;
    if (!streamRefreshAttempts.has(song.id)) {
        streamRefreshAttempts.add(song.id);
        setPlaybackStatus('Refreshing stream…');
        streamUrlCache.delete(song.id);
        try {
            song.audio_url = null;
            const fresh = await resolveStreamUrl(song);
            if (fresh) {
                loadTrack({ ...song, audio_url: fresh }, pos, true);
                return;
            }
        } catch { /* fall through */ }
    }
    failedStreamIds.add(song.id);
    setPlaying(false);
    showLoadingIndicator(false);
    streamRecovering = true;
    try {
        if (await recoverStreamWithYouTube(song)) return;
    } catch (err) {
        console.warn('YouTube recovery failed', err);
    } finally {
        streamRecovering = false;
    }
    setPlaybackStatus('This stream is unavailable. Choose another track.');
    if (autoplayEnabled || isRotationMode) {
        setTimeout(() => (isRotationMode ? playNextAndRotate() : playNextSkippingFailed()), 700);
    }
});
localAudio.addEventListener('ended', () => {
    if (!localSource) return;
    setPlaying(false);
    updateProgressBar();
    if (isStreamTrack(audioPlayer.currentSong)) handleTrackEnded();
});

function loadYouTubeVideo(song, seekTime = 0, autoPlay = true) {
    const videoId = getVideoIdFromSong(song);
    if (!videoId) throw new Error('Missing YouTube video id');
    releaseLocalTrack();
    const normalized = buildYouTubeSong(song, videoId);
    updateNowPlayingUI(normalized);

    if (videoId !== lastLoadedVideoId) {
        playRetryCount = 0;
        lastLoadedVideoId = videoId;
    }

    setYouTubeVisible(true);
    if (!ytReady) {
        pendingPlayback = { song: normalized, seekTime, autoPlay };
        setPlaying(autoPlay);
        bootYouTubePlayer();
        return normalized;
    }

    try {
        if (autoPlay) {
            ytPlayer.loadVideoById({ videoId, startSeconds: seekTime, suggestedQuality: 'small' });
            setPlaying(true);
        } else {
            ytPlayer.cueVideoById({ videoId, startSeconds: seekTime, suggestedQuality: 'small' });
            setPlaying(false);
        }
        applyLowBandwidthPlayback();
        setTimeout(applyLowBandwidthPlayback, 400);
        setTimeout(applyLowBandwidthPlayback, 1200);
    } catch (e) {
        console.error('loadVideoById failed', e);
        throw e;
    }
    return normalized;
}

function titleKey(title) {
    return String(title || '').toLowerCase().replace(/[^a-z0-9\u0c00-\u0c7f]+/gi, ' ').trim();
}

/** In a jam, prefer reliable HTML5 (Audius/Jamendo) over YouTube on an exact title match. */
async function preferFreeStreamIfAvailable(song) {
    const normalized = normalizeSong(song);
    if (!jamId || isStreamTrack(normalized)) return normalized;
    const key = titleKey(normalized.title);
    if (!key || key.length < 4) return normalized;
    const usable = (s) => isStreamTrack(s)
        && s.source !== 'archive'
        && !failedStreamIds.has(s.id)
        && titleKey(s.title) === key;
    const queued = currentPlaylist.find(usable);
    if (queued) return { ...normalizeSong(queued), _youtubeFallback: normalized };
    try {
        const seed = String(normalized.title || '').split(/[-–(|_]/)[0].trim().slice(0, 80);
        if (!seed) return normalized;
        const free = await Promise.race([
            searchFreeCatalog(seed),
            new Promise((resolve) => setTimeout(() => resolve([]), 900)),
        ]);
        const match = (free || []).find((item) => usable(normalizeSong(item)));
        if (match) {
            showToast('Using free stream for tighter jam sync');
            return { ...normalizeSong(match), _youtubeFallback: normalized };
        }
    } catch { /* keep YouTube */ }
    return normalized;
}

async function playSong(song, seekTime = 0) {
    if (!song) return;

    try {
        // Stay on the current page so browse → play flow isn’t interrupted.
        autoplayBlocked = false;
        showLoadingIndicator(true);
        song = await preferFreeStreamIfAvailable(song);
        // Skip known-dead streams; recover via YouTube instead of another error banner.
        if (isStreamTrack(song) && failedStreamIds.has(song.id)) {
            const recovered = await recoverStreamWithYouTube(song);
            if (recovered) return;
            showLoadingIndicator(false);
            setPlaybackStatus('This stream is unavailable. Choose another track.');
            return;
        }
        // Prefer a resolved CDN URL if background preload already fetched it.
        if (isStreamTrack(song)) {
            try { await Promise.race([resolveStreamUrl(song), new Promise((r) => setTimeout(r, 180))]); } catch { /* play anyway */ }
        }
        const normalized = loadTrack(song, seekTime, true);
        const playlistIndex = currentPlaylist.findIndex(s => s.id === normalized.id);
        if (playlistIndex !== -1) currentPlaylist[playlistIndex] = normalized;
        currentSongIndex = playlistIndex !== -1 ? playlistIndex : currentSongIndex;
        preloadPlaylistBackground({ preferNext: true });

        if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
            sendJam({
                type: "song_change",
                song: slimSong(normalized),
                is_playing: true,
                position: seekTime,
                schedule: true,
            });
        }
    } catch (error) {
        console.error("Failed to play song:", error);
        showLoadingIndicator(false);
        showToast('Failed to play: ' + error.message);
    }
}


function pauseSong() {
    if (pendingPlayback) pendingPlayback.autoPlay = false;
    audioPlayer.pause();
    setPlaying(false);
    broadcastPlaybackState();
}

/** If nothing is loaded, start the first playable track from the playlist. */
function pickSongFromPlaylist() {
    if (audioPlayer.currentSong || !currentPlaylist.length) return false;
    if (jamId && !isHost) {
        showToast('Waiting for the host to start a track from the playlist');
        return false;
    }
    let idx = Math.max(0, currentSongIndex);
    if (idx >= currentPlaylist.length) idx = 0;
    for (let tried = 0; tried < currentPlaylist.length; tried++) {
        const song = currentPlaylist[(idx + tried) % currentPlaylist.length];
        const vid = getVideoIdFromSong(song);
        const streamOk = isStreamTrack(song) && !failedStreamIds.has(song.id);
        if (streamOk || (vid && !failedVideoIds.has(vid))) {
            currentSongIndex = (idx + tried) % currentPlaylist.length;
            playSong(song);
            return true;
        }
    }
    showToast('No playable tracks in the playlist');
    return false;
}

function togglePlayPause() {
    if (!audioPlayer.currentSong) {
        pickSongFromPlaylist();
        return;
    }
    autoplayBlocked = false;

    if (!ytReady && pendingPlayback) {
        pendingPlayback.autoPlay = !isPlaying;
        setPlaying(pendingPlayback.autoPlay);
        bootYouTubePlayer();
        broadcastPlaybackState();
        return;
    }
    if (isPlaying) {
        pauseSong();
    } else {
        audioPlayer.play().catch(error => console.error("Error resuming playback:", error));
        setPlaying(true);
        broadcastPlaybackState();
    }
}

function updateProgressBar() {
    if (isSeeking || document.hidden) return;
    const duration = audioPlayer.duration || audioPlayer.currentSong?.duration || 0;
    const current = audioPlayer.currentTime;
    const pct = duration ? current / duration * 100 : 0;
    const disabled = (!localSource && !ytReady) || !duration;
    progressBar.disabled = disabled;
    if (rewindButton) rewindButton.disabled = disabled;
    if (forwardButton) forwardButton.disabled = disabled;
    progressBar.value = pct;
    const playerProgress = document.getElementById('player-progress-bar');
    if (playerProgress) {
        playerProgress.disabled = disabled;
        playerProgress.value = pct;
    }
    if (barProgressFill) barProgressFill.style.width = pct + '%';
    const elapsed = formatTime(current);
    const total = formatTime(duration);
    if (currentTimeSpan.textContent !== elapsed) currentTimeSpan.textContent = elapsed;
    if (totalTimeSpan.textContent !== total) totalTimeSpan.textContent = total;
    const playerElapsed = document.getElementById('player-current-time');
    const playerTotal = document.getElementById('player-total-time');
    if (playerElapsed && playerElapsed.textContent !== elapsed) playerElapsed.textContent = elapsed;
    if (playerTotal && playerTotal.textContent !== total) playerTotal.textContent = total;
    updateMediaSessionPosition(current, duration);
    document.dispatchEvent(new Event('jamsync:position'));
    // Near the end of a track, make sure the next queue item is already buffered.
    if (duration > 20 && current / duration >= 0.72) {
        preloadPlaylistBackground({ preferNext: true });
    }
}

function formatTime(seconds) {
    if (!seconds || isNaN(seconds) || seconds < 0) return "0:00";
    const minutes = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return minutes + ':' + (secs < 10 ? '0' : '') + secs;
}

function syncTransportUi() {
    const shuffleOn = Boolean(shuffleEnabled);
    const repeatOn = repeatMode !== 'off';
    const autoOn = Boolean(autoplayEnabled);

    shuffleButton?.classList.toggle('active', shuffleOn);
    shuffleButton?.setAttribute('aria-pressed', String(shuffleOn));
    shuffleButton?.setAttribute('title', shuffleOn ? 'Shuffle on' : 'Shuffle off');

    repeatButton?.classList.toggle('active', repeatOn);
    repeatButton?.setAttribute('aria-pressed', String(repeatOn));
    repeatButton?.setAttribute('data-mode', repeatMode);
    repeatButton?.setAttribute('title', 'Repeat: ' + repeatMode);
    repeatButton?.setAttribute('aria-label', repeatMode === 'one' ? 'Repeat one' : repeatMode === 'all' ? 'Repeat all' : 'Repeat off');

    autoplayToggle?.classList.toggle('active', autoOn);
    autoplayToggle?.setAttribute('aria-pressed', String(autoOn));
    autoplayToggle?.setAttribute('title', autoOn ? 'Continue after queue: on' : 'Continue after queue: off');

    document.querySelectorAll('.transport-mirror').forEach((btn) => {
        const id = btn.dataset.mirror;
        const source = document.getElementById(id);
        if (!source) return;
        btn.classList.toggle('active', source.classList.contains('active'));
        btn.setAttribute('aria-pressed', source.getAttribute('aria-pressed') || 'false');
        if (source.hasAttribute('data-mode')) btn.setAttribute('data-mode', source.getAttribute('data-mode'));
        btn.setAttribute('title', source.getAttribute('title') || '');
        btn.setAttribute('aria-label', source.getAttribute('aria-label') || btn.getAttribute('aria-label') || '');
    });

    const shuffleChip = document.getElementById('mode-shuffle-chip');
    const repeatChip = document.getElementById('mode-repeat-chip');
    const autoChip = document.getElementById('mode-autoplay-chip');
    if (shuffleChip) {
        shuffleChip.dataset.on = String(shuffleOn);
        shuffleChip.textContent = 'Shuffle';
    }
    if (repeatChip) {
        repeatChip.dataset.on = String(repeatOn);
        repeatChip.textContent = repeatMode === 'one' ? 'Repeat 1' : 'Repeat';
    }
    if (autoChip) {
        autoChip.dataset.on = String(autoOn);
        autoChip.textContent = 'Continue';
    }
}

function wireModeChipsOnce() {
    if (wireModeChipsOnce.done) return;
    wireModeChipsOnce.done = true;
    document.getElementById('mode-shuffle-chip')?.addEventListener('click', () => shuffleButton?.click());
    document.getElementById('mode-repeat-chip')?.addEventListener('click', () => repeatButton?.click());
    document.getElementById('mode-autoplay-chip')?.addEventListener('click', () => autoplayToggle?.click());
}

function toggleAutoplay() {
    autoplayEnabled = !autoplayEnabled;
    savePreference('autoplayEnabled', String(autoplayEnabled));
    syncTransportUi();
    showToast(autoplayEnabled ? 'Continue after queue on' : 'Continue after queue off');
}

// --- Chat Functions ---
function addChatMessage(sender, message, timestamp, isHostFlag) {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'chat-line';
    const who = document.createElement('span');
    who.className = 'who';
    who.textContent = (isHostFlag ? '★ ' : '') + sender + (timestamp ? ` ${timestamp}` : '');
    const body = document.createElement('span');
    body.textContent = message;
    messageDiv.append(who, body);
    chatContainer.appendChild(messageDiv);
    if (chatContainer.childElementCount > 100) chatContainer.firstElementChild.remove();
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

function updateParticipantsDisplay(host, guests, participants, hostId) {
    if (!participantsList) return;
    participantsList.innerHTML = '';
    let list = participants;
    if (!list) {
        list = [];
        if (host?.name) list.push({ name: host.name, role: 'host', id: hostId });
        for (const guest of guests || []) list.push({ name: guest.name, role: 'guest' });
    }
    if (participantCountEl) participantCountEl.textContent = String(list.length);
    for (const p of list) {
        const chip = document.createElement('span');
        const isRoomHost = p.role === 'host' || p.id === hostId;
        chip.className = 'participant-chip' + (isRoomHost ? ' host' : '');
        // Compact: name only; host gets a star so we never show "Host · Host".
        chip.textContent = isRoomHost ? `★ ${p.name}` : p.name;
        chip.title = isRoomHost ? `${p.name} (host)` : p.name;
        participantsList.appendChild(chip);
    }
}

function updateMediaSession(song) {
    if (!('mediaSession' in navigator) || !song) return;
    try {
        navigator.mediaSession.metadata = new MediaMetadata({
            title: song.title || 'JamSync',
            artist: song.artist || 'JamSync',
            artwork: song.thumbnail ? [{ src: song.thumbnail, sizes: '300x300', type: 'image/jpeg' }] : [],
        });
        navigator.mediaSession.playbackState = isPlaying ? 'playing' : 'paused';
    } catch {}
}

function updateMediaSessionPosition(current, duration) {
    if (!('mediaSession' in navigator) || !duration) return;
    try {
        navigator.mediaSession.setPositionState({ duration, playbackRate: 1, position: Math.min(current, duration) });
    } catch {}
}

function setupMediaSessionHandlers() {
    if (!('mediaSession' in navigator)) return;
    const set = (action, handler) => {
        try { navigator.mediaSession.setActionHandler(action, handler); } catch {}
    };
    set('play', () => { if (!isPlaying) togglePlayPause(); });
    set('pause', () => { if (isPlaying) togglePlayPause(); });
    set('previoustrack', () => playPreviousSong());
    set('nexttrack', () => playNextSong());
    set('seekto', (d) => { if (d.seekTime != null) seekTo(d.seekTime); });
}

function playPreviousSong() {
    if (!currentPlaylist.length) return;
    const currentId = audioPlayer.currentSong?.id;
    let idx = currentPlaylist.findIndex(s => s.id === currentId);
    if (audioPlayer.currentTime > 3) {
        seekTo(0);
        return;
    }
    idx = idx <= 0 ? (repeatMode === 'all' ? currentPlaylist.length - 1 : 0) : idx - 1;
    if (jamId) sendJam({ type: 'previous' });
    else playSong(currentPlaylist[idx]);
}

// --- Reconnection Logic ---
function attemptReconnect() {
    if (reconnectAttempts >= maxReconnectAttempts) {
        showToast('Could not reconnect to the jam room.');
        endJamSession();
        return;
    }

    reconnectContainer.classList.remove('hidden');
    jamStatusText.textContent = 'Reconnecting...';
    updateSyncStatus(false);

    const base = Math.min(1000 * Math.pow(2, reconnectAttempts), 30000);
    const delay = base * (0.7 + Math.random() * 0.6);
    reconnectAttempts++;
    reconnectTimeout = setTimeout(() => {
        connectWebSocket();
    }, delay);
}

function cancelReconnect() {
    if (reconnectTimeout) clearTimeout(reconnectTimeout);
    endJamSession();
}

// --- Heartbeat Mechanism ---
function startHeartbeat() {
    clearInterval(heartbeatInterval);
    heartbeatInterval = setInterval(() => {
        if (jamSocket && jamSocket.readyState === WebSocket.OPEN) {
            jamSocket.send(JSON.stringify({ type: "heartbeat" }));
        }
    }, 25000);
}

// --- Jam Session Functions ---
function openJamSetup(invite = null) {
    pendingJamInvite = invite;
    document.getElementById('jam-dialog-title').textContent = invite ? 'Join a jam' : 'Start a jam';
    jamNameSubmit.textContent = invite ? 'Join jam' : 'Start jam';
    jamName.value = loadPreference('jamsync-name') || (invite ? 'Guest' : 'Host');
    jamDialog.showModal();
    jamName.select();
}

async function startJamSession() {
    if (audioPlayer.currentSong?.source === 'local') resetPlayerUI();
    jamToggle.disabled = true;
    try {
        const roomName = document.getElementById('jam-room-name')?.value?.trim() || '';
        const privateRoom = Boolean(document.getElementById('jam-private')?.checked);
        const params = new URLSearchParams({
            name: username,
            room_name: roomName,
            private: privateRoom ? 'true' : 'false',
            control_mode: controlModeSelect?.value || 'collaborative',
            queue_mode: 'collaborative',
        });
        const response = await fetch('/create-jam?' + params);
        if (!response.ok) throw new Error('Failed to create jam session');
        const data = await response.json();
        jamId = data.jam_id;
        inviteToken = data.invite_token;
        participantId = data.host_id;
        isHost = true;
        if (jamCodeDisplay) jamCodeDisplay.textContent = data.code || '—';
        connectWebSocket();
    } catch (err) {
        console.error('Failed to start jam:', err);
        jamToggle.disabled = false;
        showToast('Could not start a jam. Please try again.');
    }
}

function setJamRoomVisible(inRoom) {
    document.getElementById('jam-room-panel')?.classList.toggle('hidden', !inRoom);
    document.getElementById('jam-join-panel')?.classList.toggle('hidden', inRoom);
    const roomMeta = document.getElementById('jam-room-meta');
    roomMeta?.classList.toggle('hidden', !inRoom);
    if (roomMeta) roomMeta.hidden = !inRoom;
    participantsContainer?.classList.add('hidden');
    if (participantsContainer) participantsContainer.hidden = true;
    chatSection?.classList.toggle('hidden', !inRoom);
    if (inRoom && chatSection && isDesktopSidePlayer()) chatSection.open = true;
    updateHomeJamBanner(inRoom);
}

function updateHomeJamBanner(inRoom = Boolean(jamId)) {
    const idle = document.getElementById('home-jam-idle');
    const active = document.getElementById('home-jam-active');
    idle?.classList.toggle('hidden', inRoom);
    if (idle) idle.hidden = inRoom;
    active?.classList.toggle('hidden', !inRoom);
    if (active) active.hidden = !inRoom;
    const label = document.getElementById('home-jam-label');
    const sub = document.getElementById('home-jam-sub');
    if (label) label.textContent = isHost ? 'Hosting' : 'In a jam';
    if (sub) {
        const code = jamCodeDisplay?.textContent;
        sub.textContent = code && code !== '—' ? code : '';
    }
}

function endJamSession() {
    if (jamSocket) {
        try { sendJam({ type: 'leave' }); jamSocket.close(1000); } catch (e) {}
        jamSocket = null;
    }
    clearInterval(syncInterval);
    syncInterval = null;
    clearInterval(heartbeatInterval);
    clearInterval(clockTimer);
    clearInterval(driftTimer);
    clearTimeout(scheduledPlayTimer);
    if (reconnectTimeout) clearTimeout(reconnectTimeout);
    jamToggle.textContent = 'Start';
    jamToggle.disabled = false;
    jamStatusText.textContent = 'Not in a room';
    if (jamSyncQuality) jamSyncQuality.textContent = 'Create or join a room';
    document.getElementById('jam-sync-meta')?.replaceChildren();
    const meta = document.getElementById('jam-sync-meta');
    if (meta) meta.hidden = true;
    chatContainer.replaceChildren();
    jamHostControls?.classList.add('hidden');
    jamGuestInfo?.classList.add('hidden');
    setJamRoomVisible(false);
    reconnectContainer.classList.add('hidden');
    isHost = false;
    jamId = null;
    inviteToken = null;
    participantId = null;
    reconnectAttempts = 0;
    wsHasConnectedBefore = false;
    isRotationMode = false;
    syncClient?.reset();
    updateSyncStatus(false);
    updateJamNowMeta();
    renderPlaylist();
    history.replaceState({}, '', location.pathname);
}

function joinJamSession(invite) {
    if (audioPlayer.currentSong?.source === 'local') resetPlayerUI();
    jamId = invite;
    isHost = false;
    connectWebSocket();
}

function scheduleSync() {
    clearInterval(syncInterval);
    syncInterval = jamId && isHost ? setInterval(sendPlayerStateUpdate, getSyncIntervalMs()) : null;
}

function updateRoomRole() {
    const inRoom = Boolean(jamId);
    setJamRoomVisible(inRoom);
    jamHostControls?.classList.toggle('hidden', !isHost);
    jamGuestInfo?.classList.toggle('hidden', isHost || !inRoom);
    if (jamGuestInfo && inRoom && !isHost) {
        jamGuestInfo.textContent = controlModeSelect?.value === 'host_only'
            ? 'Only the host can change tracks. Tap the room code to copy the invite.'
            : 'Tap the room code to copy the invite link.';
    }
    const roleBadge = document.getElementById('jam-role-badge');
    if (roleBadge) roleBadge.textContent = isHost ? 'Host' : 'Listener';
    if (inRoom) {
        jamStatusText.textContent = isHost ? 'Hosting' : 'In a jam';
        if (jamLinkInput && !jamLinkInput.value) {
            const url = new URL(location.href);
            url.search = '';
            url.searchParams.set('jam', jamId);
            if (inviteToken) url.searchParams.set('t', inviteToken);
            jamLinkInput.value = url.toString();
        }
    } else if (!jamStatusText.textContent || jamStatusText.textContent === 'Hosting' || jamStatusText.textContent === "Host's Jam" || jamStatusText.textContent === 'In a jam') {
        jamStatusText.textContent = 'Not in a room';
    }
    updateHomeJamBanner(inRoom);
    scheduleSync();
    renderPlaylist();
}

function connectWebSocket() {
    if (!jamId) {
        console.error("connectWebSocket called without a jamId.");
        return;
    }
    const proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
    const params = new URLSearchParams({ username });
    if (inviteToken) params.set('t', inviteToken);
    if (participantId) params.set('pid', participantId);
    const url = `${proto}${window.location.host}/ws/jam/${jamId}?${params}`;
    try {
        jamSocket = new WebSocket(url);
    } catch (err) {
        console.error("WebSocket connect failed", err);
        attemptReconnect();
        return;
    }
    const socket = jamSocket;

    jamSocket.onopen = () => {
        if (socket !== jamSocket) return;

        reconnectContainer.classList.add('hidden');
        reconnectAttempts = 0;
        if (isHost) {
            sendJam({
                type: "room_init",
                song: slimSong(audioPlayer.currentSong),
                playlist: currentPlaylist.map(slimSong),
                is_playing: isPlaying,
                position: audioPlayer.currentTime,
                volume: audioPlayer.volume
            });
        } else if (wsHasConnectedBefore) {
            sendJam({ type: 'sync_request' });
        }
        wsHasConnectedBefore = true;
        updateControlPermissions();

        jamToggle.textContent = 'Leave';
        jamToggle.disabled = false;
        updateRoomRole();
        chatSection.classList.remove('hidden');
        setJamRoomVisible(true);
        const inviteQs = inviteToken ? `&t=${encodeURIComponent(inviteToken)}` : '';
        jamLinkInput.value = `${window.location.origin}/?jam=${jamId}${inviteQs}`;
        updateSyncStatus(true);
        startHeartbeat();
        startClockSyncLoop();
    };

    jamSocket.onmessage = (event) => {
        if (socket !== jamSocket) return;
        let data;
        try {
            data = JSON.parse(event.data);
        } catch (error) {
            console.warn('Could not read jam update', error);
            return;
        }

        if (!data) return;
        switch (data.type) {
            case 'heartbeat':
                break;

            case 'clock_sync':
                syncClient?.clock.completeSample(data);
                updateSyncQualityUi();
                // Mode may flip jam-lite ↔ jam-full once RTT is known.
                scheduleSync();
                if (driftTimer) {
                    clearInterval(driftTimer);
                    driftTimer = setInterval(runDriftCorrection, getDriftIntervalMs());
                }
                break;

            case 'room_state':
                handleRoomState(data);
                break;

            case 'playback':
                applyAuthoritativePlayback(data.playback, data.actor);
                break;

            case 'prepare':
                if (data.track && !songsMatch(audioPlayer.currentSong, data.track)) {
                    beginRemoteSync();
                    try {
                        const track = normalizeSong(data.track);
                        if (isStreamTrack(track)) warmStream(track);
                        loadTrack(track, 0, false);
                    } finally { endRemoteSync(); }
                }
                sendJam({ type: 'ready', ready: true });
                preloadPlaylistBackground({ preferNext: true });
                break;

            case 'sync':
                if (!data.actor || data.actor !== username) handleSyncMessage(data);
                break;

            case 'song_change':
                if (data.actor && data.actor === username) break;
                handleSongChange(data);
                break;

            case 'playlist_update':
            case 'queue_update':
                currentPlaylist = (data.playlist || data.queue || []).map(normalizeSong);
                renderPlaylist();
                preloadPlaylistBackground({ preferNext: true });
                break;

            case 'initial_sync':
                isHost = !!data.you_are_host;
                updateRoomRole();
                handleInitialSync(data);
                updateParticipantsDisplay(data.host, data.guests);
                updateControlPermissions();
                break;

            case 'participants_update':
                updateParticipantsDisplay(data.host, data.guests, data.participants, data.host_id);
                break;

            case 'host_transfer':
                isHost = data.host_id === participantId;
                updateRoomRole();
                updateParticipantsDisplay(null, null, data.participants, data.host_id);
                showToast(isHost ? 'You are now the host' : 'Host transferred');
                break;

            case 'ready_status':
                updateParticipantsDisplay(null, null, data.participants);
                break;

            case 'chat_message':
                addChatMessage(data.sender, data.message, data.timestamp, data.is_host);
                break;

            case 'seek':
                if (data.actor && data.actor === username) break;
                if (data.position !== undefined) {
                    beginRemoteSync();
                    audioPlayer.currentTime = data.position;
                    endRemoteSync();
                }
                break;

            case 'error':
                if (data.code === 'forbidden') showToast('Only the host can do that');
                else if (data.code === 'rate_limited') showToast('Slow down…');
                break;

            case 'jam_ended':
                showToast("Jam ended: " + (data.reason || "Host disconnected") +
                    (String(data.reason || '').toLowerCase().includes('timeout') || String(data.reason || '').toLowerCase().includes('inactive')
                        ? ' Server may have restarted or gone idle — create or join again.'
                        : ''));
                endJamSession();
                break;
        }
    };

    jamSocket.onclose = (ev) => {
        if (socket !== jamSocket) return;

        if (ev.code === 1008) {
            showToast(ev.reason || "Could not join the room.");
            endJamSession();
        } else if (ev.code === 4000) {
            // Replaced by another tab/connection
            endJamSession();
        } else if (ev.code !== 1000 && jamId) {
            attemptReconnect();
        } else {
            endJamSession();
        }
    };

    jamSocket.onerror = (err) => {
        console.error("WS error", err);
    };
}

function handleRoomState(data) {
    isHost = !!data.you_are_host;
    if (data.you_id) participantId = data.you_id;
    if (data.code && jamCodeDisplay) jamCodeDisplay.textContent = data.code;
    if (data.invite_path) {
        jamLinkInput.value = `${window.location.origin}${data.invite_path}`;
        const t = new URLSearchParams(data.invite_path.split('?')[1] || '').get('t');
        if (t) inviteToken = t;
    }
    if (data.control_mode && controlModeSelect) controlModeSelect.value = data.control_mode;
    updateRoomRole();
    updateHomeJamBanner(true);
    if (data.queue) {
        currentPlaylist = data.queue.map(normalizeSong);
        renderPlaylist();
        preloadPlaylistBackground({ preferNext: false });
    }
    updateParticipantsDisplay(null, null, data.participants, data.host_id);
    if (data.playback) applyAuthoritativePlayback(data.playback, null);
    const hasPlaybackTrack = Boolean(data.playback?.track || data.playback?.song || audioPlayer.currentSong);
    if (isHost && !hasPlaybackTrack && currentPlaylist.length) {
        pickSongFromPlaylist();
    }
    preloadPlaylistBackground({ preferNext: true });
    updateControlPermissions();
    updateJamNowMeta();
    jamStatusText.textContent = data.name || (isHost ? 'Hosting' : 'In a jam');
}

// This function sends frequent player state updates to the server.
function sendPlayerStateUpdate() {
    if (!isPlaying || (!localSource && !ytReady) || pendingPlayback) return;
    broadcastPlaybackState();
}

function handleSyncMessage(data) {
    beginRemoteSync();
    try {
        if (data.song) {
            if (songsMatch(audioPlayer.currentSong, data.song)) {
                updateNowPlayingUI(normalizeSong(data.song));
                applyPlaybackState(data.is_playing, data.position, data.sent_at);
                return;
            }
            handleSongChange(data);
            return;
        }
        applyPlaybackState(data.is_playing, data.position, data.sent_at);

    } finally {
        endRemoteSync();
    }
}

async function handleSongChange(data) {
    if (!data.song) {
        resetPlayerUI();
        return;
    }
    const targetPos = data.position || 0;
    const shouldPlay = !!data.is_playing;
    const song = normalizeSong(data.song);

    if (songsMatch(audioPlayer.currentSong, song)) {
        beginRemoteSync();
        try {
            updateNowPlayingUI(song);
            applyPlaybackState(shouldPlay, targetPos, data.sent_at);
            renderPlaylist();
        } finally {
            endRemoteSync();
        }
        return;
    }

    try {
        showLoadingIndicator(true);
        if (isStreamTrack(song)) {
            try { await Promise.race([resolveStreamUrl(song), new Promise((r) => setTimeout(r, 200))]); } catch { /* continue */ }
        }
        loadTrack(song, targetPos, shouldPlay);
        setPlaying(shouldPlay);
        preloadPlaylistBackground({ preferNext: true });
    } catch (error) {
        console.error("Failed to load synced song:", error);
    } finally {
        showLoadingIndicator(false);
    }
}

function handleInitialSync(data) {
    if (data.playlist) {
        currentPlaylist = data.playlist.map(normalizeSong);
        renderPlaylist();
        preloadPlaylistBackground({ preferNext: true });
    }
    if (data.current_song) {
        beginRemoteSync();
        try {
            if (songsMatch(audioPlayer.currentSong, data.current_song)) {
                updateNowPlayingUI(normalizeSong(data.current_song));
                applyPlaybackState(data.is_playing, data.position, data.sent_at);
            } else {
                handleSongChange({
                    song: data.current_song,
                    is_playing: data.is_playing,
                    position: data.position
                });
            }
        } finally {
            endRemoteSync();
        }
    }
}

function syncPlaylistWithServer() {
    if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
        sendJam({ type: 'playlist_update', playlist: currentPlaylist.map(slimSong) });
    }
}

function trackButton(item, onPlay) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'track-hit';
    button.innerHTML = '<span class="track-art"><i class="fa-music"></i><img alt="" loading="lazy" decoding="async"></span><span class="meta"><strong></strong><small></small></span>';
    const title = item.title || 'YouTube track';
    button.querySelector('strong').textContent = title;
    button.querySelector('small').textContent = item.artist || 'YouTube';
    button.setAttribute('aria-label', 'Play ' + title);
    const image = button.querySelector('img');
    const vid = getVideoIdFromSong(item);
    if (vid || item.thumbnail) {
        image.src = vid ? thumbUrl(vid) : item.thumbnail;
        image.addEventListener('error', () => { image.hidden = true; }, { once: true });
    } else image.hidden = true;
    const song = normalizeSong(item);
    button.addEventListener('pointerdown', () => warmStream(song), { passive: true });
    button.addEventListener('click', onPlay);
    return button;
}

function trackAction(icon, label, onClick) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'ctrl-btn';
    button.innerHTML = '<i class="' + icon + '"></i>';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.addEventListener('click', onClick);
    return button;
}

function renderJamQueue() {
    const jamQueueList = document.getElementById('jam-queue-list');
    const jamQueueCount = document.getElementById('jam-queue-count');
    const jamNowStrip = document.getElementById('jam-now-strip');
    const jamNowStripTitle = document.getElementById('jam-now-strip-title');
    if (!jamQueueList) return;

    const currentId = audioPlayer.currentSong?.id;
    const currentIndex = currentPlaylist.findIndex((song) => song.id === currentId);
    if (jamQueueCount) jamQueueCount.textContent = String(currentPlaylist.length);

    if (jamNowStrip && jamNowStripTitle) {
        if (audioPlayer.currentSong) {
            jamNowStrip.hidden = false;
            jamNowStripTitle.textContent = audioPlayer.currentSong.title || 'Now playing';
        } else {
            jamNowStrip.hidden = true;
            jamNowStripTitle.textContent = '—';
        }
    }

    jamQueueList.replaceChildren();
    if (!currentPlaylist.length) {
        const empty = document.createElement('li');
        empty.className = 'empty-state jam-queue-empty';
        empty.textContent = 'Playlist is empty.';
        const add = document.createElement('button');
        add.type = 'button';
        add.className = 'action-btn btn-primary';
        add.textContent = 'Add the first track';
        add.addEventListener('click', () => {
            openUnifiedSearchModal();
            showToast('Search a song — it syncs to everyone’s jam playlist');
        });
        empty.append(document.createElement('br'), add);
        jamQueueList.append(empty);
        return;
    }

    currentPlaylist.forEach((song, index) => {
        const row = document.createElement('li');
        const isCurrent = index === currentIndex;
        row.className = 'playlist-item' + (isCurrent ? ' current-song' : '');
        const rank = document.createElement('span');
        rank.className = 'queue-index';
        rank.textContent = isCurrent ? '▶' : String(index + 1);
        const playBtn = trackButton(song, () => {
            if (jamId && !isHost && audioPlayer.currentSong) {
                showToast('Ask the host to change the track, or wait for the queue');
                return;
            }
            isRotationMode = false;
            playSong(song);
        });
        const metaSmall = playBtn.querySelector('small');
        if (metaSmall) {
            metaSmall.textContent = `${song.artist || 'Unknown'} · ${sourceLabel(song)}`;
        }
        const actions = document.createElement('div');
        actions.className = 'jam-queue-row-actions';
        const remove = trackAction('fa-times', 'Remove ' + song.title, () => removeSongFromPlaylist(song.id));
        actions.append(remove);
        row.append(rank, playBtn, actions);
        jamQueueList.append(row);
    });
}

function renderPlaylist() {
    const currentId = audioPlayer.currentSong?.id;
    currentSongIndex = currentPlaylist.findIndex(song => song.id === currentId);
    const upcoming = currentPlaylist.slice(Math.max(0, currentSongIndex + 1));
    if (queueCountBadge) queueCountBadge.textContent = String(upcoming.length);
    const songs = currentPlaylist.map((song, index) => ({ song, index }));
    for (const [container, entries] of [
        [playlistContainer, songs],
        [playerQueueContainer, songs.slice(currentSongIndex + 1, currentSongIndex + 5)]
    ]) {
        if (!container) continue;
        container.replaceChildren();
        if (!entries.length) {
            const empty = document.createElement('li');
            empty.className = 'empty-state';
            empty.textContent = currentPlaylist.length ? 'No upcoming tracks.' : 'Your queue is empty.';
            if (!currentPlaylist.length && container === playlistContainer) {
                const search = document.createElement('button');
                search.type = 'button';
                search.className = 'action-btn btn-primary';
                search.textContent = 'Search for tracks';
                search.addEventListener('click', openUnifiedSearchModal);
                empty.append(search);
            }
            container.append(empty);
        }
        for (const { song, index } of entries) {
            const row = document.createElement('li');
            row.className = 'playlist-item' + (index === currentSongIndex ? ' current-song' : '');
            row.append(trackButton(song, () => {
                isRotationMode = false;
                playSong(song);
            }), trackAction('fa-times', 'Remove ' + song.title, () => removeSongFromPlaylist(song.id)));
            container.append(row);
        }
    }
    if (managePlaylistButton) managePlaylistButton.disabled = currentPlaylist.length === 0;
    if (nextButton) nextButton.disabled = currentPlaylist.length === 0;
    renderJamQueue();
}

function addSongsToPlaylist(songs) {
    const queued = new Set(currentPlaylist.map(song => song.id));
    const added = [];
    for (const item of songs) {
        const song = normalizeSong(item);
        if (queued.has(song.id)) continue;
        queued.add(song.id);
        added.push(song);
    }
    if (!added.length) return 0;
    isRotationMode = false;
    const wasEmpty = !audioPlayer.currentSong;
    currentPlaylist.push(...added);
    renderPlaylist();
    syncPlaylistWithServer();
    // Background-load new queue items (streams + art) without blocking UI.
    added.forEach((song, index) => setTimeout(() => warmStream(song), index * 80));
    preloadPlaylistBackground({ preferNext: true, force: true });
    if (wasEmpty) pickSongFromPlaylist();
    return added.length;
}

function addSongToPlaylist(song) {
    return addSongsToPlaylist([song]) > 0;
}

const SAVED_PLAYLISTS_KEY = 'jamsync-named-playlists';
let namedPlaylistsCache = null;

function loadNamedPlaylists() {
    if (namedPlaylistsCache) return namedPlaylistsCache;
    try {
        const raw = JSON.parse(localStorage.getItem(SAVED_PLAYLISTS_KEY) || '[]');
        namedPlaylistsCache = Array.isArray(raw) ? raw : [];
    } catch {
        namedPlaylistsCache = [];
    }
    return namedPlaylistsCache;
}

function persistNamedPlaylists(list) {
    const trimmed = (list || []).slice(0, 40).map((pl) => ({
        id: pl.id,
        name: String(pl.name || 'Playlist').slice(0, 80),
        source: pl.source || 'manual',
        externalId: pl.externalId || null,
        updatedAt: pl.updatedAt || Date.now(),
        tracks: (pl.tracks || []).slice(0, 80).map((t) => {
            const song = normalizeSong(t);
            return slimSong(song) || song;
        }).filter(Boolean),
    }));
    namedPlaylistsCache = trimmed;
    try { localStorage.setItem(SAVED_PLAYLISTS_KEY, JSON.stringify(trimmed)); } catch { /* quota */ }
    // Durable cache for instant replay across sessions.
    trimmed.forEach((pl) => {
        window.JamSyncStorage?.putPlaylist?.(pl).catch(() => {});
    });
    return trimmed;
}

function saveNamedPlaylist(name, tracks, meta = {}) {
    const list = loadNamedPlaylists().slice();
    const id = meta.id || (`pl_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`);
    const existing = meta.replaceId ? list.findIndex((p) => p.id === meta.replaceId) : -1;
    const normalizedTracks = (tracks || []).map((t) => {
        const song = normalizeSong(t);
        return slimSong(song) || song;
    }).filter(Boolean);
    const entry = {
        id,
        name: String(name || 'Playlist').trim().slice(0, 80) || 'Playlist',
        source: meta.source || 'manual',
        externalId: meta.externalId || null,
        updatedAt: Date.now(),
        tracks: normalizedTracks,
    };
    if (existing >= 0) list[existing] = entry;
    else list.unshift(entry);
    persistNamedPlaylists(list);
    cacheTracksForPlayback(normalizedTracks);
    return entry;
}

function deleteNamedPlaylist(id) {
    persistNamedPlaylists(loadNamedPlaylists().filter((p) => p.id !== id));
    window.JamSyncStorage?.deletePlaylist?.(id).catch(() => {});
}

async function hydratePlaylistsFromCache() {
    try {
        const fromDb = await window.JamSyncStorage?.listPlaylists?.();
        if (fromDb?.length) {
            namedPlaylistsCache = fromDb;
            try { localStorage.setItem(SAVED_PLAYLISTS_KEY, JSON.stringify(fromDb)); } catch { /* ignore */ }
            renderSavedPlaylists();
            // Warm first tracks of each playlist for direct play.
            fromDb.slice(0, 6).forEach((pl) => cacheTracksForPlayback((pl.tracks || []).slice(0, 4)));
            return;
        }
    } catch { /* fall through */ }
    const local = loadNamedPlaylists();
    if (local.length) {
        persistNamedPlaylists(local);
        local.slice(0, 6).forEach((pl) => cacheTracksForPlayback((pl.tracks || []).slice(0, 4)));
    }
    renderSavedPlaylists();
}

async function playNamedPlaylist(playlist, { enqueueOnly = false } = {}) {
    let tracks = (playlist.tracks || []).map(normalizeSong).filter((t) => t?.id);
    if (!tracks.length) {
        showToast('This playlist is empty');
        return;
    }
    // Merge any cached stream URLs so HTML5 tracks start immediately.
    tracks = await Promise.all(tracks.map(async (song) => {
        if (!isStreamTrack(song)) return song;
        try {
            const cached = await window.JamSyncStorage?.getStreamUrl?.(song.id);
            if (cached) {
                song.audio_url = cached;
                streamUrlCache.set(song.id, { url: cached, expires: Date.now() + 6 * 60 * 60 * 1000 });
            }
        } catch { /* ignore */ }
        return song;
    }));
    if (!enqueueOnly) {
        currentPlaylist = [];
        currentSongIndex = -1;
    }
    const added = addSongsToPlaylist(tracks);
    if (!enqueueOnly && currentPlaylist[0]) {
        isRotationMode = false;
        playSong(currentPlaylist[0]);
    }
    showToast(added
        ? (enqueueOnly ? `Added ${added} tracks` : `Playing ${playlist.name}`)
        : 'Tracks already in the queue');
    preloadPlaylistBackground({ preferNext: true, force: true });
    cacheTracksForPlayback(tracks.slice(0, 8));
}

async function startJamWithPlaylist(playlist) {
    const tracks = (playlist?.tracks || []).map(normalizeSong).filter((t) => t?.id);
    if (!tracks.length) {
        showToast('Add songs to this playlist first');
        switchTab('search');
        return;
    }
    if (jamId) {
        await playNamedPlaylist(playlist);
        showToast('Loaded playlist into this jam');
        switchTab('jam');
        return;
    }
    // Load into local queue/cache first so room_init shares it with guests.
    await playNamedPlaylist(playlist);
    openJamSetup(null);
    showToast('Starting jam with “' + (playlist.name || 'playlist') + '”');
}

function renderSavedPlaylists() {
    const panel = document.getElementById('saved-playlists-panel');
    const listEl = document.getElementById('saved-playlists-list');
    if (!panel || !listEl) return;
    const playlists = loadNamedPlaylists();
    panel.hidden = playlists.length === 0;
    listEl.replaceChildren();
    for (const pl of playlists) {
        const row = document.createElement('li');
        row.className = 'saved-playlist-row';
        const meta = document.createElement('button');
        meta.type = 'button';
        meta.className = 'saved-playlist-meta track-hit';
        meta.innerHTML = '<strong></strong><small></small>';
        meta.querySelector('strong').textContent = pl.name;
        const trackCount = (pl.tracks || []).length;
        const streamCount = (pl.tracks || []).filter((t) => isStreamTrack(t)).length;
        const cacheNote = streamCount
            ? ` · ${streamCount} ready to stream`
            : (pl.source === 'youtube' ? ' · YouTube' : ' · saved offline');
        meta.querySelector('small').textContent = `${trackCount} track${trackCount === 1 ? '' : 's'}${cacheNote}`;
        meta.addEventListener('click', () => { playNamedPlaylist(pl); });
        const actions = document.createElement('div');
        actions.className = 'saved-playlist-actions';
        const jamBtn = trackAction('fa-users', 'Start jam with ' + pl.name, () => {
            startJamWithPlaylist(pl);
        });
        const saveQueueBtn = trackAction('fa-plus', 'Add current queue into ' + pl.name, () => {
            if (!currentPlaylist.length) {
                showToast('Queue is empty');
                return;
            }
            const merged = [...(pl.tracks || [])];
            const seen = new Set(merged.map((t) => t.id));
            for (const song of currentPlaylist) {
                const n = normalizeSong(song);
                if (!n?.id || seen.has(n.id)) continue;
                seen.add(n.id);
                merged.push(slimSong(n) || n);
            }
            saveNamedPlaylist(pl.name, merged, { replaceId: pl.id, id: pl.id, source: pl.source || 'manual' });
            renderSavedPlaylists();
            showToast('Queue saved into “' + pl.name + '”');
        });
        actions.append(
            jamBtn,
            saveQueueBtn,
            trackAction('fa-plus', 'Play ' + pl.name + ' in queue', () => { playNamedPlaylist(pl, { enqueueOnly: true }); }),
            trackAction('fa-times', 'Delete ' + pl.name, () => {
                deleteNamedPlaylist(pl.id);
                renderSavedPlaylists();
                showToast('Playlist removed');
            }),
        );
        row.append(meta, actions);
        listEl.append(row);
    }
}

async function importPlaylistsFromText(text) {
    const status = document.getElementById('playlist-import-status');
    const submit = document.getElementById('playlist-import-submit');
    if (status) {
        status.hidden = false;
        status.textContent = 'Fetching playlists…';
    }
    if (submit) submit.disabled = true;
    try {
        const payload = await fetchJson('/music/playlists/import', {
            method: 'POST',
            body: { text },
            retries: 0,
            timeoutMs: 28000,
        });
        let saved = 0;
        let tracks = 0;
        for (const item of payload.playlists || []) {
            if (!item?.results?.length) continue;
            const songs = item.results.map(normalizeSong);
            saveNamedPlaylist(item.title || 'Imported playlist', songs, {
                source: item.source || 'youtube',
                externalId: item.id,
            });
            saved += 1;
            tracks += songs.length;
            songs.slice(0, 3).forEach((song, i) => setTimeout(() => warmStream(song), i * 60));
        }
        renderSavedPlaylists();
        const failed = (payload.playlists || []).filter((p) => p.error || !p.count).length;
        if (status) {
            status.textContent = saved
                ? `Saved ${saved} playlist${saved === 1 ? '' : 's'} · ${tracks} tracks${failed ? ` · ${failed} failed` : ''}`
                : 'No tracks found in those links';
        }
        if (saved) showToast(`Imported ${saved} playlist${saved === 1 ? '' : 's'}`);
        else showToast('Could not import those playlists');
        return saved;
    } finally {
        if (submit) submit.disabled = false;
    }
}

function removeSongFromPlaylist(songId) {
    const idx = currentPlaylist.findIndex(s => s.id === songId);
    if (idx === -1) return;

    const isRemovingCurrent = (currentSongIndex === idx);
    currentPlaylist.splice(idx, 1);

    if (isRemovingCurrent) {
        pauseSong();
        if (currentPlaylist.length > 0) {
            currentSongIndex = idx % currentPlaylist.length;
            playSong(currentPlaylist[currentSongIndex]);
        } else {
            currentSongIndex = -1;
            resetPlayerUI();
            broadcastEmptyTrack();
        }
    } else if (currentSongIndex > idx) {
        currentSongIndex--;
    }

    renderPlaylist();
    syncPlaylistWithServer();
}

function playNextSong() {
    if (!currentPlaylist.length) { resetPlayerUI(); return; }
    isRotationMode = false;
    playNextSkippingFailed();
    renderPlaylist();
}

async function playRandomByLanguage() {
    if (!trendingSongs.length) {
        showToast('Wait for free tracks to load or search Audius.');
        return;
    }
    const shuffled = trendingSongs.filter(song => {
        if (isStreamTrack(song)) return true;
        return song.video_id && !failedVideoIds.has(song.video_id);
    });
    if (!shuffled.length) {
        showToast('No playable tracks are available. Try Search → Audius.');
        return;
    }
    for (let index = shuffled.length - 1; index > 0; index--) {
        const swap = Math.floor(Math.random() * (index + 1));
        [shuffled[index], shuffled[swap]] = [shuffled[swap], shuffled[index]];
    }
    const existing = new Set(shuffled.map(song => song.id));
    currentPlaylist = [...shuffled, ...currentPlaylist.filter(song => !existing.has(song.id))];
    isRotationMode = true;
    renderPlaylist();
    syncPlaylistWithServer();
    await playSong(shuffled[0]);
}

function playNextAndRotate() {
    playNextSkippingFailed();
}

/** Remove a finished track from the live queue (repeat off only). Returns next index to play. */
function consumeFinishedPlaylistTrack(finishedId) {
    if (repeatMode !== 'off' || !finishedId) return -1;
    const idx = currentPlaylist.findIndex((song) => song.id === finishedId);
    if (idx < 0) return -1;
    currentPlaylist.splice(idx, 1);
    if (currentSongIndex > idx) currentSongIndex -= 1;
    else if (currentSongIndex === idx) {
        currentSongIndex = currentPlaylist.length ? Math.min(idx, currentPlaylist.length - 1) : -1;
    }
    renderPlaylist();
    return currentPlaylist.length ? Math.min(idx, currentPlaylist.length - 1) : -1;
}

function handleTrackEnded() {
    if (repeatMode === 'one' && audioPlayer.currentSong) {
        seekTo(0);
        audioPlayer.play().catch(() => {});
        setPlaying(true);
        broadcastPlaybackState();
        return;
    }
    if (!currentPlaylist.length) {
        pauseSong();
        return;
    }
    if (isRotationMode) {
        playNextAndRotate();
        return;
    }

    const finished = audioPlayer.currentSong;
    const finishedId = finished?.id;

    // Jam: only the host reports end so collaborative rooms don't double-advance.
    if (jamId && jamSocket && jamSocket.readyState === WebSocket.OPEN) {
        if (isHost) {
            if (repeatMode === 'off' && finishedId) consumeFinishedPlaylistTrack(finishedId);
            sendJam({ type: 'song_ended', video_id: trackSyncId(finished) });
        }
        return;
    }

    // Solo: drop completed tracks so the playlist only shows what's left.
    if (repeatMode === 'off' && finishedId) {
        const nextIdx = consumeFinishedPlaylistTrack(finishedId);
        if (nextIdx < 0) {
            if (autoplayEnabled && trendingSongs.length) {
                isRotationMode = true;
                playRandomByLanguage();
                return;
            }
            pauseSong();
            setPlaybackStatus('Queue finished');
            resetPlayerUI();
            return;
        }
        playSong(currentPlaylist[nextIdx]);
        return;
    }

    // Repeat all: keep tracks and wrap.
    const idx = currentPlaylist.findIndex((song) => song.id === finishedId);
    const from = idx >= 0 ? idx : currentSongIndex;
    const nextIdx = nextQueueIndex(from, { allowWrap: true });
    if (nextIdx < 0) {
        if (autoplayEnabled && trendingSongs.length) {
            isRotationMode = true;
            playRandomByLanguage();
            return;
        }
        pauseSong();
        setPlaybackStatus('Queue finished');
        return;
    }
    playSong(currentPlaylist[nextIdx]);
}

function clearPlaylist() {
    if (!currentPlaylist.length) return;
    isRotationMode = false;
    currentPlaylist = [];
    currentSongIndex = -1;
    resetPlayerUI();
    syncPlaylistWithServer();
    broadcastEmptyTrack();
}

function broadcastEmptyTrack() {
    if (jamSocket?.readyState === WebSocket.OPEN) {
        sendJam({ type: 'song_change', song: null, is_playing: false, position: 0, schedule: false });
    }
}

function toggleManagePlaylist() {
    if (!currentPlaylist.length) { showToast('Queue is empty'); return; }
    if (confirm('Clear entire queue?')) clearPlaylist();
}

function loadTrendingFromCache() {
    try {
        const cached = JSON.parse(loadPreference(TRENDING_CACHE_KEY));
        if (cached?.results?.length && Date.now() - cached.savedAt < 600000) return cached;
    } catch { /* A cache miss is safe. */ }
    return null;
}

function saveTrendingCache(results, label) {
    savePreference(TRENDING_CACHE_KEY, JSON.stringify({ results, label, savedAt: Date.now() }));
}

function highlightTrendingTrack() {
    const current = audioPlayer.currentSong;
    const syncId = current ? trackSyncId(current) : null;
    for (const row of trendingGrid.children) {
        const match = !!syncId && (row.dataset.trackId === syncId
            || (current?.video_id && row.dataset.videoId === current.video_id));
        row.classList.toggle('current-song', match);
    }
}

function renderTrendingResults(results, label) {
    trendingGrid.replaceChildren();
    const title = document.getElementById('trending-title');
    if (title) title.textContent = label || 'Telugu picks';
    trendingSongs = [];
    const fragment = document.createDocumentFragment();
    results.forEach((item, index) => {
        const song = normalizeSong(item);
        if (!song?.id) return;
        if (!isStreamTrack(song) && !getVideoIdFromSong(song)) return;
        trendingSongs.push(song);
        const row = document.createElement('div');
        row.className = 'playlist-item';
        row.dataset.trackId = trackSyncId(song) || '';
        if (song.video_id) row.dataset.videoId = song.video_id;
        const rank = document.createElement('span');
        rank.className = 'queue-index';
        rank.textContent = index + 1;
        const duration = document.createElement('span');
        duration.className = 'track-duration';
        duration.textContent = song.duration ? formatTime(song.duration) : '—';
        row.append(rank, trackButton(song, () => {
            addSongToPlaylist(song);
            isRotationMode = false;
            playSong(song);
        }), duration, trackAction('fa-plus', 'Add ' + song.title + ' to queue', () => {
            if (addSongToPlaylist(song)) showToast(jamId ? 'Added to jam playlist' : 'Added to queue');
            else showToast(jamId ? 'Already in the jam playlist' : 'Already in your queue');
        }));
        fragment.append(row);
    });
    trendingGrid.append(fragment);
    playRandomButton.disabled = trendingSongs.length === 0;
    highlightTrendingTrack();
    // Warm the first few streams so the initial tap starts sooner.
    trendingSongs.slice(0, 3).forEach((song, index) => {
        setTimeout(() => warmStream(song), index * 120);
    });
}

async function loadTrending() {
    const cached = loadTrendingFromCache();
    if (cached) renderTrendingResults(cached.results, cached.label);
    try {
        const data = await fetchJson('/music/trending?source=audius&lang=te&limit=12', { retries: 0, timeoutMs: 12000 });
        if (data.results?.length) {
            saveTrendingCache(data.results, data.language_label || 'Telugu picks');
            renderTrendingResults(data.results, data.language_label || 'Telugu picks');
        } else if (!cached) throw new Error('No results');
    } catch {
        if (!cached) {
            trendingGrid.innerHTML = '<p class="empty-state">Telugu picks are temporarily unavailable. Search Audius for “telugu”, or import local files in Library.</p>';
            const retry = document.createElement('button');
            retry.type = 'button';
            retry.className = 'action-btn btn-secondary';
            retry.textContent = 'Retry';
            retry.addEventListener('click', () => {
                retry.disabled = true;
                trendingGrid.setAttribute('aria-busy', 'true');
                loadTrending();
            });
            trendingGrid.firstElementChild.append(document.createElement('br'), retry);
        }
    } finally {
        trendingGrid.setAttribute('aria-busy', 'false');
    }
}

function resetPlayerUI() {
    pendingPlayback = null;
    releaseLocalTrack();
    setYouTubeVisible(false);
    audioPlayer.currentSong = null;
    if (ytPlayer && ytReady) ytPlayer.stopVideo();
    progressBar.value = 0;
    progressBar.disabled = true;
    playPauseButton.disabled = true;
    rewindButton.disabled = forwardButton.disabled = true;
    currentTimeSpan.textContent = totalTimeSpan.textContent = '0:00';
    trackTitle.textContent = barTitle.textContent = 'Nothing playing';
    artistName.textContent = 'Choose a track from Discover or Search.';
    barArtist.textContent = 'Select a track to play';
    setArtwork(albumArt);
    setArtwork(barArt);
    setPlaybackStatus();
    setPlaying(false);
    renderPlaylist();
    highlightTrendingTrack();
    document.dispatchEvent(new Event('jamsync:track'));
}

// --- YouTube: search metadata only, playback via IFrame API in browser ---
async function searchYouTube(query) {
    const data = await fetchJson(`/youtube/search?query=${encodeURIComponent(query)}`, { retries: 0, timeoutMs: 10000 });
    return data.results || [];
}

function showLoadingIndicator(show) {
    setPlaybackStatus(show ? 'Loading audio…' : '');
}

function openUnifiedSearchModal() {
    switchTab('search');
    unifiedSearchInput?.focus();
}

function closeUnifiedSearchModal() {
    /* Search is a page now */
}

function rememberSearch(query) {
    try {
        const key = 'jamsync-recent-searches';
        const items = JSON.parse(localStorage.getItem(key) || '[]').filter(x => x !== query);
        items.unshift(query);
        localStorage.setItem(key, JSON.stringify(items.slice(0, 8)));
        renderRecentSearches();
    } catch {}
}

function renderRecentSearches() {
    const el = document.getElementById('recent-searches');
    if (!el) return;
    let items = [];
    try { items = JSON.parse(localStorage.getItem('jamsync-recent-searches') || '[]'); } catch {}
    el.hidden = !items.length;
    el.replaceChildren();
    for (const q of items) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = q;
        btn.addEventListener('click', () => {
            unifiedSearchInput.value = q;
            performUnifiedSearch();
        });
        el.append(btn);
    }
}

async function getLinkedTrack(vid) {
    const known = trendingSongs.find(song => song.video_id === vid) || currentPlaylist.find(song => song.video_id === vid);
    if (known) return known;
    try {
        return await fetchJson('/youtube/meta/' + vid, { retries: 0, timeoutMs: 2500 });
    } catch {
        return { id: vid, video_id: vid, title: 'YouTube video', artist: 'YouTube' };
    }
}

async function searchFreeCatalog(query) {
    const payload = await fetchJson(
        '/music/search?' + new URLSearchParams({ source: 'free', query, limit: '8' }),
        { retries: 0, timeoutMs: 12000 }
    );
    return payload.results || [];
}

function sourceLabel(song) {
    const source = song?.source || 'youtube';
    if (source === 'youtube') return 'YouTube';
    if (source === 'audius') return 'Audius';
    if (source === 'jamendo') return 'Jamendo';
    if (source === 'archive') return 'Archive';
    return source;
}

function titleMatchesQuery(track, query) {
    const needle = String(query || '').toLowerCase().trim();
    if (!needle) return false;
    const hay = `${track?.title || ''} ${track?.artist || ''}`.toLowerCase();
    const words = needle.split(/\s+/).filter((w) => w.length > 2);
    if (!words.length) return hay.includes(needle);
    const hits = words.filter((w) => hay.includes(w)).length;
    return hits >= Math.min(2, words.length) || hay.includes(needle);
}

function mergeSearchResults(youtubeResults, freeResults, query) {
    const seen = new Set();
    const out = [];
    const push = (item) => {
        const song = normalizeSong(item);
        if (!song?.id || seen.has(song.id)) return;
        seen.add(song.id);
        out.push(song);
    };
    // YouTube first (best coverage for Telugu/film titles), then matching free streams.
    for (const item of youtubeResults || []) push(item);
    for (const item of freeResults || []) {
        if (titleMatchesQuery(item, query)) push(item);
    }
    // If YouTube failed entirely, still show free results.
    if (!out.length) {
        for (const item of freeResults || []) push(item);
    }
    return out.slice(0, 16);
}

function renderSearchResultRows(results, { importing = false, pendingSave = null } = {}) {
    unifiedSearchResults.replaceChildren();
    if (!results.length) {
        unifiedSearchResults.innerHTML = '<p class="empty-state">No tracks found. Try another search or paste a link.</p>';
        return;
    }
    if (importing) {
        const actions = document.createElement('div');
        actions.className = 'playlist-tools';
        const addAll = document.createElement('button');
        addAll.type = 'button';
        addAll.className = 'action-btn btn-primary';
        addAll.textContent = `Add ${results.length} to queue`;
        addAll.addEventListener('click', () => {
            const added = addSongsToPlaylist(results);
            if (added) showToast(jamId ? `Added ${added} tracks to the jam playlist` : `Added ${added} tracks to the queue.`);
            else showToast(jamId ? 'These tracks are already in the jam playlist.' : 'These tracks are already in the queue.');
            switchTab('playlist');
        });
        actions.append(addAll);
        if (pendingSave?.results?.length) {
            const saveBtn = document.createElement('button');
            saveBtn.type = 'button';
            saveBtn.className = 'action-btn btn-secondary';
            saveBtn.textContent = 'Save playlist';
            saveBtn.addEventListener('click', () => {
                saveNamedPlaylist(pendingSave.title || 'Imported playlist', pendingSave.results, {
                    source: pendingSave.source || 'youtube',
                    externalId: pendingSave.id,
                });
                showToast('Playlist saved');
                renderSavedPlaylists();
                switchTab('playlist');
            });
            actions.append(saveBtn);
        }
        unifiedSearchResults.append(actions);
    }
    for (const item of results) {
        const song = normalizeSong(item);
        const row = document.createElement('div');
        row.className = 'playlist-item';
        const add = trackAction('fa-plus', 'Add ' + song.title + ' to queue', () => {
            addSongToPlaylist(song);
            add.disabled = true;
            add.firstElementChild.className = 'fa-check';
            add.setAttribute('aria-label', 'In queue');
        });
        if (currentPlaylist.some(existing => existing.id === song.id)) {
            add.disabled = true;
            add.firstElementChild.className = 'fa-check';
            add.setAttribute('aria-label', 'In queue');
        }
        const playBtn = trackButton(song, () => {
            addSongToPlaylist(song);
            playSong(song);
        });
        const metaSmall = playBtn.querySelector('small');
        if (metaSmall) {
            const artist = song.artist || sourceLabel(song);
            metaSmall.textContent = `${artist} · ${sourceLabel(song)}`;
        }
        row.append(playBtn, add);
        unifiedSearchResults.append(row);
    }
}

async function performUnifiedSearch() {
    const query = unifiedSearchInput.value.trim();
    if (!query) return;
    const request = ++searchRequest;
    unifiedSearchResults.innerHTML = '<p class="empty-state">Searching…</p>';
    try {
        const link = /^https?:[/][/]/i.test(query) ? new URL(query) : null;
        const vid = extractYouTubeVideoId(query);
        const importing = link && (!vid || link.searchParams.has('list'));
        if (!link && !vid && query.length > 240) throw new Error('Enter a song name under 241 characters.');
        let results = [];
        let pendingSave = null;
        if (importing) {
            const payload = await fetchJson('/music/playlist?link=' + encodeURIComponent(query), {
                retries: 1,
                timeoutMs: 18000,
            });
            results = (payload.results || []).map((item) => normalizeSong(item));
            if (results.length) {
                pendingSave = {
                    title: payload.title || 'Imported playlist',
                    results,
                    source: payload.source || 'youtube',
                    id: payload.id,
                };
            }
        } else if (vid) {
            results = [normalizeSong(await getLinkedTrack(vid))];
        } else {
            // Progressive: paint YouTube as soon as it returns, then merge free streams.
            let youtubeResults = [];
            let freeResults = [];
            const ytPromise = searchYouTube(query).then((rows) => {
                youtubeResults = rows || [];
                if (request !== searchRequest) return;
                results = mergeSearchResults(youtubeResults, freeResults, query);
                rememberSearch(query);
                renderSearchResultRows(results);
                const note = document.createElement('p');
                note.className = 'muted search-progress';
                note.textContent = 'Checking free streams…';
                unifiedSearchResults.prepend(note);
            });
            const freePromise = searchFreeCatalog(query).then((rows) => {
                freeResults = rows || [];
            });
            const settled = await Promise.allSettled([ytPromise, freePromise]);
            if (request !== searchRequest) return;
            if (settled[0].status === 'rejected' && settled[1].status === 'rejected') {
                throw settled[0].reason || settled[1].reason || new Error('Search failed');
            }
            if (settled[0].status === 'rejected') youtubeResults = [];
            results = mergeSearchResults(youtubeResults, freeResults, query);
        }
        if (request !== searchRequest) return;
        rememberSearch(query);
        renderSearchResultRows(results, { importing, pendingSave });
    } catch (error) {
        if (request !== searchRequest) return;
        const message = document.createElement('p');
        message.className = 'empty-state';
        message.textContent = error.name === 'AbortError' ? 'The music provider timed out. Try again.'
            : error.message || 'Search is temporarily unavailable.';
        unifiedSearchResults.replaceChildren(message);
    }
}

playPauseButton.addEventListener('click', togglePlayPause);

function seekTo(time) {
    if (!audioPlayer.duration) return;
    const position = Math.min(audioPlayer.duration, Math.max(0, time));
    audioPlayer.currentTime = position;
    currentTimeSpan.textContent = formatTime(position);
    if (localSource) updateProgressBar();
    if (jamSocket?.readyState === WebSocket.OPEN) {
        sendJam({ type: 'seek', position, video_id: trackSyncId(audioPlayer.currentSong), schedule: true });
    }
}

progressBar.addEventListener('input', () => {
    isSeeking = true;
    currentTimeSpan.textContent = formatTime(progressBar.value / 100 * audioPlayer.duration);
});
progressBar.addEventListener('change', () => {
    isSeeking = false;
    seekTo(progressBar.value / 100 * audioPlayer.duration);
});
progressBar.addEventListener('pointercancel', () => { isSeeking = false; });
progressBar.addEventListener('blur', () => { isSeeking = false; });
volumeBar.addEventListener('input', () => {
    audioPlayer.volume = volumeBar.value / 100;
    savePreference('jamsync-volume', String(volume));
});
nextButton.addEventListener('click', () => {
    if (jamId) sendJam({ type: 'next' });
    else if (isRotationMode) playNextAndRotate();
    else playNextSong();
});
prevButton?.addEventListener('click', playPreviousSong);
rewindButton?.addEventListener('click', () => seekTo(audioPlayer.currentTime - 10));
forwardButton?.addEventListener('click', () => seekTo(audioPlayer.currentTime + 10));
playRandomButton?.addEventListener('click', playRandomByLanguage);
managePlaylistButton?.addEventListener('click', toggleManagePlaylist);
document.getElementById('search-form')?.addEventListener('submit', event => {
    event.preventDefault();
    performUnifiedSearch();
});
document.getElementById('open-queue-sheet')?.addEventListener('click', () => switchTab('playlist'));
document.getElementById('bar-queue-btn')?.addEventListener('click', () => switchTab('playlist'));
document.getElementById('player-close')?.addEventListener('click', closePlayerView);
document.getElementById('theme-toggle')?.addEventListener('click', () => {
    const current = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    const next = current === 'light' ? 'dark' : 'light';
    savePreference('jamsync-theme', next);
    applyTheme(next);
});
document.getElementById('home-start-jam')?.addEventListener('click', () => openJamSetup());
document.getElementById('home-join-jam')?.addEventListener('click', () => {
    switchTab('jam');
    jamCodeInput?.focus();
});
document.getElementById('home-open-jam')?.addEventListener('click', () => switchTab('jam'));
document.getElementById('home-leave-jam')?.addEventListener('click', () => {
    if (jamId) endJamSession();
});
document.getElementById('jam-add-tracks')?.addEventListener('click', () => {
    openUnifiedSearchModal();
    showToast(jamId ? 'Add songs — they sync to the shared jam playlist' : 'Search and add songs to your queue');
});
const playlistCreateDialog = document.getElementById('playlist-create-dialog');
const playlistImportDialog = document.getElementById('playlist-import-dialog');
document.getElementById('create-playlist-btn')?.addEventListener('click', () => {
    const input = document.getElementById('playlist-name-input');
    const include = document.getElementById('playlist-include-queue');
    if (input) input.value = '';
    if (include) {
        include.checked = currentPlaylist.length > 0;
        include.disabled = currentPlaylist.length === 0;
    }
    playlistCreateDialog?.showModal();
    input?.focus();
});
document.getElementById('close-playlist-create')?.addEventListener('click', () => playlistCreateDialog?.close());
document.getElementById('playlist-create-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const name = document.getElementById('playlist-name-input')?.value?.trim();
    if (!name) return;
    const includeQueue = Boolean(document.getElementById('playlist-include-queue')?.checked);
    const tracks = includeQueue ? currentPlaylist.slice() : [];
    const entry = saveNamedPlaylist(name, tracks, { source: 'manual' });
    renderSavedPlaylists();
    playlistCreateDialog?.close();
    showToast(tracks.length
        ? `Saved “${entry.name}” with ${tracks.length} tracks`
        : `Created “${entry.name}” — add songs from Search, then use + on the playlist`);
    switchTab('playlist');
});
document.getElementById('import-playlists-btn')?.addEventListener('click', () => {
    const area = document.getElementById('playlist-import-text');
    const status = document.getElementById('playlist-import-status');
    if (area) area.value = '';
    if (status) { status.hidden = true; status.textContent = ''; }
    playlistImportDialog?.showModal();
    area?.focus();
});
document.getElementById('close-playlist-import')?.addEventListener('click', () => playlistImportDialog?.close());
document.getElementById('playlist-import-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const text = document.getElementById('playlist-import-text')?.value?.trim();
    if (!text) return;
    try {
        const saved = await importPlaylistsFromText(text);
        if (saved) {
            setTimeout(() => playlistImportDialog?.close(), 600);
            switchTab('playlist');
        }
    } catch (err) {
        const status = document.getElementById('playlist-import-status');
        if (status) {
            status.hidden = false;
            status.textContent = err.message || 'Import failed';
        }
        showToast(err.message || 'Import failed');
    }
});
document.getElementById('save-queue-playlist-btn')?.addEventListener('click', () => {
    if (!currentPlaylist.length) {
        showToast('Queue is empty');
        return;
    }
    const name = `Queue ${new Date().toLocaleDateString()}`;
    saveNamedPlaylist(name, currentPlaylist, { source: 'manual' });
    renderSavedPlaylists();
    showToast('Queue saved as playlist');
});
document.getElementById('export-playlists-btn')?.addEventListener('click', () => {
    const playlists = loadNamedPlaylists();
    if (!playlists.length) {
        showToast('No playlists to export');
        return;
    }
    const blob = new Blob([JSON.stringify({ version: 1, exportedAt: new Date().toISOString(), playlists }, null, 2)], {
        type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `jamsync-playlists-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('Playlists exported');
});
document.getElementById('import-playlists-json-btn')?.addEventListener('click', () => {
    document.getElementById('import-playlists-json-input')?.click();
});
document.getElementById('import-playlists-json-input')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    try {
        const data = JSON.parse(await file.text());
        const incoming = Array.isArray(data) ? data : data.playlists;
        if (!Array.isArray(incoming) || !incoming.length) throw new Error('No playlists in file');
        let saved = 0;
        for (const pl of incoming.slice(0, 40)) {
            const tracks = pl.tracks || [];
            if (!pl.name && !tracks.length) continue;
            saveNamedPlaylist(pl.name || 'Imported', tracks, {
                source: pl.source || 'manual',
                externalId: pl.externalId || null,
            });
            saved += 1;
        }
        renderSavedPlaylists();
        showToast(saved ? `Imported ${saved} playlists` : 'Nothing to import');
    } catch (err) {
        showToast(err.message || 'Invalid playlist file');
    }
});
jamJoinCode?.addEventListener('click', async () => {
    const code = (jamCodeInput?.value || '').trim().toUpperCase();
    if (code.length < 4) return showToast('Enter a room code');
    try {
        const info = await fetchJson('/join-jam?code=' + encodeURIComponent(code));
        openJamSetup(info.jam_id);
    } catch {
        showToast('Room not found');
    }
});
controlModeSelect?.addEventListener('change', () => {
    if (isHost) sendJam({ type: 'set_modes', control_mode: controlModeSelect.value });
});
shuffleButton?.addEventListener('click', () => {
    shuffleEnabled = !shuffleEnabled;
    savePreference('jamsync-shuffle', String(shuffleEnabled));
    if (shuffleEnabled) {
        const idx = currentPlaylist.findIndex((song) => song.id === audioPlayer.currentSong?.id);
        rebuildShuffleOrder(idx >= 0 ? idx : currentSongIndex);
        showToast('Shuffle on');
    } else {
        shuffleOrder = null;
        showToast('Shuffle off');
    }
    syncTransportUi();
});
repeatButton?.addEventListener('click', () => {
    repeatMode = repeatMode === 'off' ? 'all' : repeatMode === 'all' ? 'one' : 'off';
    savePreference('jamsync-repeat', repeatMode);
    showToast(repeatMode === 'off' ? 'Repeat off' : repeatMode === 'one' ? 'Repeat one' : 'Repeat all');
    syncTransportUi();
});
document.querySelectorAll('.transport-mirror').forEach((btn) => {
    btn.addEventListener('click', () => {
        const source = document.getElementById(btn.dataset.mirror);
        source?.click();
    });
});
const playerProgressBar = document.getElementById('player-progress-bar');
playerProgressBar?.addEventListener('input', () => {
    isSeeking = true;
    const label = document.getElementById('player-current-time');
    if (label) label.textContent = formatTime(playerProgressBar.value / 100 * audioPlayer.duration);
});
playerProgressBar?.addEventListener('change', () => {
    isSeeking = false;
    seekTo(playerProgressBar.value / 100 * audioPlayer.duration);
});
playerProgressBar?.addEventListener('pointercancel', () => { isSeeking = false; });
playerProgressBar?.addEventListener('blur', () => { isSeeking = false; });
document.getElementById('sidebar-collapse')?.addEventListener('click', () => {
    shell.classList.toggle('sidebar-collapsed');
});
async function refreshStorageInfo() {
    const el = document.getElementById('storage-info');
    if (!el) return;
    try {
        const summary = await (window.JamSyncStorage?.usageSummary?.() || Promise.resolve(null));
        const fmt = window.JamSyncStorage?.formatBytes || (n => String(n));
        if (!summary) {
            el.textContent = 'Storage API unavailable in this browser.';
            return;
        }
        el.textContent = [
            `Artwork cache ${fmt(summary.artworkBytes)} / ${fmt(summary.artMax)}`,
            `Metadata ${fmt(summary.metadataBytes)} / ${fmt(summary.metaMax)}`,
            summary.playlistBytes != null ? `Playlists ${fmt(summary.playlistBytes)} / ${fmt(summary.playlistMax)}` : null,
            summary.usage != null ? `Browser use ${fmt(summary.usage)}` : null,
            summary.quota != null ? `Quota ${fmt(summary.quota)}` : null,
            `Mode ${connectionMode()}`,
        ].filter(Boolean).join(' · ');
    } catch {
        el.textContent = 'Could not measure storage.';
    }
}

function openSettingsDialog() {
    const dlg = document.getElementById('settings-dialog');
    if (!dlg) return;
    const version = document.getElementById('app-version-label');
    if (version) version.textContent = 'JamSync v4.1 · sync authoritative-v1';
    applyDataModeUi();
    refreshStorageInfo();
    updateSyncQualityUi();
    dlg.showModal();
}
document.getElementById('open-settings')?.addEventListener('click', openSettingsDialog);
document.getElementById('open-settings-mobile')?.addEventListener('click', openSettingsDialog);
document.getElementById('close-settings')?.addEventListener('click', () => document.getElementById('settings-dialog').close());
document.getElementById('theme-select')?.addEventListener('change', (e) => {
    const value = e.target.value;
    savePreference('jamsync-theme', value);
    applyTheme(value);
});
document.getElementById('data-mode-select')?.addEventListener('change', (e) => {
    savePreference('jamsync-data-mode', e.target.value);
    applyDataModeUi();
    scheduleSync();
    startClockSyncLoop();
    refreshStorageInfo();
    showToast(e.target.value === 'low' ? 'Low data mode on' : 'Data mode updated');
});
document.getElementById('low-data-toggle')?.addEventListener('change', (e) => {
    savePreference('jamsync-low-data', String(e.target.checked));
    applyDataModeUi();
    scheduleSync();
    startClockSyncLoop();
    showToast(e.target.checked ? 'Prefer low data' : 'Low data preference off');
});
document.getElementById('sleep-timer')?.addEventListener('change', (e) => {
    clearTimeout(sleepTimerId);
    const mins = Number(e.target.value);
    if (!mins) return;
    sleepTimerId = setTimeout(() => {
        audioPlayer.pause();
        setPlaying(false);
        showToast('Sleep timer ended playback');
    }, mins * 60 * 1000);
    showToast('Sleep timer set for ' + mins + ' min');
});
document.getElementById('refresh-storage-btn')?.addEventListener('click', () => refreshStorageInfo());
document.getElementById('clear-cache-btn')?.addEventListener('click', async () => {
    try {
        if (window.caches) {
            const keys = await caches.keys();
            await Promise.all(keys.map(k => caches.delete(k)));
        }
        if (window.JamSyncStorage?.clearAll) await window.JamSyncStorage.clearAll({ keepPlaylists: true });
        streamUrlCache.clear();
        streamWarmProbes.clear();
        // Keep saved playlists + prefs; clear trending/search caches only
        try {
            for (const key of Object.keys(localStorage)) {
                if (key.startsWith('jamsync_trending') || key === 'jamsync-recent-searches') localStorage.removeItem(key);
            }
        } catch {}
        await refreshStorageInfo();
        showToast('Stream/artwork caches cleared — playlists kept');
    } catch {
        showToast('Could not clear cache');
    }
});
document.addEventListener('keydown', event => {
    if (event.target.closest('input, textarea, [contenteditable]')) return;
    if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !jamDialog.open) {
        event.preventDefault();
        openUnifiedSearchModal();
    } else if (event.code === 'Space') {
        event.preventDefault();
        togglePlayPause();
    } else if (event.key === 'ArrowRight') seekTo(audioPlayer.currentTime + 5);
    else if (event.key === 'ArrowLeft') seekTo(audioPlayer.currentTime - 5);
    else if (event.key.toLowerCase() === 'n') playNextSong();
    else if (event.key.toLowerCase() === 'p') playPreviousSong();
});
document.getElementById('close-jam-dialog')?.addEventListener('click', () => jamDialog.close());
document.getElementById('jam-name-form')?.addEventListener('submit', event => {
    event.preventDefault();
    const name = jamName.value.trim();
    if (name.length < 3) {
        jamName.setCustomValidity('Enter at least three characters.');
        jamName.reportValidity();
        return;
    }
    username = name;
    savePreference('jamsync-name', name);
    jamDialog.close();
    if (pendingJamInvite) joinJamSession(pendingJamInvite);
    else startJamSession();
});
jamName?.addEventListener('input', () => jamName.setCustomValidity(''));

sendChatButton?.addEventListener('click', () => {
    const msg = chatInput.value.trim();
    if (!msg || msg.length > 500) return;
    sendJam({ type: 'chat_message', message: msg });
    chatInput.value = '';
});

chatInput?.addEventListener('keypress', (e) => { if (e.key === 'Enter') sendChatButton.click(); });

async function copyJamInviteLink() {
    const link = jamLinkInput?.value || '';
    if (!link) {
        showToast('Invite link not ready yet');
        return;
    }
    try {
        await navigator.clipboard.writeText(link);
        showToast('Invite link copied');
    } catch {
        jamLinkInput?.select();
        showToast('Select and copy the invite link.');
    }
}
jamCopyLink?.addEventListener('click', copyJamInviteLink);
document.getElementById('jam-header-copy')?.addEventListener('click', copyJamInviteLink);
cancelReconnectButton?.addEventListener('click', cancelReconnect);
jamToggle?.addEventListener('click', () => jamId ? endJamSession() : openJamSetup());
for (const button of document.querySelectorAll('.nav-btn, [data-open-tab]')) {
    button.addEventListener('click', () => switchTab(button.dataset.tab || button.dataset.openTab));
}
for (const image of [albumArt, barArt]) {
    image?.addEventListener('error', () => { image.hidden = true; });
}
autoplayToggle?.addEventListener('click', toggleAutoplay);
document.addEventListener('visibilitychange', () => {
    if (!document.hidden) updateProgressBar();
});

function applyTheme(value) {
    const theme = value || loadPreference('jamsync-theme') || 'dark';
    const resolved = theme === 'system'
        ? (window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark')
        : theme;
    document.documentElement.setAttribute('data-theme', resolved);
    const sel = document.getElementById('theme-select');
    if (sel) sel.value = theme;
    const icon = document.getElementById('theme-toggle-icon');
    if (icon) icon.className = resolved === 'light' ? 'fa-moon' : 'fa-sun';
    const toggle = document.getElementById('theme-toggle');
    if (toggle) toggle.setAttribute('aria-label', resolved === 'light' ? 'Switch to dark theme' : 'Switch to light theme');
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = resolved === 'light' ? '#F5F5F5' : '#101010';
}

const _origUpdateNowPlayingUI = updateNowPlayingUI;
updateNowPlayingUI = function(song) {
    _origUpdateNowPlayingUI(song);
    updateMediaSession(song);
    try {
        const recent = JSON.parse(localStorage.getItem('jamsync-recent') || '[]').filter(s => s.id !== song.id);
        recent.unshift(slimSong(song) || song);
        localStorage.setItem('jamsync-recent', JSON.stringify(recent.slice(0, 12)));
        renderRecentTracks();
    } catch {}
};

function renderRecentTracks() {
    const el = document.getElementById('recent-tracks');
    if (!el) return;
    let items = [];
    try { items = JSON.parse(localStorage.getItem('jamsync-recent') || '[]'); } catch {}
    if (!items.length) {
        el.innerHTML = '<p class="empty-state">Play something to see it here.</p>';
        return;
    }
    el.replaceChildren();
    for (const item of items.slice(0, 8)) {
        const song = normalizeSong(item);
        const btn = trackButton(song, () => { addSongToPlaylist(song); playSong(song); });
        btn.classList.add('chip');
        el.append(btn);
    }
}

if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
}

/** Unlock HTML5 audio on the first user gesture (required on many mobile browsers). */
function unlockMediaPlayback() {
    try {
        const wasMuted = localAudio.muted;
        localAudio.muted = true;
        const attempt = localAudio.play();
        if (attempt && typeof attempt.then === 'function') {
            attempt.then(() => {
                localAudio.pause();
                localAudio.muted = wasMuted;
            }).catch(() => {
                localAudio.muted = wasMuted;
            });
        } else {
            localAudio.muted = wasMuted;
        }
    } catch {
        /* ignore */
    }
    try { bootYouTubePlayer(); } catch { /* YouTube API may still be loading */ }
}
document.addEventListener('pointerdown', unlockMediaPlayback, { once: true, capture: true });
document.addEventListener('touchstart', unlockMediaPlayback, { once: true, capture: true, passive: true });

resetPlayerUI();
applyTheme();
applyDataModeUi();
renderRecentSearches();
renderRecentTracks();
setupMediaSessionHandlers();
loadTrending();
syncSidePlayerLayout();
window.matchMedia('(min-width: 1100px)').addEventListener('change', syncSidePlayerLayout);
volumeBar.value = volume;
autoplayEnabled = loadPreference('autoplayEnabled') !== 'false';
autoplayToggle?.removeAttribute('hidden');
autoplayToggle?.classList.remove('optional-control');
shuffleEnabled = loadPreference('jamsync-shuffle') === 'true';
repeatMode = ['off', 'all', 'one'].includes(loadPreference('jamsync-repeat'))
    ? loadPreference('jamsync-repeat')
    : 'off';
syncTransportUi();
wireModeChipsOnce();
hydratePlaylistsFromCache();
window.switchTab = switchTab;
const params = new URLSearchParams(window.location.search);
const jamParam = params.get('jam');
inviteToken = params.get('t');
if (jamParam) {
    switchTab('jam');
    openJamSetup(jamParam);
}
navigator.connection?.addEventListener('change', () => {
    applyDataModeUi();
    scheduleSync();
    if (jamId) startClockSyncLoop();
});
