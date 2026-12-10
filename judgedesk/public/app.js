// JudgeDesk prototype client — vanilla JS, no build step.

// Mirrors each event config's own "category" — the same field the judge
// screen reads to pick its rule set — so the Admin picker groups events by
// family without any per-event branching. Sept 1, 2026: the "timed" family
// is back (playtest feedback item 8) — five events, penalties/
// decisions only, no stopwatch (a dedicated Timers viewer role now handles
// the actual official time separately — see the six-viewer-role change
// below).
const EVENT_OPTIONS = [
  { id: 'bareback-riding', label: 'BAREBACK RIDING', category: 'roughstock' },
  { id: 'saddle-bronc', label: 'SADDLE BRONC', category: 'roughstock' },
  { id: 'bull-riding', label: 'BULL RIDING', category: 'roughstock' },
  { id: 'novice-bareback-riding', label: 'NOVICE BAREBACK RIDING', category: 'roughstock' },
  { id: 'novice-saddle-bronc', label: 'NOVICE SADDLE BRONC', category: 'roughstock' },
  { id: 'boys-steer-riding', label: 'BOYS STEER RIDING', category: 'roughstock' },
  { id: 'tie-down-roping', label: 'TIE-DOWN ROPING', category: 'timed' },
  { id: 'steer-wrestling', label: 'STEER WRESTLING', category: 'timed' },
  { id: 'team-roping', label: 'TEAM ROPING', category: 'timed' },
  { id: 'breakaway-roping', label: 'BREAKAWAY ROPING', category: 'timed' },
  { id: 'barrel-racing', label: 'BARREL RACING', category: 'timed' },
];
const EVENT_CATEGORY_LABELS = { roughstock: 'Event · Roughstock', timed: 'Event · Timed' };
const JUDGE_ROLES_BY_MODE = {
  '2-judge': ['judge1', 'judge2'],
  '4-judge': ['judge1', 'judge2', 'judge3', 'judge4'],
};
// Six viewer-only positions (Sept 1, 2026 — playtest feedback item
// 3): previously just 'secretary'/'production', which meant two devices on
// the same viewer role silently stepped on each other (single-device-per-
// role server model kicks the older one off). All six behave identically —
// same display screen, same permissions, no differentiated duties — this
// generalizes what used to be scattered `myRole === 'secretary' ||
// myRole === 'production'` checks throughout this file.
const DISPLAY_ROLES = ['secretary', 'production1', 'production2', 'announcer1', 'announcer2', 'timers'];
function isDisplayRole(role) { return DISPLAY_ROLES.includes(role); }
const ROLE_DISPLAY_LABELS = {
  production1: 'PRODUCTION 1', production2: 'PRODUCTION 2',
  announcer1: 'ANNOUNCER 1', announcer2: 'ANNOUNCER 2',
  judge1: 'JUDGE 1', judge2: 'JUDGE 2', judge3: 'JUDGE 3', judge4: 'JUDGE 4',
};
function roleLabel(role) { return ROLE_DISPLAY_LABELS[role] || role.toUpperCase(); }

let ws = null;
let myRole = null;
let reconnectDelay = 1000;
let serverState = { mode: '2-judge', eventId: null };
let eventConfig = null;
let currentRun = null;
// Separate from eventConfig/currentRun — the server always has *some*
// eventId/config (it needs one to run), so eventConfig alone can't signal
// "Admin hasn't actually started anything yet this session." Judge and
// Secretary/Production widgets read this to show the grey "NO EVENT
// STARTED" state instead of a stale-looking event name.
let eventStarted = false;
// Declared once per event via the setup wizard's Riders screen (Aug 12) — a
// scalar total, not a roster (still no contestant/stock entry in this
// slice). null until Admin sets it; drives the "RIDE N OF TOTAL" suffix in
// renderRunWidgets() below.
let riderCount = null;
// Score entry mode (Sept 1, 2026 — playtest feedback item 1):
// 'split' (Rider/Stock, today's default) or 'total' (single 0-50 score).
// Roughstock only; set once per event by Admin via a dedicated wizard step,
// not a per-judge preference (see claude/chris-feedback-plan.md item 1).
// Defaults to 'split' defensively if a run somehow starts before Admin
// explicitly set it.
let scoreMode = 'split';

// judge-screen working state
const SCORE_START = 19;
let swElapsedMs = 0;
let swRunning = false;
let swStartedAt = 0;
let swTimer = null;
let scoreValues = { riderScore: SCORE_START, stockScore: SCORE_START, totalScore: SCORE_START * 2 };
let activeFlags = new Set();
let hasSubmittedThisRun = false;
let peerSubmitted = {}; // role -> bool for current run
// "Entering Score…" live indicator (Sept 1, 2026 — playtest
// feedback item 5): sent once per run the first time this judge touches
// anything on the score screen, and again immediately on EDIT SCORE (see
// that button's handler) — not on every single tap, so this tracks whether
// it's already been sent this cycle.
let hasSentEditingThisRun = false;
// Roughstock only. Score is the judge's actual task; the timer is a
// supporting instrument they step over to during the ride — score is first
// and default.
let judgeActivePane = 'score'; // 'timer' | 'score'
let penaltyPanelOpen = false; // roughstock only: is the collapsed panel expanded

// ---------- utils ----------
function uid() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return 'id-' + Date.now() + '-' + Math.random().toString(16).slice(2);
}
function queueKey(role) { return `judgedesk_queue_${role}`; }
function loadQueue(role) {
  try { return JSON.parse(localStorage.getItem(queueKey(role)) || '[]'); } catch (e) { return []; }
}
function saveQueue(role, items) {
  localStorage.setItem(queueKey(role), JSON.stringify(items));
}
function pushToQueue(role, item) {
  const q = loadQueue(role);
  q.push(item);
  saveQueue(role, q);
  renderConnBar();
}
function removeFromQueue(role, submissionId) {
  const q = loadQueue(role).filter((i) => i.submissionId !== submissionId);
  saveQueue(role, q);
  renderConnBar();
}
function flagLabelFor(id) {
  const f = (eventConfig && eventConfig.flags || []).find((fl) => fl.id === id);
  return f ? f.label : id.toUpperCase();
}
// Sums the seconds value of every currently-active flag that's a numeric
// penalty (has a `seconds` field in its config entry) — override-type flags
// (No Time variants, Rerun) carry no `seconds` and don't contribute here;
// they replace the result entirely instead (see currentOfficialResult).
function computeTotalPenaltySeconds() {
  if (!eventConfig || !eventConfig.flags) return 0;
  return eventConfig.flags.reduce((sum, f) => (
    activeFlags.has(f.id) && typeof f.seconds === 'number' ? sum + f.seconds : sum
  ), 0);
}
function renderPenaltyTotal() {
  const el = document.getElementById('penaltyTotalValue');
  if (!el) return;
  const total = computeTotalPenaltySeconds();
  el.textContent = total > 0 ? `+${total}` : '0';
  el.classList.toggle('zero', total === 0);
}
// Re-ride score visibility (Sept 2, 2026 — cabin follow-up): most
// override flags (NO SCORE, NO TIME, RERUN...) genuinely have no score
// behind them — there was no qualifying run. RE-RIDE is different: the
// rider actually completed a ride and got a real score, and needs to SEE
// that score to decide whether to keep it or take the re-ride option. A
// judge could always still move the score steppers while RE-RIDE was
// active (nothing disabled them) — the payload always included the score —
// but every downstream display (this device's own Submitted screen,
// Secretary/Production's breakdown, Ride History) unconditionally hid the
// number the moment `officialResult` was set, so the score never actually
// reached anyone who needed to see it. `scoreVisibleOverrides` is a new
// per-event config array (roughstock only, currently just `["reride"]`)
// naming which override flags still carry a real score worth showing
// alongside the override text — everything else keeps the old
// number-suppressing behavior. Checked against whatever flags were actually
// submitted with a payload (not live activeFlags), so it reflects each
// judge's own submitted call.
function hasScoreVisibleFlag(flags) {
  const list = (eventConfig && eventConfig.scoreVisibleOverrides) || [];
  return !!(flags && list.length && flags.some((f) => list.includes(f)));
}
// Oct 4, 2026: NO SCORE means the rider's score goes to 0, but the
// judge still enters a stock score — stock awards (e.g. Bareback Horse of
// the CFR) need the animal's marks even when the rider bucks off.
// `stockOnlyOverrides` (roughstock configs: ["noscore"]) names those flags.
function hasStockOnlyFlag(flags) {
  const list = (eventConfig && eventConfig.stockOnlyOverrides) || [];
  return !!(flags && list.length && flags.some((f) => list.includes(f)));
}
function isNoScoreActive() {
  return !!eventConfig && eventConfig.category === 'roughstock' && hasStockOnlyFlag(Array.from(activeFlags));
}
// Oct 4, 2026: RE-RIDE no longer blocks the Official Total — it's
// calculated exactly as if RE-RIDE wasn't pressed, with a red RE-RIDE tag
// beside whichever judge(s) flagged it. Only overrides NOT listed in
// scoreVisibleOverrides (NO SCORE, and every timed-event override) still
// replace the official number.
function isBlockingSubmission(p) {
  if (!p || !p.officialResult) return false;
  const ov = (eventConfig && eventConfig.overrides) || {};
  const visible = (eventConfig && eventConfig.scoreVisibleOverrides) || [];
  return (p.flags || []).some((f) => ov[f] && !visible.includes(f));
}
function isRerideSubmission(p) {
  return !!p && !isBlockingSubmission(p) && hasScoreVisibleFlag(p.flags);
}

function showScreen(id) {
  // Sept 30, 2026: leaving the scoring screen mid-edit (EXIT, or tapping
  // through to Admin) means "never mind" — the edit is cancelled and the
  // judge's original submission stands (see cancelScoreEdit).
  if (isEditingSubmission && id !== 'screen-judge') cancelScoreEdit();
  const target = document.getElementById(id);
  const changed = !target.classList.contains('active');
  document.querySelectorAll('.screen').forEach((el) => el.classList.remove('active'));
  target.classList.add('active');
  // Oct 4, 2026: arriving on a screen (e.g. Admin -> Judge) kept the
  // previous screen's scroll position, so the Judge screen opened shifted
  // down with the role label off the top. Every new screen starts at the top.
  if (changed) scrollToTop();
}
function scrollToTop() {
  window.scrollTo(0, 0);
  document.documentElement.scrollTop = 0;
  document.body.scrollTop = 0;
}
if ('scrollRestoration' in history) history.scrollRestoration = 'manual';

// ---------- connectivity banner: tri-state (connected / syncing N / reconnecting) ----------
function renderConnBar() {
  const bar = document.getElementById('connBar');
  const connected = ws && ws.readyState === WebSocket.OPEN;
  const queued = myRole ? loadQueue(myRole).length : 0;
  if (roleBumped) {
    // v10.1: this role was claimed by another tab/device — see 'role:taken'.
    bar.textContent = 'OPEN ON ANOTHER SCREEN — TAP TO USE HERE';
    bar.className = 'conn-bar conn-offline';
  } else if (!connected) {
    bar.textContent = 'LAN: RECONNECTING…';
    bar.className = 'conn-bar conn-offline';
  } else if (queued > 0) {
    bar.textContent = `SYNCING ${queued} ITEM${queued === 1 ? '' : 'S'}…`;
    bar.className = 'conn-bar conn-syncing';
  } else {
    bar.textContent = 'LAN: CONNECTED';
    bar.className = 'conn-bar conn-online';
  }
}

// ---------- websocket ----------
let reconnectTimerId = null;
// v10.1 (Oct 8, 2026) — connection resilience, after the first big-rodeo
// run where the dedicated Wi-Fi dropped a few times:
//  - lastServerMsgAt / heartbeat: browsers can't see the server's WebSocket
//    ping frames, so a phone whose Wi-Fi dropped and came back could keep a
//    dead socket that still reported OPEN — banner reading CONNECTED (or a
//    stuck "SYNCING 1 ITEM…"), never hearing that Admin had started the
//    event. The client now pings the server every few seconds and, if it
//    hears nothing back for HEARTBEAT_DEAD_MS, tears the socket down and
//    reconnects on its own. No page refresh needed.
//  - roleBumped: set when the server says another tab/device took this
//    role. The old behavior auto-reconnected and grabbed the role straight
//    back, so two tabs on one phone kicked each other off in a loop. Now
//    this tab stays put and its connection bar offers "tap to use this one."
//  - Tapping the connection bar at any time forces a fresh reconnect.
let lastServerMsgAt = 0;
let lastPingAt = 0;
let lastFlushAt = 0;
let connectStartedAt = 0;
let roleBumped = false;
const HEARTBEAT_TICK_MS = 2000;
const HEARTBEAT_PING_MS = 3000;
const HEARTBEAT_DEAD_MS = 9000;
const CONNECT_TIMEOUT_MS = 6000;
const QUEUE_RETRY_MS = 4000;
const RECONNECT_DELAY_MAX_MS = 4000;
// connectWS() is safe to call while a previous socket is still nominally
// open — it always supersedes it cleanly rather than leaving two sockets
// alive. Each socket captures itself as `socket` and every one of its
// handlers checks `ws !== socket` before doing anything, so a straggling
// event from a socket that's already been superseded (its close event
// arriving late, a message that was already in flight) can't clobber state
// belonging to whatever connection is actually current. This is what makes
// it safe for visibilitychange (below) to just always call connectWS()
// rather than first having to work out whether the existing socket is
// really still alive.
function connectWS() {
  if (reconnectTimerId) { clearTimeout(reconnectTimerId); reconnectTimerId = null; }
  if (ws) {
    // Detach the old socket's own handlers first so its close (about to be
    // triggered by us) can't schedule a second, redundant reconnect on top
    // of the fresh one we're creating right now.
    ws.onclose = null;
    ws.onerror = null;
    try { ws.close(); } catch (e) {}
  }
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const socket = new WebSocket(`${proto}://${location.host}/ws`);
  ws = socket;
  connectStartedAt = Date.now();
  renderConnBar();

  socket.onopen = () => {
    if (ws !== socket) return;
    lastServerMsgAt = Date.now();
    lastPingAt = 0;
    renderConnBar();
    reconnectDelay = 1000;
    if (myRole) {
      send({ type: 'hello', role: myRole, deviceName: myRole });
      flushQueue();
    } else if (adminOverlayOpen) {
      // A device that jumped straight into Admin without ever picking a
      // role never sends 'hello' at all — admin:testConnection is the only
      // message that gets it registered/resynced, same as when it first
      // opened the overlay (see enterAdminOverlay()).
      send({ type: 'admin:testConnection' });
    }
  };
  socket.onclose = () => {
    if (ws !== socket) return;
    renderConnBar();
    if (roleBumped) return; // wait for a tap — don't grab the role back
    reconnectTimerId = setTimeout(connectWS, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 1.5, RECONNECT_DELAY_MAX_MS);
  };
  socket.onerror = () => { try { socket.close(); } catch (e) {} };
  socket.onmessage = (evt) => {
    if (ws !== socket) return;
    lastServerMsgAt = Date.now();
    let msg;
    try { msg = JSON.parse(evt.data); } catch (e) { return; }
    handleServerMessage(msg);
  };
}
// A device that was backgrounded (screen locked, tab switched away) for a
// while can miss the moment its connection actually died. This used to try
// to be clever about it — re-send 'hello' if the socket's readyState still
// looked OPEN, only fully reconnect if it looked CLOSED/CLOSING — but
// readyState is exactly the thing that lies here: a phone's OS can freeze a
// backgrounded tab's network stack without ever delivering the underlying
// TCP close to the JS layer, so the socket reports OPEN while actually being
// unable to send or receive anything at all. A 'hello' sent on a socket like
// that is silently swallowed — no error, no confirmation it never arrived —
// which is what let a real device (found in testing: two judges + secretary all
// submitting and advancing normally, one judge's phone silently frozen on an
// older ride the whole time with no visible sign anything was wrong) drift
// arbitrarily far out of sync with everyone else while its connectivity
// banner still calmly read "LAN: CONNECTED". Foregrounding now always tears
// down and reconnects unconditionally — cheap on a LAN, and it's the only
// way to be sure this device is actually talking to the server again rather
// than trusting a readyState that can't be trusted.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') return;
  if (roleBumped) return; // v10.1: stay put until tapped (see roleBumped)
  connectWS();
});
// v10.1: the phone telling us its network came back is another cue not to
// wait for the heartbeat to notice.
window.addEventListener('online', () => {
  if (!roleBumped) connectWS();
});
// v10.1: heartbeat + automatic retry of anything still waiting in the queue.
setInterval(() => {
  if (roleBumped || !ws) return;
  const now = Date.now();
  if (ws.readyState === WebSocket.CONNECTING) {
    // A connect attempt on a network that isn't really there can hang for a
    // long time before failing — cut it short and try again.
    if (now - connectStartedAt > CONNECT_TIMEOUT_MS) connectWS();
    return;
  }
  if (ws.readyState !== WebSocket.OPEN) return;
  if (now - lastServerMsgAt > HEARTBEAT_DEAD_MS) {
    connectWS(); // silent dead socket — reconnect without a page refresh
    return;
  }
  if (now - lastPingAt >= HEARTBEAT_PING_MS) {
    lastPingAt = now;
    send({ type: 'ping' });
  }
  // Anything still unacknowledged gets re-sent. The server ignores
  // duplicates (and never lets an older score overwrite a newer one), so
  // this is always safe — it's what clears a stuck "SYNCING 1 ITEM…".
  if (myRole && loadQueue(myRole).length && now - lastFlushAt >= QUEUE_RETRY_MS) {
    flushQueue();
  }
}, HEARTBEAT_TICK_MS);
// v10.1: tapping the connection bar is the calm "fix it" gesture —
// it reconnects (or, after another screen took this role, takes it back)
// without a page refresh. No confirmation UI; the bar itself shows
// RECONNECTING… then CONNECTED.
function forceReconnect() {
  roleBumped = false;
  reconnectDelay = 1000;
  connectWS();
}
document.getElementById('connBar').addEventListener('click', forceReconnect);

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(obj));
    return true;
  }
  return false;
}

