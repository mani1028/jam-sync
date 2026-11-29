/**
 * JamSync client clock sync, scheduled playback, and drift correction.
 * Works with HTML5 audio (precise) and YouTube IFrame (best-effort).
 */
(function (global) {
  'use strict';

  const DRIFT_IGNORE_MS = 25;
  const DRIFT_MONITOR_MS = 70;
  const DRIFT_RATE_MS = 180;
  const RATE_MIN = 0.97;
  const RATE_MAX = 1.03;
  const CORRECTION_COOLDOWN_MS = 2200;
  const CLOCK_SAMPLES = 10;
  const CLOCK_REFRESH_MS = 10000;

  function nowMono() {
    return performance.now();
  }

  function nowWall() {
    return Date.now();
  }

  class ClockSync {
    constructor() {
      this.offsetMs = 0;
      this.rttMs = 0;
      this.jitterMs = 0;
      this.samples = [];
      this.lastRefresh = 0;
      this.pending = null;
    }

    serverNow() {
      return nowWall() + this.offsetMs;
    }

    beginSample() {
      const t0 = nowWall();
      this.pending = { t0, mono: nowMono() };
      return t0;
    }

    completeSample(msg) {
      if (!this.pending) return null;
      const t3 = nowWall();
      const t0 = Number(msg.t0);
      const t1 = Number(msg.t1);
      const t2 = Number(msg.t2);
      if (![t0, t1, t2].every(Number.isFinite)) return null;
      const rtt = (t3 - t0) - (t2 - t1);
      const offset = ((t1 - t0) + (t2 - t3)) / 2;
      this.pending = null;
      if (!Number.isFinite(rtt) || rtt < 0) return null;
      this.samples.push({ offset, rtt, at: nowMono() });
      if (this.samples.length > CLOCK_SAMPLES) this.samples.shift();
      const preferred = [...this.samples].sort((a, b) => a.rtt - b.rtt).slice(0, Math.max(1, Math.ceil(this.samples.length / 2)));
      preferred.sort((a, b) => a.offset - b.offset);
      this.offsetMs = preferred[Math.floor(preferred.length / 2)].offset;
      this.rttMs = preferred.reduce((s, x) => s + x.rtt, 0) / preferred.length;
      const rtts = preferred.map((x) => x.rtt);
      const mean = this.rttMs;
      this.jitterMs = Math.sqrt(rtts.reduce((s, r) => s + (r - mean) ** 2, 0) / rtts.length);
      this.lastRefresh = nowMono();
      return { offsetMs: this.offsetMs, rttMs: this.rttMs, jitterMs: this.jitterMs };
    }

    needsRefresh() {
      const age = nowMono() - this.lastRefresh;
      const interval = this.jitterMs > 40 ? 8000 : CLOCK_REFRESH_MS;
      return age > interval || this.samples.length < 3;
    }
  }

  class DriftController {
    constructor() {
      this.lastCorrectionAt = 0;
      this.mode = 'none';
      this.rate = 1;
      this.samples = [];
      this.stats = { median: 0, p95: 0, max: 0, n: 0 };
    }

    record(driftMs) {
      this.samples.push(Math.abs(driftMs));
      if (this.samples.length > 60) this.samples.shift();
      const sorted = [...this.samples].sort((a, b) => a - b);
      this.stats = {
        median: sorted[Math.floor(sorted.length / 2)] || 0,
        p95: sorted[Math.floor(sorted.length * 0.95)] || 0,
        max: sorted[sorted.length - 1] || 0,
        n: sorted.length,
      };
    }

    /**
     * @returns {{ action: 'none'|'monitor'|'rate'|'seek', rate?: number, seekTo?: number }}
     */
    evaluate(expectedSec, actualSec, supportsRate) {
      const driftMs = (actualSec - expectedSec) * 1000;
      this.record(driftMs);
      const abs = Math.abs(driftMs);
      const cooled = nowMono() - this.lastCorrectionAt > CORRECTION_COOLDOWN_MS;

      if (abs < DRIFT_IGNORE_MS) {
        if (this.mode === 'rate') {
          this.mode = 'none';
          this.rate = 1;
          return { action: 'rate', rate: 1 };
        }
        this.mode = 'none';
        return { action: 'none' };
      }

      if (abs < DRIFT_MONITOR_MS) {
        this.mode = 'monitor';
        if (!cooled || !supportsRate) return { action: 'monitor' };
        // Gentle persistent correction
        const persistent = this.stats.n >= 5 && this.stats.median > DRIFT_IGNORE_MS;
        if (!persistent) return { action: 'monitor' };
        const direction = driftMs > 0 ? RATE_MIN : RATE_MAX;
        this.mode = 'rate';
        this.rate = direction;
        this.lastCorrectionAt = nowMono();
        return { action: 'rate', rate: direction };
      }

      if (abs < DRIFT_RATE_MS && supportsRate && cooled) {
        const direction = driftMs > 0 ? RATE_MIN : RATE_MAX;
        this.mode = 'rate';
        this.rate = direction;
        this.lastCorrectionAt = nowMono();
        return { action: 'rate', rate: direction };
      }

      if (abs >= DRIFT_RATE_MS && cooled) {
        this.mode = 'seek';
        this.rate = 1;
        this.lastCorrectionAt = nowMono();
        return { action: 'seek', seekTo: expectedSec, rate: 1 };
      }

      return { action: this.mode === 'monitor' ? 'monitor' : 'none' };
    }

    qualityLabel() {
      const m = this.stats.median;
      if (this.stats.n < 3) return { label: 'Measuring…', level: 'unknown' };
      if (m <= 30) return { label: 'Excellent', level: 'excellent' };
      if (m <= 80) return { label: 'Good', level: 'good' };
      if (m <= 150) return { label: 'Acceptable', level: 'ok' };
      return { label: 'Needs correction', level: 'poor' };
    }
  }

  function expectedPosition(playback, serverNowMs) {
    if (!playback) return 0;
    if (!playback.playing) return playback.ref_position_sec || 0;
    const elapsed = Math.max(0, (serverNowMs - playback.ref_server_ms) / 1000);
    return (playback.ref_position_sec || 0) + elapsed * (playback.playback_rate || 1);
  }

  function scheduleDelay(scheduledAtMs, serverNowMs) {
    if (!scheduledAtMs) return 0;
    return Math.max(0, scheduledAtMs - serverNowMs);
  }

  class SyncClient {
    constructor() {
      this.clock = new ClockSync();
      this.drift = new DriftController();
      this.lastSequence = 0;
      this.playback = null;
      this.roomId = null;
    }

    acceptPlayback(playback) {
      if (!playback) return false;
      const seq = Number(playback.sequence || 0);
      if (seq && seq < this.lastSequence) return false;
      this.lastSequence = Math.max(this.lastSequence, seq);
      this.playback = playback;
      return true;
    }

    reset() {
      this.lastSequence = 0;
      this.playback = null;
      this.drift = new DriftController();
    }
  }

  global.JamSyncEngine = {
    ClockSync,
    DriftController,
    SyncClient,
    expectedPosition,
    scheduleDelay,
    thresholds: {
      DRIFT_IGNORE_MS,
      DRIFT_MONITOR_MS,
      DRIFT_RATE_MS,
      RATE_MIN,
      RATE_MAX,
    },
  };
})(typeof window !== 'undefined' ? window : globalThis);
