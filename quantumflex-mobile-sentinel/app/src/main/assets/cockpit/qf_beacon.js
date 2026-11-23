// Telemetry beacon: the cockpit's heartbeat to qf-bot (the authoritative receiver).
//
// - Sent as an ordinary QF1-signed request (qfFetch signs POSTs with the hardware key), because
//   the Sentinel key channel signs only QF1 digests. Identity is the signer, not the body.
// - The indicator shows server evidence only: /api/v1/telemetry/beacon/status reports the last
//   beacon the server accepted (healthy / stale / missing / rejected). Dispatching a request is
//   never shown as success.
// - Failures are kept and shown (badge tooltip, window.__qfBeaconLastError), never swallowed.
// - Separate from the stream badge: SSE liveness says the cockpit is connected, nothing more.
//
// Depends on app.js globals: hostNode, qfFetch, getNativeSigner, OPERATOR_HEADERS.
(function () {
  const STATUS_REFRESH_MS = 10000;
  const NODE_ID = 'qfx-pixel';

  let inFlight = false;
  let lastClientError = null;

  function setClientError(msg) {
    lastClientError = msg;
    window.__qfBeaconLastError = msg;
    if (msg) console.warn('[beacon] ' + msg);
  }

  async function emitBeacon() {
    if (inFlight) return;
    if (typeof getNativeSigner !== 'function' || !getNativeSigner()) {
      // A browser without the hardware key can show the Pixel's status but cannot beacon.
      setClientError('no hardware signer in this cockpit (status only)');
      return refreshBeaconStatus();
    }
    inFlight = true;
    try {
      const res = await qfFetch(`${hostNode}/api/v1/telemetry/beacon`, {
        method: 'POST',
        headers: { ...OPERATOR_HEADERS, 'Content-Type': 'application/json' },
        body: JSON.stringify({ node_id: NODE_ID, hardware_claim: 'Titan-M3', tailscale_ip: '100.108.225.93', entropy_h: 0 }),
        networkTimeoutMs: 5000, // network phase only; starts after StrongBox signing
        deadlineMs: 25000       // signing + network
      });
      if (res.status === 202) {
        setClientError(null);
      } else {
        let detail = '';
        try { detail = (await res.json()).detail || ''; } catch (e) { /* non-JSON error body */ }
        const keyErr = window.__qfLastKeyError ? ` (signing: ${window.__qfLastKeyError})` : '';
        setClientError(`HTTP ${res.status}${detail ? ': ' + detail : ''}${keyErr}`);
      }
    } catch (e) {
      setClientError(`${(e && e.name) || 'Error'}: ${(e && e.message) || 'beacon request failed'}`);
    } finally {
      inFlight = false;
    }
    return refreshBeaconStatus();
  }

  async function refreshBeaconStatus() {
    let status = null;
    let fetchError = null;
    try {
      const res = await fetch(`${hostNode}/api/v1/telemetry/beacon/status?node_id=${NODE_ID}`, {
        headers: OPERATOR_HEADERS,
        signal: AbortSignal.timeout(4000)
      });
      if (res.ok) status = await res.json();
      else fetchError = `status endpoint HTTP ${res.status}`;
    } catch (e) {
      fetchError = `status endpoint unreachable (${(e && e.name) || 'Error'})`;
    }
    renderBeacon(status, fetchError);
  }

  function fmtAge(s) {
    if (s === null || s === undefined) return '';
    if (s < 120) return `${s}s`;
    if (s < 7200) return `${Math.round(s / 60)}m`;
    if (s < 172800) return `${Math.round(s / 3600)}h`;
    return `${Math.round(s / 86400)}d`;
  }

  function renderBeacon(status, fetchError) {
    const dot = document.getElementById('beaconDot');
    const text = document.getElementById('beaconStatusText');
    const badge = document.getElementById('beaconStatusBadge');
    if (!dot || !text || !badge) return;

    const state = status ? status.state : 'unknown';
    const age = status ? fmtAge(status.age_s) : '';
    const view = {
      healthy:  ['var(--status-green)', `BEACON ${age}`],
      stale:    ['var(--status-amber)', `BEACON STALE ${age}`],
      missing:  ['var(--status-red)',   'NO BEACON'],
      rejected: ['var(--status-red)',   'BEACON REJECTED'],
      unknown:  ['var(--text-dim)',     'BEACON ?']
    }[state] || ['var(--text-dim)', 'BEACON ?'];
    dot.style.color = view[0];
    text.textContent = view[1].trim();

    const lines = [`Telemetry beacon (server-accepted): ${state}`];
    if (status && status.last_seen_epoch) {
      lines.push(`Last accepted: ${new Date(status.last_seen_epoch * 1000).toLocaleString()}`);
    }
    if (status && status.last_rejection) {
      lines.push(`Last rejection: HTTP ${status.last_rejection.status_code} ${status.last_rejection.reason}`);
    }
    if (status && status.detail) lines.push(status.detail);
    if (fetchError) lines.push(fetchError);
    if (lastClientError) lines.push(`This device: ${lastClientError}`);
    badge.title = lines.join('\n');
    badge.setAttribute('aria-label', lines.join('. '));
  }

  window.qfBeacon = { emitBeacon, refreshBeaconStatus };

  window.addEventListener('DOMContentLoaded', () => {
    // The beacon is sent by SentinelService (NativeBeacon.kt), which keeps running while this
    // page is off screen; a WebView timer does not. The cockpit only shows the server's
    // verdict. emitBeacon stays available for a manual send (window.qfBeacon.emitBeacon()).
    // app.js resolves hostNode asynchronously; give host detection a moment first.
    setTimeout(refreshBeaconStatus, 3000);
    setInterval(refreshBeaconStatus, STATUS_REFRESH_MS);
  });
})();