function flushQueue() {
  if (!myRole) return;
  const q = loadQueue(myRole);
  lastFlushAt = Date.now();
  if (q.length) send({ type: 'resync', items: q });
  renderConnBar();
}

// ---------- server message handling ----------
function handleServerMessage(msg) {
  switch (msg.type) {
    case 'welcome':
      serverState.mode = msg.mode;
      serverState.eventId = msg.eventId;
      onRoleConfirmed();
      break;
    case 'event:config':
      eventConfig = msg.config;
      eventStarted = !!msg.eventStarted;
      riderCount = msg.riderCount != null ? msg.riderCount : null;
      scoreMode = msg.scoreMode || 'split';
      if (myRole && myRole.startsWith('judge')) renderJudgeScreenForConfig();
      if (isDisplayRole(myRole)) {
        renderOfficialTotal();
        renderRideSlotPager();
      }
      // Admin recall (Aug 13): a device sitting on 'landing' with no memory
      // of ever walking this session's wizard has no way to know an event
      // is already live elsewhere — this is the fresh event:config arriving
      // (from admin:testConnection's reply, or a live broadcast) that lets it
      // catch up and jump straight to Run instead of sitting stuck on
      // "create an event." Guarding on adminStep === 'landing' is what keeps
      // this from stealing a device's OWN in-progress wizard: picking Event
      // Type advances adminStep to 'riders' (or 'scoremode') synchronously,
      // in the same click, before this same broadcast ever echoes back to it.
      if (adminOverlayOpen && adminStep === 'landing' && eventStarted) {
        goToAdminStep('run');
      } else {
        // renderAdminRunStep() calls renderRunWidgets(), which keeps every
        // RunWidget (Judge/Admin) in sync immediately on event change, not
        // just on the next run — otherwise they'd show the *previous*
        // event's label until Start Next Run was tapped again.
        renderAdminRunStep();
      }
      break;
    case 'run:current': {
      // A device that reconnects (phone woke from sleep, tab came back to
      // the foreground) re-sends 'hello' and gets this message resent right
      // back at it — with the exact SAME run, if nothing actually changed
      // while it was gone. Comparing runId against what this device already
      // had is what tells "genuinely a new run" apart from "just being told
      // again about the one already in progress" — onNewRun() below only
      // wipes this device's own working state (submitted flag, score
      // inputs) in the former case. Getting this wrong (Aug 20 bug, found by
      // a tester) meant a judge who'd already submitted, then reconnected after
      // their phone slept, got silently reset back to a fresh unsubmitted
      // ride 1-looking state even though nothing had actually advanced.
      const prevRun = currentRun;
      currentRun = msg.run;
      const isNewRun = !prevRun || !currentRun || prevRun.runId !== currentRun.runId;
      onNewRun(isNewRun);
      break;
    }
    case 'roster':
      serverState.mode = msg.mode;
      serverState.eventId = msg.eventId;
      lastRoster = msg.roster;
      updateJudgeSeatButtons();
      if (adminOverlayOpen) renderRoster(msg.roster);
      break;
    // Network test (Admin's TEST NETWORK): answer straight away so the
    // server can time the round trip, and flash a note on this screen.
    case 'net:test':
      send({ type: 'net:test:reply', testId: msg.testId });
      showNetTestFlash();
      break;
    case 'net:test:update':
    case 'net:test:result':
      if (!netTest || netTest.testId !== msg.testId) netTest = { testId: msg.testId, results: {} };
      Object.assign(netTest.results, msg.results || {});
      netTest.done = msg.type === 'net:test:result';
      if (netTest.done) setTestNetBtnBusy(false);
      if (adminOverlayOpen && lastRoster) renderRoster(lastRoster);
      break;
    case 'admin:auth:result':
      onAdminAuthResult(msg.ok);
      break;
    case 'submission:ack':
      removeFromQueue(myRole, msg.submissionId);
      onSubmissionAck(msg.submissionId);
      break;
    case 'submission:update':
      if (isDisplayRole(myRole)) updateDisplayRow(msg.role, msg.payload);
      break;
    case 'submission:status':
      peerSubmitted[msg.role] = true;
      renderPeerStatus();
      // Aug 20: the Admin widget's new SCORED state (and, incidentally, the
      // Judge widget) both depend on peerSubmitted via missingSubmissions() —
      // without re-rendering here, a device sitting on the Admin panel while
      // the OTHER judge submits would only pick up "everyone's in" on some
      // unrelated later render, exactly the same class of stale-status gap
      // already fixed for the Secretary/Production pager (see
      // updateDisplayRow) but for the run widgets instead.
      renderRunWidgets();
      break;
    case 'score:editing':
      // "Entering Score…" (Sept 1, 2026): only viewer-role screens have a
      // judge table to update — harmless to also track this on any other
      // role's device (nothing renders it), but gating keeps it cheap.
      if (isDisplayRole(myRole)) {
        editingStatus[msg.role] = true;
        // Sept 30, 2026: a judge revising an already-submitted score (EDIT
        // SCORE / EDIT MY SCORE) should read as "Entering Score…" again, not
        // leave the old number on screen — the Sept 1 decision that was
        // never actually wired up (renderDisplayTable only checks
        // editingStatus when there's no row). Drop the stale row so the
        // official total also waits for the corrected score.
        delete displayRows[msg.role];
        renderDisplayTable();
        renderOfficialTotal();
        renderRideSlotPager();
      }
      break;
    case 'events:archive':
      pastEvents = msg.events || [];
      if (adminStep === 'pastEvents') renderPastEventsList();
      if (adminStep === 'pastEvent') renderPastEventDetail();
      break;
    case 'ride:history':
      rideHistory = msg.history || [];
      renderRideHistory();
      if (isDisplayRole(myRole)) renderRideSlotPager();
      break;
    case 'pong':
      break; // lastServerMsgAt already refreshed in onmessage
    case 'role:taken':
      // v10.1: another tab/device claimed this role. The server closes this
      // socket right after; onclose sees roleBumped and doesn't reconnect.
      roleBumped = true;
      renderConnBar();
      break;
    case 'error':
      console.warn('Server error:', msg.message);
      break;
  }
}

// ---------- role selection ----------
document.querySelectorAll('.role-btn').forEach((btn) => {
  btn.addEventListener('click', () => selectRole(btn.dataset.role));
});

// ---------- Admin overlay: reachable from any role via the gear icon,
// never a role of its own. Opening it doesn't touch myRole or the WS
// connection — admin:* messages don't require this device to be registered
// as 'admin', so it keeps receiving its judge/secretary/production traffic
// the whole time it's sitting in the Admin panel. ----------
// Tracks whether the Admin overlay is currently open — replaces the old
// "myRole === 'admin'" check now that entering Admin no longer reassigns
// myRole. Used by the 'roster' handler below to decide whether to bother
// rendering the Devices list (no point doing it while some other screen is
// showing).
let adminOverlayOpen = false;
// Aug 12: the gear icon is gone — tapping a RunWidget is now the one
// consistent gesture for "go deal with admin things" on every screen. On
// Judge/Secretary/Production that means the PIN flow (same as the old gear
// icon); a dedicated device can also jump straight here from the welcome
// screen without picking a judge/secretary/production role first.
// ---------- Admin PIN trust window (Aug 20): once this device enters the
// PIN correctly, it's treated as trusted for a few minutes so a judge or
// secretary who's also driving Admin doesn't have to re-enter it before
// every single action. Tracked per device — this tab's own memory, never
// sent to the server — and refreshed on every admin action actually taken
// (see refreshPinTrust() call sites below), so an operator actively running
// the event never gets logged out mid-show, but a device that's sat idle
// re-prompts once the window lapses.
const PIN_TRUST_MS = 5 * 60 * 1000;
let pinTrustedUntil = 0;
function isPinTrusted() { return Date.now() < pinTrustedUntil; }
function refreshPinTrust() { pinTrustedUntil = Date.now() + PIN_TRUST_MS; }

// requestAdminAction is the one gate every admin-ish tap now goes through —
// widget taps (full panel) and the contextual quick-action button below
// alike. Trusted: run the action immediately, no PIN screen at all.
// Untrusted: remember what was actually wanted (pendingAdminAction) so the
// PIN screen's success handler can do that specific thing, rather than
// always falling back to "just open the panel."
let pendingAdminAction = null;
function requestAdminAction(action) {
  if (isPinTrusted()) {
    action();
    return;
  }
  pendingAdminAction = action;
  showScreen('screen-pin');
  resetPinEntry();
}
function enterAdminOverlay() {
  refreshPinTrust();
  adminOverlayOpen = true;
  showScreen('screen-admin');
  buildEventButtons();
  send({ type: 'admin:testConnection' });
  adminStep = eventStarted ? 'run' : 'landing';
  renderAdminStep();
}
document.getElementById('judgeRunWidget').addEventListener('click', () => requestAdminAction(enterAdminOverlay));
document.getElementById('rideSlotWidget').addEventListener('click', () => requestAdminAction(enterAdminOverlay));
document.getElementById('dashboardAdminBtn').addEventListener('click', () => requestAdminAction(enterAdminOverlay));
// Leaving Admin (Cancel on the PIN screen, or Exit from either step) always
// lands back on the dashboard to re-pick a role — not wherever the device
// happened to be before, so this mirrors the same reset the EXIT buttons on
// Judge/Secretary/Production already do ([data-back] below).
function exitAdminOverlay() {
  adminOverlayOpen = false;
  pendingAdminAction = null;
  myRole = null;
  if (roleBumped) forceReconnect(); // v10.1: back on the dashboard, live again
  stopStopwatchTimer();
  renderConnBar();
  showScreen('screen-role');
}
// Cancel on the PIN screen specifically means "never mind" — clear whatever
// action was queued for it before leaving, so a stale pending action can't
// fire later against a different context.
function cancelPinEntry() {
  pendingAdminAction = null;
  exitAdminOverlay();
}
document.getElementById('pinCancelBtn').addEventListener('click', cancelPinEntry);
document.getElementById('adminExitBtn').addEventListener('click', exitAdminOverlay);

document.querySelectorAll('[data-back]').forEach((btn) => {
  btn.addEventListener('click', () => {
    myRole = null;
    if (roleBumped) forceReconnect(); // v10.1: back on the dashboard, live again
    stopStopwatchTimer();
    renderConnBar();
    showScreen(btn.dataset.back);
  });
});

function selectRole(role) {
  myRole = role;
  // v10.1: if this tab was bumped (or its socket is down), picking a role
  // reconnects — onopen sends 'hello' for the role just picked.
  if (roleBumped || !send({ type: 'hello', role, deviceName: role })) {
    forceReconnect();
  }
}

function onRoleConfirmed() {
  renderConnBar();
  // Only navigate to this role's home screen if this device is sitting on
  // the role-select dashboard — i.e. this is a genuine fresh pick (see
  // selectRole(), which sends 'hello' without changing screens itself), not
  // a reconnect re-sending 'hello' after this device already has a role and
  // is legitimately elsewhere (the Submitted confirmation, mid-Admin-
  // overlay, etc.). Forcing navigation on every 'welcome' used to yank a
  // judge back to the score screen even after they'd genuinely submitted
  // and were correctly viewing that confirmation — found in testing: his phone
  // reconnecting after sleep dropped him straight back onto the score
  // screen, which combined with the working-state bug fixed above (see
  // onNewRun/renderJudgeScreenForConfig) read as "the judge screen was
  // reset."
  const cameFromDashboard = document.getElementById('screen-role').classList.contains('active');
  if (isDisplayRole(myRole)) {
    document.getElementById('dispRoleLabel').textContent = roleLabel(myRole);
    if (cameFromDashboard) showScreen('screen-display');
    viewedRideNumber = currentRun ? currentRun.runNumber : 1;
    renderRideSlotPager();
  } else if (myRole && myRole.startsWith('judge')) {
    document.getElementById('judgeRoleLabel').textContent = roleLabel(myRole);
    if (cameFromDashboard) showScreen('screen-judge');
    if (eventConfig) renderJudgeScreenForConfig();
  }
  renderRunWidgets();
}

