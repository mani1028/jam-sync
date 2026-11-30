/**
 * Thin playlist helpers module (loaded after player.js).
 * Exposes export helpers for future splits; core state stays in player.js.
 */
(function (global) {
  'use strict';

  function downloadJson(filename, data) {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  global.JamSyncPlaylistsApi = {
    downloadJson,
    version: 1,
  };
})(typeof window !== 'undefined' ? window : globalThis);
