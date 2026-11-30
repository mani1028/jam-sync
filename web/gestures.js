/**
 * Mobile gestures for JamSync (kept separate from player.js).
 * Swipe up on the mini player bar → open full player.
 */
(function () {
  'use strict';

  function ready(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }

  ready(() => {
    const bar = document.querySelector('.player-bar');
    const track = document.querySelector('.bar-track');
    if (!bar || !track) return;

    let startY = 0;
    let startX = 0;
    let tracking = false;

    const onStart = (event) => {
      const t = event.touches?.[0];
      if (!t) return;
      startY = t.clientY;
      startX = t.clientX;
      tracking = true;
    };

    const onMove = (event) => {
      if (!tracking) return;
      const t = event.touches?.[0];
      if (!t) return;
      const dy = startY - t.clientY;
      const dx = Math.abs(t.clientX - startX);
      // Vertical swipe up with little horizontal drift.
      if (dy > 56 && dx < 40) {
        tracking = false;
        const open = document.querySelector('[data-open-tab="player"]');
        if (typeof window.switchTab === 'function') window.switchTab('player');
        else open?.click();
      }
    };

    const onEnd = () => { tracking = false; };

    bar.addEventListener('touchstart', onStart, { passive: true });
    bar.addEventListener('touchmove', onMove, { passive: true });
    bar.addEventListener('touchend', onEnd, { passive: true });
    bar.addEventListener('touchcancel', onEnd, { passive: true });
  });
})();