// ---------- Admin PIN ----------
let pinBuffer = '';
function resetPinEntry() {
  pinBuffer = '';
  updatePinDisplay();
  document.getElementById('pinError').textContent = '';
}
document.querySelectorAll('.key').forEach((key) => {
  if (key.id === 'pinClear' || key.id === 'pinBack') return;
  key.addEventListener('click', () => {
    if (pinBuffer.length >= 4) return;
    pinBuffer += key.textContent;
    updatePinDisplay();
    if (pinBuffer.length === 4) {
      send({ type: 'admin:auth', pin: pinBuffer });
    }
  });
});
document.getElementById('pinClear').addEventListener('click', resetPinEntry);
document.getElementById('pinBack').addEventListener('click', () => {
  pinBuffer = pinBuffer.slice(0, -1);
  updatePinDisplay();
});
// Keyboard PIN entry (Aug 20): a laptop-based Admin/operator can type the
// PIN and hit Backspace/Escape instead of tapping the on-screen pad — the
// on-screen pad's click handler stays the single source of truth for "4
// digits entered = submit," this just feeds the same pinBuffer from a
// keydown, scoped to only fire while the PIN screen is actually active.
document.addEventListener('keydown', (e) => {
  if (!document.getElementById('screen-pin').classList.contains('active')) return;
  if (e.key >= '0' && e.key <= '9') {
    if (pinBuffer.length >= 4) return;
    pinBuffer += e.key;
    updatePinDisplay();
    if (pinBuffer.length === 4) send({ type: 'admin:auth', pin: pinBuffer });
  } else if (e.key === 'Backspace' || e.key === 'Delete') {
    pinBuffer = pinBuffer.slice(0, -1);
    updatePinDisplay();
  } else if (e.key === 'Escape') {
    cancelPinEntry();
  }
});
function updatePinDisplay() {
  document.querySelectorAll('.pin-dash').forEach((dash, i) => {
    dash.classList.toggle('filled', i < pinBuffer.length);
  });
}
// Aug 20: no longer hardcodes "open the full panel" — pendingAdminAction
// (set by requestAdminAction before this screen was ever shown) carries
// whatever was actually wanted, whether that's the full Admin overlay or
// one specific contextual action. Recall-on-entry logic for the full panel
// itself now lives in enterAdminOverlay() above.
function onAdminAuthResult(ok) {
  if (ok) {
    refreshPinTrust();
    const action = pendingAdminAction || enterAdminOverlay;
    pendingAdminAction = null;
    action();
  } else {
    document.getElementById('pinError').textContent = 'Incorrect PIN';
    resetPinEntry();
  }
}

// ---------- Admin panel ----------
// Judge Mode is its own wizard screen (Aug 12) — never shows a pre-selected
// mode (same "make Admin explicitly choose, never assume" rule as Event
// Type), and tapping a mode commits it and advances immediately, same as
// picking an event below.
document.querySelectorAll('.opt-btn[data-mode]').forEach((btn) => {
  btn.addEventListener('click', () => {
    send({ type: 'admin:setMode', mode: btn.dataset.mode });
    goToAdminStep('event');
  });
});
// Score Entry Mode (Sept 1, 2026): same tap-commits-and-advances pattern.
document.querySelectorAll('.opt-btn[data-score-mode]').forEach((btn) => {
  btn.addEventListener('click', () => {
    send({ type: 'admin:setScoreMode', mode: btn.dataset.scoreMode });
    goToAdminStep('riders');
  });
});
document.querySelectorAll('.test-net-btn').forEach((btn) => btn.addEventListener('click', () => {
  send({ type: 'admin:testConnection' });
  netTest = null;
  setTestNetBtnBusy(true);
  send({ type: 'admin:networkTest' });
  // If the server never answers (this device's own connection is down),
  // don't leave the button stuck on TESTING…
  setTimeout(() => { if (!netTest || !netTest.done) setTestNetBtnBusy(false); }, 6000);
}));
document.getElementById('startNewEventBtn').addEventListener('click', () => {
  goToAdminStep('mode');
});

// ---------- Admin Step navigation (Aug 12) ----------
// One decision each: Landing -> Mode -> Event -> Score Entry Mode
// (roughstock only, Sept 1, 2026) -> Riders -> Run. adminStep persists
// across overlay open/close within this page session — re-entering Admin
// lands back on whichever screen it was last on, most commonly Run once an
// event is underway.
let adminStep = 'landing';
const ADMIN_STEP_IDS = {
  landing: 'adminStepLanding',
  mode: 'adminStepMode',
  event: 'adminStepEvent',
  scoremode: 'adminStepScoreMode',
  riders: 'adminStepRiders',
  run: 'adminStepRun',
  pastEvents: 'adminStepPastEvents',
  pastEvent: 'adminStepPastEvent',
};
function goToAdminStep(step) {
  const changed = adminStep !== step;
  adminStep = step;
  renderAdminStep();
  if (changed) scrollToTop(); // each wizard step starts at the top too
}
function renderAdminStep() {
  Object.entries(ADMIN_STEP_IDS).forEach(([key, id]) => {
    document.getElementById(id).classList.toggle('hidden', adminStep !== key);
  });
  if (adminStep === 'riders') renderRidersStepper();
  if (adminStep === 'run') renderAdminRunStep();
  if (adminStep === 'pastEvents') renderPastEventsList();
  if (adminStep === 'pastEvent') renderPastEventDetail();
}
document.getElementById('adminModeBackBtn').addEventListener('click', () => goToAdminStep('landing'));
document.getElementById('adminEventBackBtn').addEventListener('click', () => goToAdminStep('mode'));
document.getElementById('adminScoreModeBackBtn').addEventListener('click', () => goToAdminStep('event'));
// Every screen's Exit is the same action regardless of where it's tapped
// from — always fully leave Admin back to the dashboard (see
// exitAdminOverlay), never just a step back within the wizard.
['adminExitBtn', 'adminModeExitBtn', 'adminEventExitBtn', 'adminScoreModeExitBtn', 'adminRidersExitBtn', 'adminRunExitBtn', 'adminPastEventsExitBtn', 'adminPastEventExitBtn'].forEach((id) => {
  document.getElementById(id).addEventListener('click', exitAdminOverlay);
});
// Admin's own RunWidget is informational only — not tappable. Tapping a
// RunWidget to reach Admin is a Judge/Secretary/Production shortcut; inside
// Admin itself, going back to Landing is a deliberate action (End Event
// below), not something a stray tap on the status readout should trigger.

// ---------- Number of Riders (Aug 12) ----------
// A scalar total, not a roster — still no contestant/stock entry in this
// slice (see server/index.js). Lets every RunWidget show "RIDE N OF TOTAL"
// instead of an open-ended counter. Reachable as the last wizard step (Back
// -> Score Entry Mode for roughstock, or straight to Event Type for timed —
// Sept 1, 2026, see lastPickedEventCategory) or as a shortcut from Run's
// EDIT NUMBER OF RIDERS button (Back -> Run directly, skipping the whole
// setup chain since it's not changing) — ridersEditShortcut tracks which so
// Back/Finish know where to land.
let ridersEditShortcut = false;
let lastPickedEventCategory = null;
const DEFAULT_RIDER_COUNT = 20; // Oct 4, 2026: was 12 — too many is harmless, too few is an Admin headache
let pendingRiderCount = DEFAULT_RIDER_COUNT;
const RIDER_COUNT_MIN = 1;
const RIDER_COUNT_MAX = 99;
function renderRidersStepper() {
  document.getElementById('ridersCountValue').textContent = pendingRiderCount;
}
document.getElementById('ridersMinusBtn').addEventListener('click', () => {
  pendingRiderCount = Math.max(RIDER_COUNT_MIN, pendingRiderCount - 1);
  renderRidersStepper();
});
document.getElementById('ridersPlusBtn').addEventListener('click', () => {
  pendingRiderCount = Math.min(RIDER_COUNT_MAX, pendingRiderCount + 1);
  renderRidersStepper();
});
document.getElementById('ridersFinishBtn').addEventListener('click', () => {
  send({ type: 'admin:setRiderCount', count: pendingRiderCount });
  goToAdminStep('run');
});
document.getElementById('adminRidersBackBtn').addEventListener('click', () => {
  if (ridersEditShortcut) {
    goToAdminStep('run');
  } else {
    goToAdminStep(lastPickedEventCategory === 'roughstock' ? 'scoremode' : 'event');
  }
});
document.getElementById('editRidersBtn').addEventListener('click', () => {
  pendingRiderCount = riderCount != null ? riderCount : DEFAULT_RIDER_COUNT;
  ridersEditShortcut = true;
  goToAdminStep('riders');
});

// End Event: a real state change, not just navigation — the event this
// Admin picked is genuinely done, so Landing comes back looking fresh (no
// event highlighted) rather than quietly still showing the old one selected
// underneath. Two-tap guarded, same language as .reset-btn.armed — a stray
// touch against a rail shouldn't be able to end the event.
let endEventArmed = false;
let endEventArmTimer = null;
const END_EVENT_ARM_MS = 4000;
function setEndEventArmed(armed) {
  endEventArmed = armed;
  const btn = document.getElementById('endEventBtn');
  btn.classList.toggle('armed', armed);
  btn.textContent = armed ? 'TAP AGAIN TO END EVENT' : 'END EVENT';
  if (endEventArmTimer) { clearTimeout(endEventArmTimer); endEventArmTimer = null; }
  if (armed) endEventArmTimer = setTimeout(() => setEndEventArmed(false), END_EVENT_ARM_MS);
}
document.getElementById('endEventBtn').addEventListener('click', () => {
  if (!endEventArmed) {
    setEndEventArmed(true);
    return;
  }
  setEndEventArmed(false);
  send({ type: 'admin:endEvent' }); // resets eventStarted/riderCount/scoreMode/rideHistory server-side so every screen's widget reverts to grey
  adminEventChosen = false;
  highlightEventButtons();
  goToAdminStep('landing');
});

// ---------- Start Run: warn, don't block ----------
// Start Run always works — Admin can never get stuck mid-show waiting on a
// frozen or forgetful judge device. But advancing silently wipes whichever
// judge hasn't submitted the current ride yet (see resetJudgeWorkingState),
// so if anyone's missing, the first tap arms a warning instead of advancing
// — the same two-tap language as .reset-btn.armed, not a native confirm().
let startRunArmed = false;
let startRunArmTimer = null;
const START_RUN_ARM_MS = 4000;
// This device's own role (if it's a judge) is tracked locally via
// hasSubmittedThisRun, not peerSubmitted — the server never echoes a
// submission:status back to its own submitter (see server/index.js's
// `except: role` broadcast), so peerSubmitted[myRole] would otherwise
// always read as "missing" even right after that judge submits. Matters now
// that a judge's own device can also drive Admin (Aug 20, contextual action
// button below) and needs an accurate check here, not just Admin's own.
function missingSubmissions() {
  if (!currentRun) return [];
  const roles = JUDGE_ROLES_BY_MODE[serverState.mode] || JUDGE_ROLES_BY_MODE['2-judge'];
  return roles.filter((r) => (myRole && r === myRole) ? !hasSubmittedThisRun : !peerSubmitted[r]);
}
function setStartRunArmed(armed, missing) {
  startRunArmed = armed;
  const btn = document.getElementById('setRunBtn');
  btn.classList.toggle('armed', armed);
  if (armed) {
    const names = missing.map((r) => 'JUDGE ' + r.slice(-1)).join(', ');
    btn.textContent = `${names} NOT SUBMITTED — TAP AGAIN TO START`;
  } else {
    btn.textContent = 'START NEXT RIDE';
  }
  if (startRunArmTimer) { clearTimeout(startRunArmTimer); startRunArmTimer = null; }
  if (armed) startRunArmTimer = setTimeout(() => setStartRunArmed(false, []), START_RUN_ARM_MS);
}
document.getElementById('setRunBtn').addEventListener('click', () => {
  // No contestant/stock entry — the server just advances the ride sequence
  // and assigns the next number.
  if (startRunArmed) {
    setStartRunArmed(false, []);
    send({ type: 'run:set' });
    return;
  }
  const missing = missingSubmissions();
  if (missing.length) {
    setStartRunArmed(true, missing);
    return;
  }
  send({ type: 'run:set' });
});
function renderAdminRunStep() {
  setStartRunArmed(false, []);
  setEndEventArmed(false);
  renderRunWidgets();
  renderRideHistory();
}

// ---------- Contextual admin action button (Aug 20) ----------
// One button, shown on the Judge and Secretary/Production screens (not just
// Admin's own Run screen) — same rule everywhere: no event yet -> START
// EVENT (jump straight into the setup wizard); event underway -> NEXT RIDE
// (advance it), reusing the exact same warn-don't-block missing-submissions
// guard as Admin's own START NEXT RIDE button above. This, combined with the
// PIN trust window, is what lets a judge or secretary who's also the de
// facto operator act without detouring through the full Admin panel or
// re-entering the PIN if they've used it recently. Deliberately not colored
// to match the widget above it — same "two adjacent bright colors read as
// one blob" reasoning as .full-width-btn/#setRunBtn (see index.html).
let contextualArmed = false;
let contextualArmTimer = null;
function contextualActionLabel() {
  return eventStarted ? 'NEXT RIDE' : 'START EVENT';
}
function renderContextualActionButtons() {
  if (contextualArmed) return; // don't clobber the armed warning mid-countdown
  const label = contextualActionLabel();
  document.querySelectorAll('.admin-quick-action-btn').forEach((btn) => {
    btn.textContent = label;
  });
}
function setContextualArmed(armed, missing) {
  contextualArmed = armed;
  document.querySelectorAll('.admin-quick-action-btn').forEach((btn) => {
    btn.classList.toggle('armed', armed);
    if (armed) {
      const names = missing.map((r) => 'JUDGE ' + r.slice(-1)).join(', ');
      btn.textContent = `${names} NOT SUBMITTED — TAP AGAIN`;
    } else {
      btn.textContent = contextualActionLabel();
    }
  });
  if (contextualArmTimer) { clearTimeout(contextualArmTimer); contextualArmTimer = null; }
  if (armed) contextualArmTimer = setTimeout(() => setContextualArmed(false, []), START_RUN_ARM_MS);
}
// Lands the device back on its own role screen — used after a PIN prompt
// (or an already-trusted tap) fires the NEXT RIDE action, so the button's
// resulting state (advanced, or armed with a warning) is visible right
// where it was tapped from, instead of stranding the device on the PIN
// screen it may have just come from.
function returnToRoleScreen() {
  if (myRole && myRole.startsWith('judge')) showScreen('screen-judge');
  else if (isDisplayRole(myRole)) showScreen('screen-display');
}
function performContextualAction() {
  refreshPinTrust();
  if (!eventStarted) {
    // Same destination as Admin's own START NEW EVENT button on Landing —
    // skips straight to Mode, no separate confirmation needed.
    adminOverlayOpen = true;
    showScreen('screen-admin');
    buildEventButtons();
    goToAdminStep('mode');
    return;
  }
  returnToRoleScreen();
  const missing = missingSubmissions();
  if (missing.length && !contextualArmed) {
    setContextualArmed(true, missing);
    return;
  }
  setContextualArmed(false, []);
  send({ type: 'run:set' });
}
document.querySelectorAll('.admin-quick-action-btn').forEach((btn) => {
  btn.addEventListener('click', () => requestAdminAction(performContextualAction));
});

// ---------- RunWidget (Aug 12): one component, three instances ----------
// Judge, Secretary/Production, and Admin's Run screen each show the exact same
// three things — event name, ride number, and a WAITING/ACTIVE status — so
// they're rendered from this single function instead of three drifting
// per-screen readouts (which is exactly what happened across the last few
// rounds: Judge's header+banner, Admin's readout, and Secretary's
// run-header all ended up different). Admin's own event:setEvent resets
// runSeq to 0 server-side, so whenever currentRun is null the next Start
// Next Run tap is guaranteed to produce Ride 1 — showing "RIDE 1" up front
// (instead of a separate "not started" placeholder) tells whoever's
// looking exactly what happens next.
// allowQueued: only the Judge instance can show the orange "queued" state —
// it's specific to "this device submitted the active run and is waiting on
// Admin," which only means something for a judge. Secretary/Production and
// Admin's own widget never queue.
// Secretary/Production no longer has an entry here (Aug 12) — replaced by
// the ride-slot pager below, which is its own component since it needs to
// browse any declared ride, not just the live current one.
// isAdmin (Aug 20): Admin's own widget used to show the live ride as plain
// ACTIVE for as long as it was current, with no way to tell "still waiting
// on judges" apart from "everyone's in, ready for me to advance" — which
// read as a real inconsistency once Secretary's ride-slot pager started
// visibly flipping to SCORED the moment it's actually complete (see
// isRideComplete() below). The operator wants the same signal on
// Admin's screen, same wording as Secretary's.
const RUN_WIDGET_INSTANCES = [
  { event: 'judgeEventLabel', number: 'judgeRunNumber', status: 'judgeRunWidgetStatus', widget: 'judgeRunWidget', allowQueued: true },
  { event: 'adminRunEventLabel', number: 'adminRunNumberBig', status: 'adminRunWidgetStatus', widget: 'adminRunWidget', isAdmin: true },
];
// Riders is a declared total, not a hard cap — Start Next Ride never blocks
// on it (same warn-don't-block spirit as everywhere else), and riderCount
// still bounds the Secretary/Production ride-slot pager and the Riders
// wizard stepper. The ride-number readout itself used to append "OF TOTAL"
// (e.g. "RIDE 2 OF 12") — dropped per testing (Aug 20): once ride numbers were
// actually climbing during a real event, the suffix read as noise rather
// than the useful progress context it seemed like on paper. Kept as its own
// function, not inlined, so this is a one-line change to bring back if
// wanted later.
function formatRideNumber(n) {
  return `RIDE ${n}`;
}
function renderRunWidgets() {
  const eventLabel = eventConfig ? eventConfig.label.toUpperCase() : 'EVENT';
  const active = !!currentRun;

  RUN_WIDGET_INSTANCES.forEach(({ event, number, status, widget, allowQueued, isAdmin }) => {
    const eventEl = document.getElementById(event);
    const numberEl = document.getElementById(number);
    const statusEl = document.getElementById(status);
    const widgetEl = document.getElementById(widget);
    if (!widgetEl) return;

    // Owed (green/ACTIVE): only meaningful for the Judge instance — this
    // device still has a score to submit for the live ride. Every other
    // case (no ride live yet, or this judge already submitted) reads as the
    // same orange WAITING state (Aug 20) — merged from what used to be two
    // different colors for what was, from this device's point of view, the
    // identical situation: nothing to do right now, Admin has to act. This
    // is what collapsed the widget from 4 states down to 3.
    // (Sept 30, 2026: stays green through the ~1s SUBMITTING… beat.)
    const owed = allowQueued ? (active && (!hasSubmittedThisRun || !!submitInFlight)) : active;
    // Admin-only fourth state, layered on top of "owed": once every active
    // judge has actually submitted for the live ride, Admin's widget reads
    // SCORED (green, same label and meaning as Secretary's pager) instead of
    // plain ACTIVE — missingSubmissions() already correctly answers "has
    // everyone submitted" for any device, Admin included, now that its
    // underlying peerSubmitted data gets replayed on reconnect/testConnection
    // (see the Aug 20 real-device bug hunt).
    // !! matters here, not just style: classList.toggle(name, force) treats
    // an explicit `undefined` force as "argument omitted" (flips the class
    // instead of forcing it), and isAdmin is undefined (not false) for every
    // non-admin instance — without coercing to a real boolean, 'scored' got
    // toggled ON for the Judge widget the first time this ran, instead of
    // staying off (found immediately by the existing regression suite).
    const allSubmitted = !!(isAdmin && active && missingSubmissions().length === 0);

    widgetEl.classList.toggle('not-started', !eventStarted);
    widgetEl.classList.toggle('waiting', eventStarted && !owed);
    widgetEl.classList.toggle('active', eventStarted && owed && !allSubmitted);
    widgetEl.classList.toggle('scored', eventStarted && owed && allSubmitted);

    if (!eventStarted) {
      // No event picked yet this session — the status stripe keeps its
      // normal "waiting" copy; only the main readout changes, since there's
      // no event name or ride number to show.
      if (statusEl) statusEl.textContent = 'WAITING FOR ADMIN';
      if (eventEl) eventEl.textContent = '';
      if (numberEl) numberEl.textContent = 'NO EVENT STARTED';
    } else if (owed && allSubmitted) {
      if (statusEl) statusEl.textContent = 'SCORED';
      if (eventEl) eventEl.textContent = eventLabel;
      if (numberEl) numberEl.textContent = formatRideNumber(currentRun.runNumber);
    } else if (owed) {
      if (statusEl) statusEl.textContent = 'ACTIVE';
      if (eventEl) eventEl.textContent = eventLabel;
      if (numberEl) numberEl.textContent = formatRideNumber(currentRun.runNumber);
    } else {
      // Waiting for either reason above — the ride to point at is the next
      // one to act on: the upcoming ride if none is live yet, or the one
      // after the live ride if this judge has already submitted it.
      if (statusEl) statusEl.textContent = 'WAITING FOR ADMIN';
      if (eventEl) eventEl.textContent = eventLabel;
      if (numberEl) numberEl.textContent = formatRideNumber(currentRun ? currentRun.runNumber + 1 : 1);
    }
  });

  renderContextualActionButtons();
  renderJudgeWaitingState();
}

// ---------- Judge waiting state (Sept 30, 2026) ----------
//  once a judge has submitted and is waiting on Admin, seeing (and
// being able to tap) the next ride's scoring UI was confusing. The scoring
// area now only exists on screen while this judge actually owes a score for
// a live ride; otherwise a plain waiting card takes its place. Same "owed"
// definition as the Judge RunWidget's green ACTIVE state above, so the two
// can never disagree.
let lastSubmission = null;
function submissionSummaryText(sub) {
  const { payload, officialResult } = sub;
  const isRough = eventConfig && eventConfig.category === 'roughstock';
  if (officialResult && isRough && hasStockOnlyFlag(payload.flags) && payload.stockScore != null) return `${officialResult} — STOCK ${payload.stockScore.toFixed(1)}`;
  if (officialResult && isRough && hasScoreVisibleFlag(payload.flags)) return `${officialResult} — ${payload.total.toFixed(1)}`;
  if (officialResult) return officialResult;
  if (isRough) return payload.total.toFixed(1);
  return payload.penaltyTotal > 0 ? `+${payload.penaltyTotal} PENALTY` : 'NO PENALTY';
}
function renderJudgeWaitingState() {
  const card = document.getElementById('judgeWaitingCard');
  const area = document.getElementById('judgeScoringArea');
  if (!card || !area) return;
  // While the SUBMITTING… beat runs, keep the scoring area (and its
  // animating button) on screen even though hasSubmittedThisRun is true.
  const owed = eventStarted && !!currentRun && (!hasSubmittedThisRun || !!submitInFlight);
  area.classList.toggle('hidden', !owed);
  card.classList.toggle('hidden', owed);
  if (owed) return;
  const submittedEl = document.getElementById('jwSubmitted');
  const msgEl = document.getElementById('jwMessage');
  const editBtn = document.getElementById('waitingEditBtn');
  const submittedThisRide = !!currentRun && hasSubmittedThisRun && !!lastSubmission && lastSubmission.runId === currentRun.runId;
  submittedEl.classList.toggle('hidden', !submittedThisRide);
  editBtn.classList.toggle('hidden', !submittedThisRide);
  if (!eventStarted) {
    msgEl.textContent = 'Scoring opens once Admin starts the event.';
  } else if (!currentRun) {
    msgEl.textContent = 'Scoring opens when Admin starts Ride 1.';
  } else if (submittedThisRide) {
    document.getElementById('jwSubmittedTitle').textContent = `RIDE ${currentRun.runNumber} SUBMITTED`;
    const valueEl = document.getElementById('jwSubmittedValue');
    valueEl.textContent = submissionSummaryText(lastSubmission);
    valueEl.classList.toggle('flagged', !!lastSubmission.officialResult);
    msgEl.textContent = `Scoring opens when Admin starts Ride ${currentRun.runNumber + 1}.`;
  } else {
    // Submitted this ride but this device lost the details (e.g. page
    // reload) — still waiting, just nothing to show or edit.
    msgEl.textContent = `Scoring opens when Admin starts Ride ${currentRun.runNumber + 1}.`;
  }
}

function buildEventButtons() {
  const wrap = document.getElementById('eventGroups');
  wrap.innerHTML = '';
  const categories = [...new Set(EVENT_OPTIONS.map((ev) => ev.category))];
  categories.forEach((cat) => {
    const block = document.createElement('div');
    block.className = 'admin-block';
    block.innerHTML = `<h3>${EVENT_CATEGORY_LABELS[cat] || cat}</h3>`;
    const list = document.createElement('div');
    list.className = 'event-list';
    EVENT_OPTIONS.filter((ev) => ev.category === cat).forEach((ev) => {
      const b = document.createElement('button');
      b.className = 'opt-btn event-opt-btn';
      b.textContent = ev.label;
      b.dataset.eventId = ev.id;
      b.addEventListener('click', () => {
        send({ type: 'admin:setEvent', eventId: ev.id });
        // First explicit event choice this session — from here on, the
        // picker is allowed to show a highlighted selection.
        adminEventChosen = true;
        highlightEventButtons();
        // Picking an event advances to Score Entry Mode (roughstock) or
        // straight to Riders (timed, which has no score-entry choice) —
        // either way a fresh event needs its own rider count declared
        // before Admin starts running it, so reset the pending stepper.
        pendingRiderCount = DEFAULT_RIDER_COUNT;
        ridersEditShortcut = false;
        lastPickedEventCategory = ev.category;
        goToAdminStep(ev.category === 'roughstock' ? 'scoremode' : 'riders');
      });
      list.appendChild(b);
    });
    block.appendChild(list);
    wrap.appendChild(block);
  });
  highlightEventButtons();
}
// Aug 12: the server always has *some* eventId/mode (it needs values to
// run), but neither should read as "already chosen" when Admin opens the
// Event Type or Judge Mode screen — nothing highlights until Admin actually
// taps one this pass through the wizard. Mode's own screen auto-advances on
// tap (see the .opt-btn[data-mode] listener above) so it never needs a
// persistent highlight the way Event Type's re-visitable picker does.
let adminEventChosen = false;
function highlightEventButtons() {
  document.querySelectorAll('#eventGroups .opt-btn').forEach((btn) => {
    btn.classList.toggle('selected', adminEventChosen && btn.dataset.eventId === serverState.eventId);
  });
}

// PairingRow, one per active role: device name + live connection state.
// Rendered into both Landing's full Devices block and Run's compact status
// widget (Aug 12) — same live roster feed, two places Admin might be
// looking, so both stay current off the same 5s roster heartbeat rather than
// needing separate wiring.
function renderRoster(roster) {
  highlightEventButtons();
  renderRosterInto('rosterList', roster);
  renderRosterInto('rosterListRunStep', roster);
}
// ---------- Network test (TEST NETWORK on Admin's landing screen) ----------
// The server sends every connected device a test message and times each
// reply; the Devices list then shows "✔ 24 ms" per device, or "✗ no reply"
// for a device that looks connected but didn't answer within 3 seconds.
let netTest = null;   // { testId, results: { role: ms | null }, done }
let lastRoster = null;
function setTestNetBtnBusy(busy) {
  // Both TEST NETWORK buttons (Landing and the running event's Devices block).
  document.querySelectorAll('.test-net-btn').forEach((btn) => {
    btn.disabled = busy;
    btn.textContent = busy ? 'TESTING…' : 'TEST NETWORK';
  });
}
function netTestLabel(role, info) {
  if (!netTest || !info.connected) return '';
  const r = netTest.results[role];
  if (typeof r === 'number') return `<span class="net-test-result ok">✔ ${r} ms</span>`;
  if (netTest.done) return '<span class="net-test-result bad">✗ no reply</span>';
  return '<span class="net-test-result">…</span>';
}
function showNetTestFlash() {
  let el = document.getElementById('netTestFlash');
  if (!el) {
    el = document.createElement('div');
    el.id = 'netTestFlash';
    el.className = 'net-test-flash';
    el.textContent = 'NETWORK TEST ✔';
    document.body.appendChild(el);
  }
  el.classList.add('show');
  clearTimeout(showNetTestFlash.timer);
  showNetTestFlash.timer = setTimeout(() => el.classList.remove('show'), 1500);
}

// 2-judge mode: the seat screen hides JUDGE 3 and JUDGE 4 (shown again in
// 4-judge mode). The mode comes from the roster the server sends every
// device, including ones that haven't picked a seat yet.
function updateJudgeSeatButtons() {
  const fourJudges = serverState.mode === '4-judge';
  document.querySelectorAll('#screen-role .role-btn[data-role="judge3"], #screen-role .role-btn[data-role="judge4"]')
    .forEach((btn) => { btn.hidden = !fourJudges; });
}

function renderRosterInto(containerId, roster) {
  const list = document.getElementById(containerId);
  if (!list) return;
  list.innerHTML = '';
  Object.entries(roster).forEach(([role, info]) => {
    // Admin is an overlay any device can enter, not a device that registers
    // its own WS connection — it never appears as a real roster slot.
    if (role === 'admin' || !info.active) return;
    const paired = !!info.deviceName;
    const row = document.createElement('div');
    row.className = 'pairing-row' + (paired && info.connected ? ' online' : '');
    row.innerHTML = `
      <div class="pairing-row-id">
        <div class="pairing-row-role">${roleLabel(role)}</div>
        <div class="pairing-row-device">${paired ? info.deviceName : 'not paired'}</div>
      </div>
      <span class="pairing-row-state${info.connected ? ' connected' : ''}">${info.connected ? '✔ connected' : 'offline'}${netTestLabel(role, info)}</span>`;
    list.appendChild(row);
  });
}

// ---------- Past events archive (Oct 4, 2026, Admin only) ----------
// Starting a new event (or END EVENT) used to wipe the previous event's ride
// history. The server now archives it and saves it to disk
// (server/data/event-history.json), and pushes the list to Admin devices.
let pastEvents = [];
let pastEventsReturnStep = 'landing';
let viewedPastEventId = null;
function formatEventDate(ts) {
  if (!ts) return '';
  const d = new Date(ts);
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' }) + ' · ' +
    d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
}
function renderPastEventsList() {
  const wrap = document.getElementById('pastEventsList');
  if (!wrap) return;
  if (!pastEvents.length) {
    wrap.innerHTML = '<div class="history-empty">No past events yet. Events are saved here when you start a new event or tap END EVENT.</div>';
    return;
  }
  wrap.innerHTML = '';
  [...pastEvents].reverse().forEach((ev) => {
    const b = document.createElement('button');
    b.className = 'past-event-btn';
    const rides = (ev.rides || []).length;
    b.innerHTML = `<div class="past-event-name">${(ev.eventLabel || '').toUpperCase()}</div>
      <div class="past-event-meta">${formatEventDate(ev.startedAt || ev.endedAt)} · ${rides} ride${rides === 1 ? '' : 's'} · ${ev.mode === '4-judge' ? '4 judges' : '2 judges'}${ev.interrupted ? ' · server stopped' : ''}</div>`;
    b.addEventListener('click', () => {
      viewedPastEventId = ev.id;
      goToAdminStep('pastEvent');
    });
    wrap.appendChild(b);
  });
}
function renderPastEventDetail() {
  const ev = pastEvents.find((e) => e.id === viewedPastEventId);
  const title = document.getElementById('pastEventTitle');
  const metaEl = document.getElementById('pastEventMeta');
  const wrap = document.getElementById('pastEventRides');
  if (!ev) { title.textContent = 'Event not found'; metaEl.textContent = ''; wrap.innerHTML = ''; return; }
  title.textContent = ev.eventLabel;
  metaEl.textContent = formatEventDate(ev.startedAt || ev.endedAt);
  renderHistoryEntriesInto(wrap, ev.rides || [], 'No rides recorded.');
}
function openPastEvents(fromStep) {
  pastEventsReturnStep = fromStep;
  goToAdminStep('pastEvents');
}
document.getElementById('pastEventsBtnLanding').addEventListener('click', () => openPastEvents('landing'));
document.getElementById('pastEventsBtnRun').addEventListener('click', () => openPastEvents('run'));
document.getElementById('pastEventsBackBtn').addEventListener('click', () => goToAdminStep(pastEventsReturnStep));
document.getElementById('pastEventBackBtn').addEventListener('click', () => goToAdminStep('pastEvents'));

// ---------- Ride History (Sept 1, 2026, Admin only) ----------
// A simple chronological log of past rides this event — server-maintained
// (see finalizeCurrentRunIntoHistory in server/index.js), pushed fresh
// whenever it changes and whenever Admin opens the overlay. Most-recent-
// first, since that's what an operator glancing at the list actually wants.
let rideHistory = [];
function renderRideHistory() {
  const wrap = document.getElementById('historyList');
  if (!wrap) return;
  renderHistoryEntriesInto(wrap, rideHistory, 'No rides yet this event.');
}
// Oct 4, 2026: shared by the live event's Ride History and the Past Events
// archive. Archived entries carry their own scoreVisible/stockOnly lists
// (server-side), so they render correctly even when the currently-loaded
// event is a different one.
function renderHistoryEntriesInto(wrap, entries, emptyText) {
  if (!entries.length) {
    wrap.innerHTML = `<div class="history-empty">${emptyText}</div>`;
    return;
  }
  wrap.innerHTML = [...entries].reverse().map((entry) => {
    const hasScoreVisibleFlag = (flags) => {
      const list = entry.scoreVisibleOverrides || (eventConfig && eventConfig.scoreVisibleOverrides) || [];
      return !!(flags && flags.some((f) => list.includes(f)));
    };
    const hasStockOnlyFlag = (flags) => {
      const list = entry.stockOnlyOverrides || (eventConfig && eventConfig.stockOnlyOverrides) || [];
      return !!(flags && flags.some((f) => list.includes(f)));
    };
    const disqualifying = !!entry.officialResult;
    const judgeRoles = entry.mode === '4-judge' ? ['judge1', 'judge2', 'judge3', 'judge4'] : ['judge1', 'judge2'];
    const judgesText = judgeRoles.map((r) => {
      const j = entry.judges[r];
      const label = 'J' + r.slice(-1);
      if (!j) return `${label}: —`;
      // Re-ride score visibility (Sept 2, 2026): a judge's own officialResult
      // (RE-RIDE, etc.) still hides the number for a normal disqualifying
      // call, but for the specific override flags eventConfig marks as
      // score-visible (see hasScoreVisibleFlag) the rider actually got a
      // real score and needs to see it — the ride-level summary above stays
      // "RE-RIDE" only (still officially undecided), but each judge's own
      // line here shows both.
      if (j.officialResult) {
        if (entry.category === 'roughstock' && j.stockScore != null && hasStockOnlyFlag(j.flags)) {
          return `${label}: <b>${j.officialResult} — STOCK ${j.stockScore.toFixed(1)}</b>`;
        }
        if (entry.category === 'roughstock' && j.total != null && hasScoreVisibleFlag(j.flags)) {
          return `${label}: <b>${j.officialResult} — ${j.total.toFixed(1)}</b>`;
        }
        return `${label}: <b>${j.officialResult}</b>`;
      }
      if (entry.category === 'roughstock' && j.total != null) return `${label}: <b>${j.total.toFixed(1)}</b>`;
      if (entry.category === 'timed') return `${label}: <b>${j.penaltyTotal > 0 ? '+' + j.penaltyTotal : '0'}</b>`;
      return `${label}: <b>✔</b>`;
    }).join('&nbsp; &nbsp;');
    let officialHtml;
    if (disqualifying) {
      const stock = entry.stockOfficial != null ? `<div class="history-stock">STOCK ${formatOfficialScore(entry.stockOfficial)}</div>` : '';
      officialHtml = `<div class="history-official-group"><div class="history-official disqualifying">${entry.officialResult}</div>${stock}</div>`;
    } else if (entry.official != null) {
      const rr = entry.rerideBy && entry.rerideBy.length ? `<div class="history-reride">RE-RIDE ${entry.rerideBy.map((r) => 'J' + r.slice(-1)).join(', ')}</div>` : '';
      officialHtml = `<div class="history-official-group"><div class="history-official">${formatOfficialScore(entry.official)}</div>${rr}</div>`;
    } else {
      officialHtml = `<div class="history-official disqualifying">SEE BELOW</div>`;
    }
    return `<div class="history-entry${disqualifying ? ' disqualifying' : ''}">
      <div class="history-head">
        <div class="history-ride">RIDE ${entry.runNumber} — ${entry.eventLabel.toUpperCase()}</div>
        ${officialHtml}
      </div>
      <div class="history-judges">${judgesText}</div>
    </div>`;
  }).join('');
}

// ---------- Judge screen: event config rendering ----------
// Tracks the eventId (and, Sept 1, 2026, scoreMode) this screen was last
// actually configured for — the server resends 'event:config'
// unconditionally on every 'hello' (including a reconnect after a phone
// slept, or a tab regaining focus), not just when Admin genuinely changes
// something. Without this guard, renderJudgeScreenForConfig() used to
// rebuild the flag buttons and reset this device's own working state (see
// resetJudgeWorkingState, moved out entirely — now driven only by
// onNewRun()'s isNewRun check) on every single reconnect, which is what
// silently wiped a judge's already-submitted status back to a fresh,
// unsubmitted ride-1-looking state (found in testing, Aug 20). Skipping the
// rebuild entirely when nothing relevant has actually changed fixes that at
// the source, rather than just papering over one downstream symptom of it.
let lastRenderedEventId = null;
let lastRenderedScoreMode = null;
function renderJudgeScreenForConfig() {
  if (!eventConfig) return;
  if (eventConfig.id === lastRenderedEventId && scoreMode === lastRenderedScoreMode) return;
  lastRenderedEventId = eventConfig.id;
  lastRenderedScoreMode = scoreMode;
  const isRoughstock = eventConfig.category === 'roughstock';
  const isSplit = isRoughstock && scoreMode !== 'total';
  const isTotal = isRoughstock && scoreMode === 'total';
  document.getElementById('roughstockFields').classList.toggle('hidden', !isSplit);
  document.getElementById('totalScoreField').classList.toggle('hidden', !isTotal);
  document.getElementById('penaltyTotalRow').classList.toggle('hidden', isRoughstock);
  document.getElementById('judgeEventLabel').textContent = eventConfig.label;

  if (isSplit) {
    document.getElementById('riderLabel').textContent = eventConfig.scoring.fields[0].label;
    document.getElementById('stockLabel').textContent = eventConfig.scoring.fields[1].label;
    document.getElementById('totalLabel').textContent = eventConfig.scoring.totalLabel;
  }
  if (!isRoughstock) {
    document.getElementById('penaltyTotalLabel').textContent = eventConfig.scoring.totalLabel || 'Total Penalty';
  }

  document.getElementById('swLabel').textContent = (eventConfig.stopwatch && eventConfig.stopwatch.label) || 'TIME';
  document.getElementById('judgeStopwatchWrap').classList.toggle('hidden', !eventConfig.stopwatch.enabled);

  // Score/Timer tabs only apply to roughstock — the only family with both a
  // score card and a timer. Timed events (Sept 1, 2026: no timer/clock at
  // all per feedback — a separate Timers viewer role now owns the
  // actual official time) show neither the tabs nor the timer pane, just
  // the flag grid and Total Penalty readout in scorePane. No screen
  // branches on an event name, only on eventConfig.category/scoreMode.
  document.getElementById('judgeTabs').classList.toggle('hidden', !isRoughstock);
  if (!isRoughstock) {
    document.getElementById('timerPane').classList.add('hidden');
    document.getElementById('scorePane').classList.remove('hidden');
  }

  buildFlagButtons();
  renderPenaltyTotal();
  // No resetJudgeWorkingState() here (Aug 20) — this function is now purely
  // about the event's static UI (labels, fields, flag buttons), which is
  // genuinely safe to (re)configure. Per-run working state is reset only by
  // onNewRun()'s isNewRun check, keyed on the run actually changing rather
  // than on this device merely reconnecting.
}

function setJudgePane(pane) {
  judgeActivePane = pane;
  document.getElementById('timerPane').classList.toggle('hidden', pane !== 'timer');
  document.getElementById('scorePane').classList.toggle('hidden', pane !== 'score');
  document.getElementById('tabTimerBtn').classList.toggle('active', pane === 'timer');
  document.getElementById('tabScoreBtn').classList.toggle('active', pane === 'score');
}
document.getElementById('tabTimerBtn').addEventListener('click', () => setJudgePane('timer'));
document.getElementById('tabScoreBtn').addEventListener('click', () => setJudgePane('score'));

function setPenaltyPanelOpen(open) {
  penaltyPanelOpen = open;
  document.getElementById('penaltyPanel').classList.toggle('hidden', !open);
  document.getElementById('penaltyToggleBtn').setAttribute('aria-expanded', String(open));
  updatePenaltyToggleButton();
}
document.getElementById('penaltyToggleBtn').addEventListener('click', () => setPenaltyPanelOpen(!penaltyPanelOpen));

// +PENALTY reports its own count so a collapsed flag is never a hidden one —
// the badge appears whenever any non-promoted flag is active, regardless of
// event family.
function updatePenaltyToggleButton() {
  if (!eventConfig) return;
  const btn = document.getElementById('penaltyToggleBtn');
  const labelSpan = document.getElementById('penaltyToggleLabel');
  const primaryIds = eventConfig.primaryFlags || [];
  const panelFlagIds = (eventConfig.flags || [])
    .filter((f) => !primaryIds.includes(f.id))
    .map((f) => f.id);
  const count = panelFlagIds.filter((id) => activeFlags.has(id)).length;
  labelSpan.textContent = `${penaltyPanelOpen ? '−' : '+'} PENALTY`;
  let badge = btn.querySelector('.penalty-badge');
  if (count > 0) {
    if (!badge) {
      badge = document.createElement('span');
      badge.className = 'penalty-badge';
      btn.appendChild(badge);
    }
    badge.textContent = String(count);
  } else if (badge) {
    badge.remove();
  }
  btn.classList.toggle('flagged', count > 0);
}

// Promoted flags (eventConfig.primaryFlags — RE-RIDE/NO SCORE on roughstock,
// NO TIME/RERUN on timed) render into the always-visible primaryFlagGrid;
// everything else in eventConfig.flags collapses behind +PENALTY. Same
// function handles every event family — only the config differs. Multiple
// flags can be active at once (a plain Set, not a single-select) — this is
// what lets a timed run have e.g. both Barrier and One Hind Foot active
// together (Sept 1, 2026 — dev note: "more than one penalty needs
// to be selectable where applicable").
function buildFlagButtons() {
  const primaryGrid = document.getElementById('primaryFlagGrid');
  const grid = document.getElementById('flagGrid');
  primaryGrid.innerHTML = '';
  grid.innerHTML = '';
  const primaryIds = eventConfig.primaryFlags || [];
  (eventConfig.flags || []).forEach((flag) => {
    const b = document.createElement('button');
    b.className = 'flag-btn';
    b.textContent = flag.label;
    b.dataset.flagId = flag.id;
    b.addEventListener('click', () => {
      if (activeFlags.has(flag.id)) activeFlags.delete(flag.id);
      else activeFlags.add(flag.id);
      b.classList.toggle('active', activeFlags.has(flag.id));
      renderOfficialResultBanner();
      renderScoreFields(); // NO SCORE locks rider at 0 / swaps full-score stepper for stock
      updatePenaltyToggleButton();
      renderPenaltyTotal();
      maybeSendEditingStatus();
    });
    (primaryIds.includes(flag.id) ? primaryGrid : grid).appendChild(b);
  });
}

// ---------- Official result override (RE-RIDE, NO SCORE, NO TIME, RERUN, DQ...) ----------
function currentOfficialResult() {
  if (!eventConfig || !eventConfig.overrides) return null;
  // Oct 4, 2026: a blocking call (NO SCORE) outranks RE-RIDE if a judge
  // somehow taps both — NO SCORE is the one that changes the official result.
  const visible = eventConfig.scoreVisibleOverrides || [];
  for (const flag of eventConfig.flags || []) {
    if (activeFlags.has(flag.id) && eventConfig.overrides[flag.id] && !visible.includes(flag.id)) {
      return eventConfig.overrides[flag.id];
    }
  }
  for (const flag of eventConfig.flags || []) {
    if (activeFlags.has(flag.id) && eventConfig.overrides[flag.id]) {
      return eventConfig.overrides[flag.id];
    }
  }
  return null;
}
// Only shown while this judge is still actively deciding a flag for the LIVE
// entry, not once they've already submitted (Aug 20, found in testing testing a
// real "NO SCORE" ride twice): CONTINUE returns a queued judge to this same
// screen without touching activeFlags at all (that's deliberate — the flag
// buttons themselves still show what was submitted), but nothing used to
// re-check this banner on the way back, so it just sat there reading
// "OFFICIAL RESULT: NO SCORE" underneath a widget that had already moved on
// to point at the next ride — a frozen leftover from the ride just
// submitted, not anything currently true or actionable. Gating on
// hasSubmittedThisRun (and re-rendering this from the CONTINUE handler
// below) is what actually clears it.
// Sept 2, 2026 (re-ride score visibility): when the active override is one
// eventConfig marks as score-visible (currently just RE-RIDE), append a
// short hint that the score being entered below still counts — a judge
// seeing a big red "OFFICIAL RESULT: RE-RIDE" banner could otherwise
// reasonably assume the score doesn't matter and not bother entering one,
// which is exactly backwards: the rider needs to see that score to decide
// whether to keep it or take the re-ride.
function renderOfficialResultBanner() {
  const banner = document.getElementById('officialResultBanner');
  const result = currentOfficialResult();
  if (result && !hasSubmittedThisRun) {
    let hint = '';
    if (isNoScoreActive()) {
      hint = 'Rider score is 0 — still enter the stock score for stock awards.';
    } else if (hasScoreVisibleFlag(Array.from(activeFlags))) {
      hint = 'Score below still counts toward the official total.';
    }
    const head = isBlockingSubmission({ officialResult: result, flags: Array.from(activeFlags) })
      ? `OFFICIAL RESULT: ${result}`
      : `${result} FLAGGED`;
    banner.innerHTML = hint ? `${head}<div class="official-result-hint">${hint}</div>` : head;
    banner.classList.remove('hidden');
  } else {
    banner.classList.add('hidden');
  }
}

// "Entering Score…" (Sept 1, 2026): sent once per run, the first time this
// judge touches anything on the score screen — not on every tap, so a
// per-run flag gates it. Also called directly (bypassing the "already
// sent" gate) right when EDIT SCORE is tapped, since revising an
// already-submitted score is itself "starting to change it" — see that
// button's own handler below.
function maybeSendEditingStatus() {
  if (hasSentEditingThisRun || hasSubmittedThisRun || !currentRun || !myRole) return;
  hasSentEditingThisRun = true;
  send({ type: 'score:editing', runId: currentRun.runId, role: myRole });
}

// ---------- Stopwatch: single START/STOP toggle + RESET. Qualification
// events (roughstock) auto-stop at the config's qualificationSeconds (8s) —
// the ride is judged on that qualifying window, not on however long it takes
// someone to tap Stop. Timed events have no stopwatch at all (Sept 1, 2026 —
// a dedicated Timers viewer role owns the official time instead).
function stopStopwatchTimer() {
  if (swTimer) clearInterval(swTimer);
  swTimer = null;
}
function qualificationCapMs() {
  if (eventConfig && eventConfig.stopwatch.mode === 'qualification') {
    return eventConfig.stopwatch.qualificationSeconds * 1000;
  }
  return null;
}
function setStopwatchToggle(running) {
  const btn = document.getElementById('swToggle');
  btn.textContent = running ? 'STOP' : 'START';
  btn.classList.toggle('running', running);
}
function renderStopwatch() {
  const secs = swElapsedMs / 1000;
  const liveText = secs.toFixed(2);
  document.getElementById('stopwatchDisplay').textContent = liveText;
  document.getElementById('stopwatchGhost').textContent = liveText.replace(/[0-9]/g, '8');
  if (eventConfig && eventConfig.stopwatch.mode === 'qualification') {
    const qualified = secs >= eventConfig.stopwatch.qualificationSeconds;
    document.getElementById('judgeStopwatchWrap').classList.toggle('qualified', qualified);
    const banner = document.getElementById('qualBanner');
    banner.classList.toggle('hidden', !qualified);
    banner.textContent = `✔ QUALIFIED — ${eventConfig.stopwatch.qualificationSeconds.toFixed(2)}`;
  }
}
function startStopwatch() {
  if (swRunning) return;
  swRunning = true;
  swStartedAt = Date.now() - swElapsedMs;
  setStopwatchToggle(true);
  swTimer = setInterval(() => {
    const cap = qualificationCapMs();
    swElapsedMs = Date.now() - swStartedAt;
    if (cap != null && swElapsedMs >= cap) {
      swElapsedMs = cap;
      stopStopwatch();
      // Capped out at the qualifying window — RESET is the only way back in,
      // so a re-tap of START can't instantly re-cap at the same instant.
      document.getElementById('swToggle').disabled = true;
    }
    renderStopwatch();
  }, 30);
}
function stopStopwatch() {
  swRunning = false;
  stopStopwatchTimer();
  setStopwatchToggle(false);
}
document.getElementById('swToggle').addEventListener('click', () => {
  if (swRunning) stopStopwatch();
  else startStopwatch();
});
document.getElementById('swReset').addEventListener('click', () => {
  stopStopwatch();
  swElapsedMs = 0;
  document.getElementById('swToggle').disabled = false;
  document.getElementById('judgeStopwatchWrap').classList.remove('qualified');
  renderStopwatch();
});

// ---------- Score steppers ----------
// Scoped to [data-field] (Aug 12): the Admin Riders screen reuses the same
// .step-btn/.stepper markup for its own +/- control, which has no
// data-field/data-delta of its own — a bare .step-btn selector here would
// also bind (and crash on) those buttons. 'totalScore' (Sept 1, 2026, full-
// score mode) has fixed 0-50 bounds rather than reading them from
// eventConfig.scoring.fields, since it's a UI-layer setting rather than a
// per-event config value.
document.querySelectorAll('.step-btn[data-field]').forEach((btn) => {
  btn.addEventListener('click', () => {
    const field = btn.dataset.field;
    const delta = parseFloat(btn.dataset.delta);
    let min, max;
    if (field === 'totalScore') {
      min = 0; max = 50;
    } else {
      const cfgField = eventConfig.scoring.fields.find((f) => f.id === field);
      min = cfgField.min; max = cfgField.max;
    }
    let val = scoreValues[field] + delta;
    val = Math.max(min, Math.min(max, val));
    scoreValues[field] = val;
    renderScoreFields();
    maybeSendEditingStatus();
  });
});
function renderScoreFields() {
  // NO SCORE (Oct 4, 2026): rider shows 0.0 and is locked; the judge's
  // underlying riderScore is kept so un-tapping NO SCORE restores it. In
  // full-score mode the 0-50 stepper is swapped for a 0-25 stock stepper.
  const noScore = isNoScoreActive();
  const riderShown = noScore ? 0 : scoreValues.riderScore;
  document.getElementById('riderValue').textContent = riderShown.toFixed(1);
  document.getElementById('stockValue').textContent = scoreValues.stockScore.toFixed(1);
  document.getElementById('totalValue').textContent = (riderShown + scoreValues.stockScore).toFixed(1);
  document.getElementById('totalScoreValue').textContent = scoreValues.totalScore.toFixed(1);
  const nsStock = document.getElementById('noScoreStockValue');
  if (nsStock) nsStock.textContent = scoreValues.stockScore.toFixed(1);
  const riderField = document.getElementById('riderField');
  if (riderField) {
    riderField.classList.toggle('locked', noScore);
    riderField.querySelectorAll('.step-btn').forEach((b) => { b.disabled = noScore; });
  }
  const riderNote = document.getElementById('riderNoScoreNote');
  if (riderNote) riderNote.classList.toggle('hidden', !noScore);
  const fullField = document.getElementById('fullTotalField');
  const nsField = document.getElementById('noScoreStockField');
  if (fullField && nsField) {
    fullField.classList.toggle('hidden', noScore);
    nsField.classList.toggle('hidden', !noScore);
  }
}

// ---------- Run lifecycle ----------
function onNewRun(isNewRun) {
  // Reset this device's own working state (hasSubmittedThisRun, score
  // inputs, etc.) BEFORE rendering below — only for a genuinely new run,
  // never as a side effect of a device simply reconnecting and being told
  // again about the run already in progress (see the isNewRun comment at
  // the 'run:current' case above; found in testing — a judge who'd already
  // submitted got silently reset after their phone woke from sleep).
  // Ordering still matters when it IS a new run (Aug 20 fix): resetting
  // AFTER the render below would leave the widget's "owed" check reading
  // the previous run's stale hasSubmittedThisRun for one render, showing
  // the wrong ride number.
  if (isNewRun) {
    resetJudgeWorkingState();
    resetDisplayTable();
  }
  // renderAdminRunStep() -> renderRunWidgets() keeps every screen's RunWidget
  // (Judge, Admin) in sync with whatever run this is — safe and cheap to do
  // unconditionally, reconnect or not, since by this point it's rendering
  // from either fresh (new-run) or already-correct (reconnect) state.
  renderAdminRunStep();
  // Secretary/Production's ride-slot pager snaps back to whichever ride is
  // now active every time Admin advances — this is a live tool tracking the
  // arena, not a static archive, so the default is always "show me what's
  // happening right now" even if someone had paged away to peek at another
  // ride. currentRun null (End Event, or a brand-new event) resets to Ride 1.
  // Also harmless/desirable to redo on a reconnect for the same reason.
  viewedRideNumber = currentRun ? currentRun.runNumber : 1;
  renderRideSlotPager();
  // A judge may still be sitting on the Submitted confirmation for the
  // previous rider when Admin pushes the next run — don't leave them
  // stranded there once their working state has moved on underneath them.
  // Only for a genuinely new run — a judge correctly sitting on this screen
  // after really submitting should stay there through a mere reconnect.
  if (isNewRun && myRole && myRole.startsWith('judge') && document.querySelector('.screen.active').id === 'screen-submitted') {
    showScreen('screen-judge');
  }
}
// Clears every visible scoring input (flags, score steppers, stopwatch) back
// to its resting default. Split out from resetScoringInputsCore (Sept 2,
// 2026) so CONTINUE can reuse it without also touching
// hasSubmittedThisRun/submittedBanner/submitBtn — see that handler's own
// comment for why those three must NOT reset just because the inputs do.
function resetScoringInputsDisplay() {
  swElapsedMs = 0; swRunning = false; stopStopwatchTimer();
  scoreValues = { riderScore: SCORE_START, stockScore: SCORE_START, totalScore: SCORE_START * 2 };
  activeFlags = new Set();
  document.querySelectorAll('.flag-btn').forEach((b) => b.classList.remove('active'));
  document.getElementById('swToggle').disabled = false;
  setStopwatchToggle(false);
  document.getElementById('judgeStopwatchWrap').classList.remove('qualified');
  renderScoreFields();
  renderStopwatch();
  renderOfficialResultBanner();
  renderPenaltyTotal();
  setResetArmed(false);
  if (eventConfig) { penaltyPanelOpen = false; document.getElementById('penaltyPanel').classList.add('hidden'); }
  updatePenaltyToggleButton();
}
// Shared by resetJudgeWorkingState (brand-new run, pushed by Admin) and
// resetCurrentRunEntry (judge-initiated RESET RUN button, same run). Leaves
// peer status and which pane/tab is showing untouched — those are callers'
// decisions, not part of "clear my working entry".
function resetScoringInputsCore() {
  resetScoringInputsDisplay();
  hasSubmittedThisRun = false;
  hasSentEditingThisRun = false;
  document.getElementById('submittedBanner').classList.add('hidden');
  document.getElementById('submitBtn').classList.remove('hidden');
  updateSubmitButtonState();
}

// SUBMIT only means anything once Admin has started a run — disabling it
// replaces the old behavior where a tap with no active run just silently
// did nothing. The RunWidget above (WAITING FOR ADMIN TO START) is what
// explains *why* now, instead of a separate banner duplicating it.
function updateSubmitButtonState() {
  document.getElementById('submitBtn').disabled = !currentRun;
}

function resetJudgeWorkingState() {
  cancelSubmitAnimation();
  resetScoringInputsCore();
  lastSubmission = null;
  isEditingSubmission = false;
  peerSubmitted = {};
  // Score is first and default per the design system — it's the judge's
  // actual task; the timer is a supporting instrument they step over to.
  if (eventConfig && eventConfig.category === 'roughstock') {
    setJudgePane('score');
  }
  renderPeerStatus();
}

// RESET RUN: a judge clearing their own mis-entered score/time/flags on the
// current run, without needing Admin to push a brand-new run. Deliberately
// leaves the active tab/pane alone (unlike a new run, this shouldn't yank the
// judge back to the Timer tab) and doesn't touch peer submission status.
function resetCurrentRunEntry() {
  resetScoringInputsCore();
}

// Two-tap guard (matches the ResetButton component spec): the first touch
// arms it and the label flips to "TAP AGAIN TO RESET" in red; the second
// commits. Arming lapses after 3s. A stray glove touch against a rail must
// never be able to wipe a scored run, but a genuine reset still costs no
// dialog and no waiting.
let resetArmed = false;
let resetArmTimer = null;
const RESET_ARM_MS = 3000;
function setResetArmed(armed) {
  resetArmed = armed;
  const btn = document.getElementById('resetRunBtn');
  btn.classList.toggle('armed', armed);
  btn.textContent = armed ? 'TAP AGAIN TO RESET' : 'RESET RUN';
  if (resetArmTimer) { clearTimeout(resetArmTimer); resetArmTimer = null; }
  if (armed) resetArmTimer = setTimeout(() => setResetArmed(false), RESET_ARM_MS);
}
document.getElementById('resetRunBtn').addEventListener('click', () => {
  if (resetArmed) resetCurrentRunEntry();
  else setResetArmed(true);
});

function renderPeerStatus() {
  // Peer status is intentionally not shown on the judge screen (blind judging
  // means it could only ever be a checkmark; Secretary's JudgeTable already
  // carries that information) — the element no longer exists in this markup.
  const wrap = document.getElementById('peerStatus');
  if (!wrap) return;
  wrap.innerHTML = '';
  if (!myRole || !myRole.startsWith('judge')) return;
  const roles = JUDGE_ROLES_BY_MODE[serverState.mode] || JUDGE_ROLES_BY_MODE['2-judge'];
  roles.forEach((r) => {
    if (r === myRole) return;
    const done = !!peerSubmitted[r];
    const row = document.createElement('div');
    row.className = 'peer-row' + (done ? ' done' : '');
    row.innerHTML = `<span class="peer-name">${r.toUpperCase()}</span><span class="peer-state">${done ? '✔ Submitted' : '…'}</span>`;
    wrap.appendChild(row);
  });
}

// ---------- Submit ----------
document.getElementById('submitBtn').addEventListener('click', () => {
  if (hasSubmittedThisRun || !currentRun) return;
  const submissionId = uid();
  const officialResult = currentOfficialResult();
  let payload;
  if (eventConfig.category === 'roughstock') {
    // Sept 1, 2026: full-score mode sends just the one total (riderScore/
    // stockScore null — there's no split to record); split mode is
    // unchanged. Either way `total` is always populated, since that's the
    // one field every downstream aggregation (renderOfficialTotal, ride
    // history) actually depends on.
    // Oct 4, 2026: NO SCORE sends rider 0 + the stock score in either
    // mode (full-score mode's stock stepper replaces its 0-50 total), so
    // every downstream display can show the stock marks for stock awards.
    const noScore = isNoScoreActive();
    let riderScore, stockScore, total;
    if (noScore) {
      riderScore = 0; stockScore = scoreValues.stockScore; total = stockScore;
    } else if (scoreMode === 'total') {
      riderScore = null; stockScore = null; total = scoreValues.totalScore;
    } else {
      riderScore = scoreValues.riderScore; stockScore = scoreValues.stockScore; total = riderScore + stockScore;
    }
    payload = {
      riderScore,
      stockScore,
      total,
      time: swElapsedMs / 1000,
      flags: Array.from(activeFlags),
      officialResult,
    };
  } else {
    // Timed (Sept 1, 2026): penalties/decisions only, no time value at all —
    // see maybeSendEditingStatus's neighboring comments for why the
    // stopwatch is gone entirely for this family.
    payload = {
      penaltyTotal: computeTotalPenaltySeconds(),
      flags: Array.from(activeFlags),
      officialResult,
    };
  }
  const item = { runId: currentRun.runId, role: myRole, submissionId, payload, timestamp: Date.now() };
  isEditingSubmission = false; // a real resubmit ends the edit
  const sent = send({ type: 'submit', ...item });
  pushToQueue(myRole, item); // kept in local queue until ack arrives, regardless of immediate send result

  hasSubmittedThisRun = true;
  startSubmitAnimation(submissionId, payload, officialResult);
  // Sept 30, 2026: remembered so the waiting card can show what was
  // submitted and EDIT MY SCORE can restore it after CONTINUE cleared the
  // inputs.
  lastSubmission = {
    runId: currentRun.runId,
    runNumber: currentRun.runNumber,
    role: myRole,
    payload,
    officialResult,
    scoreValues: { ...scoreValues },
    flags: Array.from(activeFlags),
  };
});

// ---------- Submitting beat (Sept 30, 2026) ----------
//  the instant jump to "Submitted" felt too fast to trust. The score is
// still SENT immediately (Secretary/Announcers see it at once) — only this
// judge's own confirmation waits, for BOTH a 1s minimum (the deliberate
// "SUBMITTING…" beat) AND the server's ack, so the ✔ really means "it
// landed." If no ack arrives within SUBMIT_ACK_TIMEOUT_MS (device lost
// Wi-Fi), the confirmation says it's saved on this device and will send on
// reconnect instead of showing a green check; a late ack flips it to ✔.
const SUBMIT_MIN_MS = 1000;
const SUBMIT_ACK_TIMEOUT_MS = 3000;
let submitInFlight = null; // { submissionId, payload, officialResult, minDone, acked, timers }
let confirmedSubmissionIds = new Set();
let displayedSubmissionId = null; // what the Submitted screen is currently showing
function startSubmitAnimation(submissionId, payload, officialResult) {
  cancelSubmitAnimation();
  const btn = document.getElementById('submitBtn');
  btn.classList.add('submitting');
  btn.innerHTML = '<span class="submit-btn-label">SUBMITTING…</span>';
  document.getElementById('judgeScoringArea').classList.add('submit-locked');
  const flight = { submissionId, payload, officialResult, minDone: false, acked: confirmedSubmissionIds.has(submissionId), timers: [] };
  submitInFlight = flight;
  flight.timers.push(setTimeout(() => { flight.minDone = true; maybeFinishSubmit(); }, SUBMIT_MIN_MS));
  flight.timers.push(setTimeout(() => { if (submitInFlight === flight) finishSubmit(false); }, SUBMIT_ACK_TIMEOUT_MS));
}
function onSubmissionAck(submissionId) {
  confirmedSubmissionIds.add(submissionId);
  if (submitInFlight && submitInFlight.submissionId === submissionId) {
    submitInFlight.acked = true;
    maybeFinishSubmit();
  } else if (displayedSubmissionId === submissionId) {
    // Late ack (reconnected after showing the "saved on this device" state).
    setSubmittedConfirmation(true);
  }
}
function maybeFinishSubmit() {
  if (submitInFlight && submitInFlight.minDone && submitInFlight.acked) finishSubmit(true);
}
function clearSubmitButtonState() {
  const btn = document.getElementById('submitBtn');
  btn.classList.remove('submitting');
  btn.textContent = 'SUBMIT';
  document.getElementById('judgeScoringArea').classList.remove('submit-locked');
}
function cancelSubmitAnimation() {
  if (submitInFlight) submitInFlight.timers.forEach(clearTimeout);
  submitInFlight = null;
  clearSubmitButtonState();
}
function finishSubmit(confirmed) {
  const flight = submitInFlight;
  if (!flight) return;
  flight.timers.forEach(clearTimeout);
  submitInFlight = null;
  clearSubmitButtonState();
  document.getElementById('submitBtn').classList.add('hidden');
  document.getElementById('submittedBanner').classList.remove('hidden');
  displayedSubmissionId = flight.submissionId;
  renderSubmittedSummary(flight.payload, flight.officialResult);
  setSubmittedConfirmation(confirmed);
  showScreen('screen-submitted');
  renderRunWidgets();
}
function setSubmittedConfirmation(confirmed) {
  const check = document.getElementById('submittedCheck');
  check.classList.toggle('queued', !confirmed);
  check.textContent = confirmed ? '✔' : '⟳';
  document.getElementById('submittedTitle').textContent = confirmed ? 'Submitted' : 'Saved';
  document.getElementById('submittedNote').classList.toggle('hidden', confirmed);
  check.classList.remove('pop');
  void check.offsetWidth; // restart the pop animation
  check.classList.add('pop');
}

// Sept 2, 2026 (re-ride score visibility): when the submitted flags include
// one of eventConfig's scoreVisibleOverrides (currently just RE-RIDE), show
// BOTH the override text and the actual score, instead of the override text
// alone — the whole point of this feature is that the judge (and, via
// Secretary/Announcer, the rider) needs to see that score to decide whether
// to keep it or take the re-ride. Every other override (NO SCORE, NO TIME,
// RERUN...) has no real score behind it and keeps showing text only.
function renderSubmittedSummary(payload, officialResult) {
  const el = document.getElementById('submittedSummary');
  // v10.2 (Oct 9, 2026): rider/stock split in smaller type under the
  // total, so a judge can double-check both marks before tapping CONTINUE.
  // Split mode only, and not on NO SCORE (that line already reads STOCK x).
  const bd = document.getElementById('submittedBreakdown');
  if (bd) {
    const showSplit = eventConfig.category === 'roughstock' && payload.riderScore != null && payload.stockScore != null && !hasStockOnlyFlag(payload.flags);
    bd.innerHTML = showSplit
      ? `<span>Rider <b>${payload.riderScore.toFixed(1)}</b></span><span>Stock <b>${payload.stockScore.toFixed(1)}</b></span>`
      : '';
    bd.classList.toggle('hidden', !showSplit);
  }
  if (officialResult && eventConfig.category === 'roughstock' && hasStockOnlyFlag(payload.flags) && payload.stockScore != null) {
    el.innerHTML = `${officialResult}<span class="submitted-summary-score">STOCK ${payload.stockScore.toFixed(1)}</span>`;
    el.classList.add('flagged');
  } else if (officialResult && eventConfig.category === 'roughstock' && hasScoreVisibleFlag(payload.flags)) {
    el.innerHTML = `${officialResult}<span class="submitted-summary-score">${payload.total.toFixed(1)}</span>`;
    el.classList.add('flagged');
  } else if (officialResult) {
    el.textContent = officialResult;
    el.classList.add('flagged');
  } else if (eventConfig.category === 'roughstock') {
    el.textContent = payload.total.toFixed(1);
    el.classList.remove('flagged');
  } else {
    el.textContent = payload.penaltyTotal > 0 ? `+${payload.penaltyTotal} PENALTY` : 'NO PENALTY';
    el.classList.remove('flagged');
  }
}

// EDIT SCORE: a mis-tap correction path. Nothing about the run resets — the
// judge lands back on the exact score/timer state they submitted, still
// counted as not-yet-submitted, so adjusting and hitting SUBMIT again sends
// a fresh submission that overwrites their previous one for this run.
// Sept 1, 2026: also sends "Entering Score…" again right away (the operator's
// decision — a viewer should see the number might be about to change the
// moment a judge starts revising it, same as a first submission).
// Sept 30, 2026: shared by EDIT SCORE (Submitted screen) and EDIT MY SCORE
// (waiting card). Restores exactly what was submitted — CONTINUE clears the
// inputs, so they can't be assumed to still hold the submitted values.
function restoreLastSubmissionInputs() {
  if (!lastSubmission || !currentRun || lastSubmission.runId !== currentRun.runId) return;
  scoreValues = { ...lastSubmission.scoreValues };
  activeFlags = new Set(lastSubmission.flags);
  document.querySelectorAll('.flag-btn').forEach((b) => b.classList.toggle('active', activeFlags.has(b.dataset.flagId)));
  const primaryIds = (eventConfig && eventConfig.primaryFlags) || [];
  const panelFlagActive = lastSubmission.flags.some((f) => !primaryIds.includes(f));
  if (panelFlagActive) setPenaltyPanelOpen(true);
  renderScoreFields();
  renderPenaltyTotal();
  updatePenaltyToggleButton();
}
document.getElementById('waitingEditBtn').addEventListener('click', () => {
  document.getElementById('editScoreBtn').click();
});
// Sept 30, 2026 (found in testing): a judge who tapped EDIT and then EXIT came
// back to the half-open edit screen instead of their submitted score.
// Leaving mid-edit now cancels it: the device goes back to "submitted,
// waiting for Admin," and the original submission is re-sent so viewers —
// who switched that judge's row to "Entering Score…" when the edit began —
// show the original score again instead of waiting forever.
let isEditingSubmission = false;
function cancelScoreEdit() {
  isEditingSubmission = false;
  if (!lastSubmission || !currentRun || lastSubmission.runId !== currentRun.runId) return;
  hasSubmittedThisRun = true;
  resetScoringInputsDisplay();
  document.getElementById('submitBtn').classList.add('hidden');
  document.getElementById('submittedBanner').classList.remove('hidden');
  const role = lastSubmission.role;
  if (role) {
    const item = { runId: lastSubmission.runId, role, submissionId: uid(), payload: lastSubmission.payload, timestamp: Date.now() };
    send({ type: 'submit', ...item });
    pushToQueue(role, item);
  }
  renderRunWidgets();
  renderOfficialResultBanner();
}
document.getElementById('editScoreBtn').addEventListener('click', () => {
  restoreLastSubmissionInputs();
  isEditingSubmission = !!(lastSubmission && currentRun && lastSubmission.runId === currentRun.runId);
  hasSubmittedThisRun = false;
  hasSentEditingThisRun = true;
  if (currentRun && myRole) send({ type: 'score:editing', runId: currentRun.runId, role: myRole });
  document.getElementById('submittedBanner').classList.add('hidden');
  document.getElementById('submitBtn').classList.remove('hidden');
  updateSubmitButtonState();
  showScreen('screen-judge');
  renderRunWidgets();
  renderOfficialResultBanner();
});
// CONTINUE (was NEXT RIDER): dismisses the confirmation back to the score
// screen, which still shows the small ✔ SUBMITTED indicator in place of the
// submit button. hasSubmittedThisRun is already true from Submit, so the
// widget just needs a fresh render to pick up the orange "queued" state.
// Sept 2, 2026 (a tester, real-event use): this screen used to leave the just-
// submitted flag buttons (RE-RIDE, NO SCORE, penalty flags...) and score
// steppers showing exactly as submitted, on the theory that a judge might
// still want to see them — but there's no way to act on them from here
// (Submit stays hidden behind the ✔ SUBMITTED indicator until either EDIT
// SCORE, which lives back on the confirmation screen just dismissed, or a
// genuinely new run resets things), so a lingering red RE-RIDE highlight
// just read as if it still applied to whatever ride comes next, which is
// exactly backwards. resetScoringInputsDisplay() clears the inputs back to
// resting defaults without touching hasSubmittedThisRun/submittedBanner/
// submitBtn — this judge still owes nothing for this run and still can't
// resubmit from this screen, only the stale visual state goes away.
document.getElementById('nextRiderBtn').addEventListener('click', () => {
  resetScoringInputsDisplay();
  showScreen('screen-judge');
  renderRunWidgets();
});

// ---------- Ride-slot pager (Secretary/Production/Announcer/Timers only, Aug 12) ----------
// Browses any ride 1..riderCount, not just the live current one. Three
// states, same shape as the Judge/Admin RunWidget above: NOT STARTED (grey),
// WAITING FOR SCORES (orange — a future ride, or the live one with judges
// still not all in), and SCORED (green — either a past ride, or the live
// ride once every active judge has actually submitted for it). The label
// deliberately says "waiting for SCORES" rather than "waiting for ADMIN"
// (Aug 20) — from Secretary/Production's seat, the wait really is on judges
// submitting, not on Admin taking an action, which is exactly backwards from
// what the Judge/Admin widget's wait is about. Deliberately no score recall
// for past/future slots — Secretary already transcribes each score into the
// official scoring system live, so "is it done" is the only thing this needs
// to answer here, not "what were the exact numbers again."
//
// The live ride used to be treated as WAITING no matter what, only flipping
// to SCORED once it was no longer current at all — found in testing testing
// with two judges: both had submitted "no score" for the live ride, the
// breakdown below correctly showed both, and the status stripe still said
// "WAITING FOR SCORES" anyway, a visible contradiction on the same screen.
// isRideComplete() below is what the live slot actually needs to check —
// "has everyone submitted for this run," not "is this ride even the current
// one anymore."
let viewedRideNumber = 1;
function totalRideSlots() {
  // riderCount is the declared total once Admin sets it in the wizard. If
  // it's ever missing (shouldn't happen — the wizard always visits Riders
  // before Run), fall back to just the current ride so paging never breaks.
  if (riderCount) return riderCount;
  return currentRun ? currentRun.runNumber : 1;
}
function renderRideSlotPager() {
  const widgetEl = document.getElementById('rideSlotWidget');
  if (!widgetEl) return; // only exists on screen-display
  viewedRideNumber = Math.max(1, Math.min(viewedRideNumber, totalRideSlots()));

  const statusEl = document.getElementById('rideSlotStatus');
  const eventEl = document.getElementById('rideSlotEvent');
  const numberEl = document.getElementById('rideSlotNumber');
  const eventLabel = eventConfig ? eventConfig.label.toUpperCase() : 'EVENT';

  widgetEl.classList.remove('not-started', 'waiting', 'scored');

  if (!eventStarted) {
    widgetEl.classList.add('not-started');
    statusEl.textContent = 'WAITING FOR ADMIN';
    eventEl.textContent = '';
    numberEl.textContent = 'NO EVENT STARTED';
  } else {
    const isPastRide = !!currentRun && viewedRideNumber < currentRun.runNumber;
    const isLiveRideComplete = !!currentRun && viewedRideNumber === currentRun.runNumber && isRideComplete();
    const isScored = isPastRide || isLiveRideComplete;
    widgetEl.classList.add(isScored ? 'scored' : 'waiting');
    statusEl.textContent = isScored ? 'SCORED' : 'WAITING FOR SCORES';
    eventEl.textContent = eventLabel;
    numberEl.textContent = `RIDE ${viewedRideNumber}`;
  }

  document.getElementById('slotPrevBtn').disabled = viewedRideNumber <= 1;
  document.getElementById('slotNextBtn').disabled = viewedRideNumber >= totalRideSlots();

  // The real judge-scores breakdown only ever reflects the live currentRun
  // (displayRows below isn't per-ride history) — so it's only meaningful,
  // and only shown, while viewing that exact slot.
  const showBreakdown = eventStarted && !!currentRun && viewedRideNumber === currentRun.runNumber;
  document.getElementById('dispActiveBreakdown').classList.toggle('hidden', !showBreakdown);
  // Sept 30, 2026: past rides now show their recorded breakdown too
  // (viewer roles only — see renderPastRideBreakdown).
  const showPast = eventStarted && !!currentRun && viewedRideNumber < currentRun.runNumber;
  const pastEl = document.getElementById('dispPastBreakdown');
  if (pastEl) {
    pastEl.classList.toggle('hidden', !showPast);
    if (showPast) renderPastRideBreakdown(viewedRideNumber);
  }

  renderContextualActionButtons();
}
document.getElementById('slotPrevBtn').addEventListener('click', () => {
  viewedRideNumber = Math.max(1, viewedRideNumber - 1);
  renderRideSlotPager();
});
document.getElementById('slotNextBtn').addEventListener('click', () => {
  viewedRideNumber = Math.min(totalRideSlots(), viewedRideNumber + 1);
  renderRideSlotPager();
});

// ---------- Secretary / Production / Announcer / Timers display ----------
let displayRows = {};
// "Entering Score…" (Sept 1, 2026): role -> true while that judge has
// started interacting but hasn't submitted yet for the current run. Reset
// alongside displayRows on every new run; a role's entry is superseded (not
// explicitly deleted) the moment real data arrives for it, since
// renderDisplayTable only ever consults this map when there's no
// displayRows entry yet.
let editingStatus = {};
function resetDisplayTable() {
  displayRows = {};
  editingStatus = {};
  renderDisplayTable();
  renderOfficialTotal();
}
function updateDisplayRow(role, payload) {
  displayRows[role] = payload;
  delete editingStatus[role];
  renderDisplayTable();
  renderOfficialTotal();
  // The live ride's own SCORED-vs-WAITING status (see renderRideSlotPager,
  // isRideComplete) depends on exactly this data — without re-rendering the
  // pager here, a submission arriving while Secretary/Production is already
  // looking at that slot left the status stripe stuck on its prior value
  // until something else happened to trigger a re-render. Found while
  // fixing the underlying "waiting for scores" contradiction below.
  renderRideSlotPager();
}
function activeJudgeRoles() {
  return JUDGE_ROLES_BY_MODE[serverState.mode] || JUDGE_ROLES_BY_MODE['2-judge'];
}
// Whether every active judge has actually submitted for the live run —
// exactly what renderRideSlotPager() needs to decide if the current slot
// should read SCORED instead of WAITING FOR SCORES (see comment there).
// displayRows is only ever populated on a display-role device (the only
// roles that receive real submission:update payloads), which is also the
// only place this pager — and therefore this check — is ever used.
function isRideComplete() {
  if (!currentRun) return false;
  return activeJudgeRoles().every((r) => !!displayRows[r]);
}
function renderDisplayTable() {
  renderJudgeRowsInto(document.getElementById('judgeTable'), displayRows, activeJudgeRoles(), editingStatus, false);
}
// Sept 30, 2026: the per-judge row rendering, shared by the live ride
// (renderDisplayTable above) and past rides pulled from rideHistory
// (renderPastRideBreakdown below). `isPast` only changes the empty-row
// wording — a past ride with no submission from a judge means that judge
// never submitted before Admin advanced, not that one is still coming.
function renderJudgeRowsInto(wrap, rows, roles, editing, isPast) {
  wrap.innerHTML = '';
  roles.forEach((role) => {
    const data = rows[role];
    const row = document.createElement('div');
    if (!data) {
      if (isPast) {
        row.className = 'judge-row pending';
        row.innerHTML = `<div class="jr-name">${role.toUpperCase()}</div><div class="jr-detail">not submitted</div>`;
        wrap.appendChild(row);
        return;
      }
      // "Entering Score…" (Sept 1, 2026 — playtest feedback item 5):
      // a third row state between pending and filled, so viewers can tell
      // "nothing happening yet" apart from "someone's actively working on
      // it right now" instead of a flat "awaiting submission" the whole
      // time either way.
      if (editing[role]) {
        row.className = 'judge-row editing';
        row.innerHTML = `<div class="jr-name">${role.toUpperCase()}</div><div class="jr-detail editing-detail">Entering Score…</div>`;
      } else {
        row.className = 'judge-row pending';
        row.innerHTML = `<div class="jr-name">${role.toUpperCase()}</div><div class="jr-detail">awaiting submission…</div>`;
      }
      wrap.appendChild(row);
      return;
    }
    const disqualifying = !!data.officialResult;
    const isRoughRow = eventConfig && eventConfig.category === 'roughstock';
    const stockOnly = disqualifying && isRoughRow && hasStockOnlyFlag(data.flags) && data.stockScore != null;
    // Re-ride score visibility (Sept 2, 2026): a disqualifying call (NO
    // SCORE, NO TIME...) still hides the number entirely — there's no real
    // score behind it. But RE-RIDE (or any other flag eventConfig marks in
    // scoreVisibleOverrides) DOES have a real score, and whole point
    // was that the rider needs to see it to decide whether to keep it or
    // take the re-ride — so this specific case shows both the override text
    // and the score, and still renders the rider/stock breakdown below it.
    const scoreVisible = disqualifying && isRoughRow && !isBlockingSubmission(data) && hasScoreVisibleFlag(data.flags);
    row.className = 'judge-row filled' + (disqualifying ? ' disqualifying' : '');

    let headRight;
    if (stockOnly) {
      // Oct 4, 2026: NO SCORE still carries the stock marks for stock awards.
      headRight = `<div class="jr-total-group"><div class="jr-total disqualifying">${data.officialResult}</div><div class="jr-total-secondary">STOCK ${data.stockScore.toFixed(1)}</div></div>`;
    } else if (scoreVisible) {
      headRight = `<div class="jr-total-group"><div class="jr-total disqualifying">${data.officialResult}</div><div class="jr-total-secondary">${data.total.toFixed(1)}</div></div>`;
    } else if (disqualifying) {
      headRight = `<div class="jr-total disqualifying">${data.officialResult}</div>`;
    } else if (eventConfig && eventConfig.category === 'roughstock') {
      headRight = `<div class="jr-total">${data.total.toFixed(1)}</div>`;
    } else if (eventConfig && eventConfig.category === 'timed') {
      const pt = data.penaltyTotal || 0;
      headRight = `<div class="jr-total">${pt > 0 ? '+' + pt : '0'}</div>`;
    } else {
      headRight = `<div class="jr-total submitted-only">✔ Submitted</div>`;
    }

    let breakdown = '';
    if ((!disqualifying || scoreVisible || stockOnly) && isRoughRow && data.riderScore != null && data.stockScore != null) {
      // Split mode only — full-score mode (Sept 1, 2026) has nothing to
      // break down, just the one total already shown above.
      breakdown = `<div class="jr-breakdown">
        <div class="jr-breakdown-item"><div class="jr-b-label">${eventConfig.scoring.fields[0].label}</div><div class="jr-b-value">${data.riderScore.toFixed(1)}</div></div>
        <div class="jr-breakdown-item"><div class="jr-b-label">${eventConfig.scoring.fields[1].label}</div><div class="jr-b-value">${data.stockScore.toFixed(1)}</div></div>
      </div>`;
    }

    let flagsHtml = '';
    if (data.flags && data.flags.length) {
      flagsHtml = `<div class="jr-flags">${data.flags.map((f) => `<span class="jr-flag-pill">${flagLabelFor(f)}</span>`).join('')}</div>`;
    }

    row.innerHTML = `<div class="jr-head"><div class="jr-name">${role.toUpperCase()}</div>${headRight}</div>${breakdown}${flagsHtml}`;
    wrap.appendChild(row);
  });
}

// ---------- Past-ride history for viewer roles (Sept 30, 2026) ----------
// Viewer roles (Secretary/Production/Announcer/Timers) can page back to any
// earlier ride and see its full per-judge breakdown and official score,
// pulled from the same server-side rideHistory Admin's Ride History list
// uses. Judges deliberately never get this (blind judging — the operator's call):
// the server only sends ride:history to viewer roles and PIN-authenticated
// admin devices, never to a plain judge device (see server/index.js).
function historyEntryForRide(n) {
  for (let i = rideHistory.length - 1; i >= 0; i--) {
    if (rideHistory[i].runNumber === n) return rideHistory[i];
  }
  return null;
}
function renderPastRideBreakdown(n) {
  const wrap = document.getElementById('dispPastBreakdown');
  if (!wrap) return;
  const entry = historyEntryForRide(n);
  document.getElementById('pastRideLabel').textContent = `PAST RIDE — RIDE ${n}`;
  const box = document.getElementById('pastOfficialTotal');
  const table = document.getElementById('pastJudgeTable');
  box.classList.remove('ready', 'blocked');
  const head = `<div class="ot-label">Official Total</div>`;
  if (!entry) {
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">no scores recorded</div></div>`;
    table.innerHTML = '';
    return;
  }
  if (entry.officialResult) {
    box.classList.add('blocked');
    const stockHtml = entry.stockOfficial != null ? `<div class="ot-stock">Stock total <b>${formatOfficialScore(entry.stockOfficial)}</b></div>` : '';
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-value blocked">${entry.officialResult}</div></div>${stockHtml}`;
  } else if (entry.official != null) {
    box.classList.add('ready');
    const pastRoles = entry.mode === '4-judge' ? ['judge1', 'judge2', 'judge3', 'judge4'] : ['judge1', 'judge2'];
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-value">${formatOfficialScore(entry.official)}</div></div>${splitTotalsHtml(pastRoles, entry.judges || {})}${rerideTagHtml(entry.rerideBy)}`;
  } else if (entry.category === 'timed') {
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">see breakdown</div></div>`;
  } else {
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">incomplete</div></div>`;
  }
  const roles = entry.mode === '4-judge' ? ['judge1', 'judge2', 'judge3', 'judge4'] : ['judge1', 'judge2'];
  renderJudgeRowsInto(table, entry.judges || {}, roles, {}, true);
}

// ---------- Official score formatting (Sept 30, 2026) ----------
// 4-judge mode divides the summed totals by 2, and each judge scores in
// half points, so the official score can land on a quarter point (e.g.
// 40.5+40.5+40.5+40 = 161.5 / 2 = 80.75). toFixed(1) used to round that
// to "80.8" on screen (the underlying math was always right). Show two
// decimals only when the value actually has a quarter-point remainder, so
// 87.0 / 80.5 still read the same as before.
function formatOfficialScore(n) {
  return Number.isInteger(n * 2) ? n.toFixed(1) : n.toFixed(2);
}

// Oct 4, 2026: on a NO SCORE ride, the horse's combined stock marks (same
// formula as the official score: sum for 2 judges, sum ÷ 2 for 4) — only
// once every active judge has a stock score on record (split mode, or a
// NO SCORE call in full-score mode). Otherwise null; the per-judge
// breakdown still shows whatever stock marks exist.
function combinedStockTotal(roles, rows, mode) {
  if (!roles.length || !roles.every((r) => rows[r] && rows[r].stockScore != null)) return null;
  const sum = roles.reduce((acc, r) => acc + rows[r].stockScore, 0);
  return mode === '4-judge' ? sum / 2 : sum;
}
// v10.2 (Oct 9, 2026): under the Official Total, the rider and stock
// marks added up across judges — a plain sum of every judge's marks, no
// ÷ 2 in 4-judge mode (the operator's call), so in 4-judge mode RIDER + STOCK is
// twice the official number. Split mode only: needs every active judge to
// have both marks on record.
function splitTotalsHtml(roles, rows) {
  if (!roles.length || !roles.every((r) => rows[r] && rows[r].riderScore != null && rows[r].stockScore != null)) return '';
  const rider = roles.reduce((acc, r) => acc + rows[r].riderScore, 0);
  const stock = roles.reduce((acc, r) => acc + rows[r].stockScore, 0);
  return `<div class="ot-split"><span>Rider <b>${formatOfficialScore(rider)}</b></span><span>Stock <b>${formatOfficialScore(stock)}</b></span></div>`;
}
function rerideTagHtml(roles) {
  if (!roles || !roles.length) return '';
  return `<div class="ot-reride"><span class="ot-reride-pill">RE-RIDE</span> ${roles.map((r) => 'J' + r.slice(-1)).join(', ')}</div>`;
}

// ---------- Official Total aggregation ----------
function renderOfficialTotal() {
  const box = document.getElementById('officialTotal');
  if (!eventConfig) { box.innerHTML = ''; return; }
  const roles = activeJudgeRoles();
  const submitted = roles.filter((r) => displayRows[r]);
  const pending = roles.length - submitted.length;
  const blockedRow = submitted.map((r) => displayRows[r]).find((d) => isBlockingSubmission(d));

  box.classList.remove('ready', 'blocked');
  let head = `<div class="ot-label">Official Total</div>`;

  if (blockedRow) {
    box.classList.add('blocked');
    const stock = combinedStockTotal(roles, displayRows, serverState.mode);
    const stockHtml = stock != null ? `<div class="ot-stock">Stock total <b>${formatOfficialScore(stock)}</b></div>` : '';
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-value blocked">${blockedRow.officialResult}</div></div>${stockHtml}`;
    return;
  }
  if (pending > 0) {
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">awaiting ${pending} judge${pending === 1 ? '' : 's'}</div></div>`;
    return;
  }
  if (submitted.length === 0) {
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">awaiting ${roles.length} judges</div></div>`;
    return;
  }

  if (eventConfig.category === 'roughstock') {
    // Sept 1, 2026 fix (playtest feedback item 2): 4-judge mode
    // divides the summed totals by 2 — e.g. 44+43+44+43=174÷2=87. This was
    // previously missing entirely; 2-judge mode is unchanged (already just
    // sums, no division — that's correct as-is).
    const sum = submitted.reduce((acc, r) => acc + displayRows[r].total, 0);
    const official = serverState.mode === '4-judge' ? sum / 2 : sum;
    box.classList.add('ready');
    const rerideBy = submitted.filter((r) => isRerideSubmission(displayRows[r]));
    box.innerHTML = `<div class="ot-head">${head}<div class="ot-value">${formatOfficialScore(official)}</div></div>${splitTotalsHtml(roles, displayRows)}${rerideTagHtml(rerideBy)}`;
    return;
  }

  // Timed family (Sept 1, 2026): aggregating multiple judges' penalty/
  // decision calls into one official outcome is intentionally NOT computed
  // here — parked pending a decision on how (or whether) that combination
  // works for a timed run (see claude/chris-feedback-plan.md item 8). Each
  // judge's own call is still fully visible in the breakdown below; this
  // box just points there rather than guessing at a combination rule.
  box.innerHTML = `<div class="ot-head">${head}<div class="ot-muted">see breakdown</div></div>`;
}

// ---------- boot ----------
connectWS();
renderScoreFields();
renderStopwatch();
renderConnBar();
renderContextualActionButtons();
