/* ── Job rendering, creation, cancel, retry, clear ──────────────────────────
 *
 * Depends on globals defined in dashboard.js:
 *   activeJobs, _pendingOutput, _activeConsoleJobId, scanItems, socket
 * Depends on: t(), showToast(), escHtml(), _notify()
 * Depends on console module: showActiveConsoleDock, hideActiveConsoleDock,
 *   _resetTmdbPromptState, writeTerminal, updateTmdbBadge, flushPendingOutput
 * ────────────────────────────────────────────────────────────────────────── */
"use strict";

const _JOB_SORT_ORDER      = { running: 0, pending: 1, done: 2, error: 2, cancelled: 3 };
const _TERMINAL_JOB_STATUSES = new Set(["done", "error", "cancelled"]);

// ── K: ETA estimation ─────────────────────────────────────────────────────
// Rolling window of the last 10 completed job durations (seconds).
const _recentDurations = [];
const _ETA_WINDOW = 10;
const _BULK_CONFIRM_THRESHOLD = 10;   // L: confirm before starting this many jobs

function _recordJobDuration(sec) {
  if (sec <= 0 || sec > 3600) return;  // ignore unrealistic values
  _recentDurations.push(sec);
  if (_recentDurations.length > _ETA_WINDOW) _recentDurations.shift();
  _updateAllEtaBadges();
  updateQueueEta();
}

function _avgDurationSec() {
  if (!_recentDurations.length) return null;
  return _recentDurations.reduce((s, x) => s + x, 0) / _recentDurations.length;
}

function _fmtEta(sec) {
  if (sec < 60) return `~${Math.round(sec)}s`;
  return `~${Math.round(sec / 60)}min`;
}

function _updateAllEtaBadges() {
  const avg = _avgDurationSec();
  document.querySelectorAll(".job-card[data-job-status='pending']").forEach(card => {
    let badge = card.querySelector(".job-eta-badge");
    if (!avg) {
      if (badge) badge.remove();
      return;
    }
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "job-eta-badge badge bg-info text-dark font-mono ms-1";
      badge.title = t("jobs.eta.badge_title") || "Durée estimée";
      const header = card.querySelector(".card-header");
      if (header) header.insertBefore(badge, card.querySelector(".job-cancel-btn"));
    }
    badge.textContent = _fmtEta(avg);
  });
  updateQueueEta();
}

function updateQueueEta() {
  const el = document.getElementById("queue-eta-label");
  if (!el) return;
  const avg     = _avgDurationSec();
  const pending = Object.values(activeJobs).filter(j => j.status === "pending").length;
  const running = Object.values(activeJobs).filter(j => j.status === "running").length;
  const total   = pending + (running > 0 ? 1 : 0);
  if (!avg || total === 0) { el.textContent = ""; return; }
  const etaSec = avg * (pending + (running > 0 ? 0.5 : 0));
  const mins   = Math.round(etaSec / 60);
  el.textContent = mins < 1 ? t("jobs.eta.queue_less1min") : t("jobs.eta.queue_minutes", mins);
}

function _jobSortKey(status) {
  return _JOB_SORT_ORDER[status] ?? 9;
}

// ── Sort / reorder ────────────────────────────────────────────────────────
function reorderJobCards() {
  const list = document.getElementById("jobs-list");
  if (!list) return;
  [...list.querySelectorAll(".job-card")]
    .sort((a, b) => {
      const sa = activeJobs[a.dataset.jobId]?.status || "";
      const sb = activeJobs[b.dataset.jobId]?.status || "";
      const d  = _jobSortKey(sa) - _jobSortKey(sb);
      return d !== 0 ? d : a.dataset.jobId.localeCompare(b.dataset.jobId);
    })
    .forEach(el => list.appendChild(el));
}

// ── Drag-and-drop (SortableJS) ────────────────────────────────────────────
let _sortable = null;

function initSortable() {
  const list = document.getElementById("jobs-list");
  if (!list || _sortable || typeof Sortable === "undefined") return;
  _sortable = Sortable.create(list, {
    animation: 150,
    handle: ".job-drag-handle",
    filter: ".job-card:not([data-job-status='pending'])",
    preventOnFilter: false,
    onEnd: () => {
      const ids = [...document.querySelectorAll(".job-card[data-job-status='pending']")]
        .map(c => c.dataset.jobId)
        .filter(Boolean);
      if (!ids.length) return;
      fetch("/api/jobs/reorder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      }).catch(() => {});
    },
  });
}

// ── Socket.IO live sync polling fallback ──────────────────────────────────
let _jobsLiveTimer = null;

function _hasActiveJobs() {
  return Object.values(activeJobs).some(j => j.status === "pending" || j.status === "running");
}

function stopJobsLiveSync() {
  if (_jobsLiveTimer) clearInterval(_jobsLiveTimer);
  _jobsLiveTimer = null;
}

function startJobsLiveSync() {
  stopJobsLiveSync();
  if (!_hasActiveJobs()) return;
  // Poll even when socket is connected: events from background threads can be
  // dropped (eventlet / threading mismatch). Socket events still provide
  // real-time updates when they arrive; this is a safety-net fallback.
  const interval = socket.connected ? 5000 : 3000;
  _jobsLiveTimer = setInterval(() => {
    if (!_hasActiveJobs()) { stopJobsLiveSync(); return; }
    syncJobsFromApi();
  }, interval);
}

// ── DOM helpers ───────────────────────────────────────────────────────────
function _runningJobId() {
  return Object.keys(activeJobs).find(id => activeJobs[id]?.status === "running") || null;
}

function _syncJobLinesToDom(job) {
  if (!job?.lines?.length) return;
  const liveViaSocket = socket.connected && job.status === "running";
  const text = job.lines.join("");
  const card = document.querySelector(`.job-card[data-job-id="${job.id}"]`);
  const cardTerm = card?.querySelector(".terminal");
  if (cardTerm && !(liveViaSocket && cardTerm.textContent !== "")) {
    cardTerm.textContent = text;
    cardTerm.scrollTop = cardTerm.scrollHeight;
  }
}

function _attachConsoleBody(card, jobId) {
  if (card.querySelector(".job-console-body")) return;
  const body = document.createElement("div");
  body.className = "job-console-body d-none";
  body.innerHTML = `
    <div class="terminal"></div>
    <div class="input-row d-flex gap-2 p-2 border-top bg-body-secondary align-items-center">
      <span class="input-group-text font-mono small px-2">›</span>
      <span class="badge bg-info text-dark font-mono job-tmdb-badge d-none flex-shrink-0"
            data-i18n-title="jobs.tmdb.badge_title" title="${t("jobs.tmdb.badge_title")}"></span>
      <input type="text" class="form-control form-control-sm font-mono job-stdin"
             data-i18n-placeholder="jobs.stdin_placeholder"
             placeholder="${t("jobs.stdin_placeholder")}" autocomplete="off">
      <button class="btn btn-sm btn-primary job-send-btn" onclick="sendStdin(this)">
        <i class="bi bi-send-fill"></i>
      </button>
    </div>`;
  body.querySelector(".job-stdin").addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); sendStdinEl(jobId, e.target); }
  });
  card.appendChild(body);
}

function expandJobConsole(card) {
  const body = card?.querySelector(".job-console-body");
  if (body) body.classList.remove("d-none");
}

function collapseJobConsole(card) {
  const body = card?.querySelector(".job-console-body");
  if (body) body.classList.add("d-none");
}

function setJobStdinEnabled(card, on) {
  const row = card?.querySelector(".input-row");
  const inp = card?.querySelector(".job-stdin");
  const btn = card?.querySelector(".job-send-btn");
  if (inp) { inp.disabled = !on; if (!on) inp.value = ""; }
  if (btn) btn.disabled = !on;
  if (row) row.classList.toggle("opacity-50", !on);
}

// ── Job card render ───────────────────────────────────────────────────────
function applyStatus(card, status) {
  const badge   = card.querySelector(".job-badge");
  const spin    = card.querySelector(".job-spinner");
  const cancel  = card.querySelector(".job-cancel-btn");

  card.dataset.jobStatus = status;
  spin.classList.toggle("d-none", status !== "running");
  if (status !== "pending") card.querySelector(".job-eta-badge")?.remove();

  const map = {
    pending:   ["bg-secondary",         "jobs.status.pending"],
    running:   ["bg-primary",           "jobs.status.running"],
    done:      ["bg-success",           "jobs.status.done"],
    error:     ["bg-danger",            "jobs.status.error"],
    cancelled: ["bg-warning text-dark", "jobs.status.cancelled"],
  };
  const [cls, key] = map[status] || ["bg-secondary", status];
  badge.className   = `job-badge badge ${cls}`;
  badge.textContent = t(key) || status;
  _applyOutcome(card, status);
  cancel.classList.toggle("d-none", ["done", "error", "cancelled"].includes(status));

  const retryBtn   = card.querySelector(".job-retry-btn");
  const dragHandle = card.querySelector(".job-drag-handle");
  // « À confirmer » : relancer tel quel donnerait le même refus
  if (retryBtn)   retryBtn.classList.toggle("d-none",  !["error", "cancelled"].includes(status)
    || activeJobs[card.dataset.jobId]?.outcome === "a_confirmer");
  if (dragHandle) dragHandle.classList.toggle("d-none", status !== "pending");

  if (["done", "error", "cancelled"].includes(status)) {
    collapseJobConsole(card);
    setJobStdinEnabled(card, false);
    // Close the floating dock panel if it's open for this job
    hideActiveConsoleDock(card.dataset.jobId);
  }
}

/** Résultat réel de l'envoi : il remplace « Terminé / Erreur » et dit pourquoi. */
function _applyOutcome(card, status) {
  const zone = card.querySelector(".job-result");
  if (!zone) return;
  const job     = activeJobs[card.dataset.jobId] || {};
  const outcome = job.outcome;
  const fini    = ["done", "error", "cancelled"].includes(status);
  if (!fini || !outcome || (status === "cancelled" && outcome === "inconnu")) {
    zone.classList.add("d-none");
    zone.innerHTML = "";
    return;
  }
  let html = outcomeDetailHtml(outcome, job.detail, job.releases)
    + verificationsHtml(job.verifications)
    + (job.champ ? `<div>${t("outcome.reglage_refuse", escHtml(job.champ))}${lienChamp(job.champ)}</div>` : "");
  // « Annulé », ou « Erreur » alors que la release est en seed : les deux se lisent
  if (status === "cancelled" || (status === "error" && outcome === "en_seed")) {
    html = `<div>${outcomeBadgeHtml(outcome)}</div>${html}`;
  } else if (OUTCOMES[outcome]) {
    const badge = card.querySelector(".job-badge");
    badge.className   = `job-badge badge ${OUTCOMES[outcome].cls}`;
    badge.textContent = OUTCOMES[outcome].label();
  }
  zone.innerHTML = html;
  zone.classList.toggle("d-none", !html);
}

function flushPendingOutput(jobId) {
  const pending = _pendingOutput[jobId];
  if (!pending?.length) return;
  delete _pendingOutput[jobId];
  pending.forEach(({ text }) => writeTerminal(jobId, text));
}

function renderJob(job, { skipReorder = false } = {}) {
  let card = document.querySelector(`.job-card[data-job-id="${job.id}"]`);
  if (card) {
    applyStatus(card, job.status);
    if (job.status === "running") _attachConsoleBody(card, job.id);
    _syncJobLinesToDom(job);
    setJobStdinEnabled(card, job.status === "pending");
    updateTmdbBadge(card);
    if (job.status === "running") showActiveConsoleDock(job.id);
    flushPendingOutput(job.id);
    if (!skipReorder) reorderJobCards();
    return;
  }

  const tpl   = document.getElementById("tpl-job");
  const clone = tpl.content.cloneNode(true);
  card = clone.querySelector(".job-card");
  card.dataset.jobId = job.id;

  card.querySelector(".job-type").textContent = _typeLabel(job.type);
  card.querySelector(".job-name").textContent = job.name;
  if (job.tag) card.querySelector(".job-tag").textContent = job.tag;
  else         card.querySelector(".job-tag").remove();

  if (job.seasons > 0) {
    const badge = document.createElement("span");
    badge.className   = "badge bg-secondary font-mono";
    badge.textContent = t("jobs.seasons_count", job.seasons);
    card.querySelector(".card-header").insertBefore(badge, card.querySelector(".job-cancel-btn"));
  }

  // Auto-retry badge (#8) — shown when job was retried at least once
  if ((job.retry_count ?? 0) > 0) {
    const retryBadge = document.createElement("span");
    retryBadge.className   = "badge bg-warning text-dark font-mono";
    retryBadge.title       = `Auto-retry ${job.retry_count}`;
    retryBadge.textContent = `↺ ${job.retry_count}`;
    card.querySelector(".card-header").insertBefore(retryBadge, card.querySelector(".job-cancel-btn"));
  }

  // K: ETA badge for pending jobs when duration history is available
  if (job.status === "pending") {
    const avg = _avgDurationSec();
    if (avg) {
      const etaBadge = document.createElement("span");
      etaBadge.className   = "job-eta-badge badge bg-info text-dark font-mono ms-1";
      etaBadge.title       = t("jobs.eta.badge_title") || "Durée estimée";
      etaBadge.textContent = _fmtEta(avg);
      card.querySelector(".card-header").insertBefore(etaBadge, card.querySelector(".job-cancel-btn"));
    }
  }

  card.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
  card.querySelectorAll("[data-i18n-placeholder]").forEach(el => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  card.querySelectorAll("[data-i18n-title]").forEach(el => { el.title = t(el.dataset.i18nTitle); });

  const consoleBody = card.querySelector(".job-console-body");
  if (job.status === "pending" && consoleBody) {
    consoleBody.remove();
  } else if (consoleBody) {
    card.querySelector(".job-stdin")?.addEventListener("keydown", e => {
      if (e.key === "Enter") { e.preventDefault(); sendStdinEl(job.id, e.target); }
    });
  }

  applyStatus(card, job.status);
  updateTmdbBadge(card);
  document.getElementById("jobs-list").appendChild(clone);
  _syncJobLinesToDom(job);
  if (job.status === "running") showActiveConsoleDock(job.id);
  flushPendingOutput(job.id);
  if (!skipReorder) reorderJobCards();
}

// F: guard against concurrent calls (polling + socket reconnect can overlap)
let _syncInFlight = false;

async function syncJobsFromApi() {
  if (_syncInFlight) return;
  _syncInFlight = true;
  try {
    // Use ?fields=no_lines for polling: lines arrive via socket job_output events.
    // The initial load on connect uses full lines via the same call — the backend
    // only omits the `lines` key; _syncJobLinesToDom handles a missing key gracefully.
    const resp  = await fetch("/api/jobs?fields=no_lines");
    const jobs  = await resp.json();
    const apiIds = new Set(jobs.map(j => j.id));
    document.querySelectorAll(".job-card").forEach(card => {
      const id = card.dataset.jobId;
      if (id && !apiIds.has(id)) _removeJobCards([id]);
    });
    jobs.forEach(j => {
      const prev = activeJobs[j.id] || {};
      activeJobs[j.id] = { ...prev, ...j, tmdbId: j.tmdb_id || prev.tmdbId || 0 };
      const existingCard = document.querySelector(`.job-card[data-job-id="${j.id}"]`);
      if (socket.connected && j.status === "running" && existingCard) {
        applyStatus(existingCard, j.status);
      } else {
        renderJob(j, { skipReorder: true });
      }
    });
    const rid = _runningJobId();
    if (rid) showActiveConsoleDock(rid);

    // Close dock panels for jobs that finished while the page was closed or
    // the socket was disconnected (syncJobsFromApi is the fallback path).
    [..._dockXterms.keys()].forEach(jid => {
      const st = activeJobs[jid]?.status;
      if (st && st !== "running") hideActiveConsoleDock(jid);
    });

    reorderJobCards();
    refreshEmptyState();
    updateBadge();
    _majEnvois();
    if (_hasActiveJobs()) startJobsLiveSync();
    else stopJobsLiveSync();
  } catch { /* ignore */ } finally {
    _syncInFlight = false;
  }
}

// ── Job actions ───────────────────────────────────────────────────────────
// Range dans l'historique les doublons certains laissés de côté. À appeler une fois
// les jobs créés, jamais avant. Un « Doublon ? » reste proposé aux analyses suivantes.
async function _rangerDoublonsCertains(items) {
  if (!items.length) return;
  try {
    const r = await fetch("/api/jobs/skip-duplicates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    if (r.ok) showToast(t("jobs.toast.dup_ask_ignored", items.length), "secondary");
  } catch {}
}

// ── Verification modal (pre-start name check) ─────────────────────────────

/** Items selected for the current verification session. */
let _verifyItems = [];
/** Doublons certains laissés de côté, relevés en même temps que la sélection. */
let _verifyEcartes = [];
let _verifyPendantAnalyse = false;  // lancement demandé pendant une vérification
/** Relance d'un job refusé ({jid, nom, btn}) ; null : lancement normal. */
let _verifyRelance = null;
/** Map of item id → original normalized name (to detect user edits). */
let _verifyOriginals = {};

// ── Verify modal helpers ───────────────────────────────────────────────────

function _verifyTokens(name) {
  const dashIdx = name.lastIndexOf("-");
  const body    = dashIdx > 0 ? name.slice(0, dashIdx) : name;
  const team    = dashIdx > 0 ? name.slice(dashIdx + 1) : "";
  return { tokens: body.toUpperCase().split(".").filter(Boolean), team };
}

function _verifyDiff(orig, norm) {
  const o = _verifyTokens(orig);
  const n = _verifyTokens(norm);
  const oSet = new Set(o.tokens);
  const nSet = new Set(n.tokens);
  return {
    removed: o.tokens.filter(t => !nSet.has(t)),
    added:   n.tokens.filter(t => !oSet.has(t)),
  };
}

function _verifySourceHtml(orig, norm) {
  if (orig === norm) return escHtml(orig);
  const { removed } = _verifyDiff(orig, norm);
  const removedUp = new Set(removed.map(t => t.toUpperCase()));
  const dashIdx   = orig.lastIndexOf("-");
  const body      = dashIdx > 0 ? orig.slice(0, dashIdx) : orig;
  const team      = dashIdx > 0 ? orig.slice(dashIdx) : "";
  const parts     = body.split(".");
  const rendered  = parts.map(tok => {
    if (removedUp.has(tok.toUpperCase())) {
      return `<del class="text-danger" style="opacity:.8">${escHtml(tok)}</del>`;
    }
    return escHtml(tok);
  }).join(`<span class="text-muted">.</span>`);
  return rendered + escHtml(team);
}

function _verifyDiffBadgesHtml(orig, norm) {
  if (orig === norm) return `<span class="badge bg-secondary text-white" style="font-size:.6rem">identique</span>`;
  const { removed, added } = _verifyDiff(orig, norm);
  const parts = [];
  removed.forEach(t => parts.push(`<span class="badge font-mono me-1" style="font-size:.6rem;background:#dc354580">-${escHtml(t)}</span>`));
  added.forEach(t   => parts.push(`<span class="badge font-mono me-1" style="font-size:.6rem;background:#19875480">+${escHtml(t)}</span>`));
  return parts.join("") || `<span class="badge bg-secondary" style="font-size:.6rem">modifié</span>`;
}

/** Refusés par la CLI même confirmés : seule une correction les lève. */
function _toFix(doutes) {
  return doutes.includes("supports") || doutes.includes("source");
}

// Mêmes expressions que release_normalizer.py
const _SEVERAL_RE = /(?<![A-Za-z0-9])(?:S\d{1,2}[ ._]?E\d{1,4}(?:(?:[ ._]?(?:(?:[-&+~,]|a|à|et|to)[ ._]?)?(?:S\d{1,2}[ ._]?)?E|[-&+~,])\d{1,4})+|S\d{1,2}(?:(?:[ ._]?(?:[-&+~,]|a|à|et|to)[ ._]?|[ ._])S\d{1,2}|-\d{1,2})+|\d{1,2}x\d{2,3}(?:-(?:\d{1,2}x)?\d{2,3})+|E\d{1,4}(?:[-&+~]E?\d{1,4}|[ ._]E\d{1,4})+)(?![A-Za-z0-9])/i;
const _A_YEAR_RE = /(?<!\d)(?:19|20)\d\d(?!\d)/;

/** Un seul SxxEyy (ou Sxx) écrit dans le nom : il donne la saison et l'épisode. */
function _writtenNumbering(name) {
  const marks = name.match(/(?<![A-Za-z0-9])S\d{1,2}(?:E\d{1,4})?(?![A-Za-z0-9])/gi);
  return !_SEVERAL_RE.test(name) && !!marks && marks.length === 1;
}

/** Nom saisi qui tranche la numérotation : « serie » (SxxEyy) ou « film » (année). */
function _numberingFix(input) {
  const doutes = input.dataset.doutes.split(",");
  const value  = input.value.trim();
  if (value === (input.dataset.original || "").trim()) return "";
  if (_writtenNumbering(value)) return "serie";
  return !doutes.includes("plusieurs") && _A_YEAR_RE.test(value) ? "film" : "";
}

/** Ligne qui ne sera pas envoyée (à faire à la main sur le site) : elle ne bloque pas les autres. */
function _byHand(input) {
  const doutes = input.dataset.doutes.split(",");
  return (doutes.includes("plusieurs") || doutes.includes("numero")) && !_numberingFix(input);
}

/** Encadré d'une ligne douteuse : icône, raisons en clair et bouton « Confirmer ». */
function _doubtHtml(doutes) {
  if (!doutes.length) return "";
  const raisons = doutes.map(d => escHtml(t(`verify.doubt.${d}`))).join(" · ");
  const aLaMain = doutes.includes("plusieurs") || doutes.includes("numero");
  const bouton = _toFix(doutes) || aLaMain ? "" :
    `<button type="button" class="btn btn-sm btn-warning py-0 verify-doubt-btn" onclick="_confirmDoubt(this)"></button>`;
  return `<div class="verify-doubt d-flex gap-2 align-items-center mt-1 small">
    <span class="badge text-wrap text-start"><i class="bi me-1"></i>${raisons}</span>${bouton}</div>` +
    (aLaMain ? `<div class="verify-hand small text-danger">${escHtml(t("verify.doubt.manuel"))}</div>` : "");
}

/** Saisies dont le doute n'est ni confirmé ni levé par une modification. */
function _doubtInputs() {
  return [...document.querySelectorAll("#verify-tbody input[data-doutes]")].filter(input => {
    const value = input.value.trim();
    const modified = value && value !== (input.dataset.original || "").trim();
    return !_byHand(input) && !modified && !input.dataset.confirme;
  });
}

/** Met à jour les encadrés ; « Lancer les jobs » reste bloqué tant qu'un doute demeure. */
function _updateDoubts() {
  const pending = _doubtInputs();
  document.querySelectorAll("#verify-tbody input[data-doutes]").forEach(input => {
    const box = input.closest("td").querySelector(".verify-doubt");
    const open = pending.includes(input) || _byHand(input);
    const hand = input.closest("td").querySelector(".verify-hand");
    if (hand) hand.classList.toggle("d-none", !_byHand(input));
    box.querySelector(".badge").classList.toggle("bg-warning", open);
    box.querySelector(".badge").classList.toggle("text-dark", open);
    box.querySelector(".badge").classList.toggle("bg-success", !open);
    box.querySelector(".bi").className = `bi me-1 ${open ? "bi-exclamation-triangle-fill" : "bi-check-lg"}`;
    const btn = box.querySelector(".verify-doubt-btn");
    if (btn) {
      btn.textContent = t(open ? "verify.doubt.confirm" : "verify.doubt.confirmed");
      btn.disabled = !open;
    }
  });
  const confirmables = pending.filter(i => i.closest("td").querySelector(".verify-doubt-btn")).length;
  const all = document.getElementById("btn-verify-confirm-all");
  all.textContent = t("verify.doubt.confirm_all", confirmables);
  all.classList.toggle("d-none", !confirmables);
  _updateFilms();
  document.getElementById("btn-verify-confirm").disabled = pending.length > 0 || _filmsEnRelecture();
}

function _confirmDoubt(btn) {
  btn.closest("td").querySelector("input[data-doutes]").dataset.confirme = "1";
  _updateDoubts();
}

function _confirmAllDoubts() {
  _doubtInputs().filter(i => i.closest("td").querySelector(".verify-doubt-btn"))
    .forEach(input => { input.dataset.confirme = "1"; });
  _updateDoubts();
}

// ── Numéro TMDB des films d'une collection ─────────────────────────────────
// Un état à part des doutes du nom : « Tout confirmer » et le nom n'y touchent pas.

/** chemin → { item, film, confirme, cle (titre et année du nom), seq, saisie, relecture } */
const _films = new Map();

// Même lecture que _EPISODE_RE (routes/jobs.py)
const _EPISODE_NAME_RE = /(?<![A-Za-z0-9])(?:S\d{1,3}(?:[ ._]?E\d{1,4})?|(?<!^)\d{1,2}x\d{2,3}(?![ ._(-]*(?:19|20)\d\d))(?![A-Za-z0-9])/i;

function _genreNom(name) {
  return _EPISODE_NAME_RE.test(name) ? "tv" : "movie";
}

/** Le titre et l'année écrits dans un nom : les changer remet le numéro à confirmer. */
function _titreAnnee(name) {
  const annee = name.match(/^.*(?<!\d)(?:19|20)\d\d(?![\dp])/);
  return (annee ? annee[0] : name.split(/\.(?:\d{3,4}[pi]|4K)/i)[0]).toLowerCase();
}

function _filmInput(path) {
  return document.querySelector(`#verify-tbody .verify-sub-input[data-path="${CSS.escape(path)}"]`);
}

function _filmNom(path) {
  return _filmInput(path)?.value.trim() || path.split("/").pop();
}

/** Deux films sur le même numéro (et le même épisode) : aucun n'est sûr. */
function _numeroPartage(path) {
  const cle = p => {
    const e = _films.get(p);
    return `${e.item.id} ${e.film.genre} ${e.film.id} ${_filmNom(p).match(_EPISODE_NAME_RE)?.[0] || ""}`;
  };
  return !!_films.get(path).film.id && [..._films.keys()].some(p => p !== path && cle(p) === cle(path));
}

/** « sur », « confirme », « a_confirmer » ou ce qui empêche le numéro. */
function _etatFilm(path) {
  const e = _films.get(path);
  if (e.relecture) return "relecture";
  const etat = e.film.etat;
  if (e.saisie) return "a_confirmer";
  if (etat !== "sur" && etat !== "a_confirmer") return etat;
  if (e.film.genre !== _genreNom(_filmNom(path))) return "a_confirmer";
  if (e.confirme) return "confirme";
  const intact = e.cle === _titreAnnee(_filmInput(path)?.dataset.original || "");
  return etat === "sur" && intact && !_numeroPartage(path) ? "sur" : "a_confirmer";
}

function _filmsEnRelecture() {
  return [..._films.values()].some(e => e.relecture);
}

function _filmHtml(path) {
  return `<div class="verify-film d-flex flex-wrap align-items-center gap-2 mt-1 small" data-film="${escHtml(path)}">
    <span class="text-muted">TMDB</span>
    <input type="number" min="1" step="1" class="form-control form-control-sm font-mono verify-tmdb" style="width:7rem">
    <span class="verify-film-fiche"></span>
    <a class="verify-film-lien" target="_blank" rel="noopener" title="${escHtml(t("verify.tmdb.voir"))}"><i class="bi bi-box-arrow-up-right"></i></a>
    <span class="badge text-wrap verify-film-etat"></span>
    <button type="button" class="btn btn-sm btn-warning py-0 verify-film-btn">${escHtml(t("verify.doubt.confirm"))}</button>
  </div>`;
}

function _updateFilms() {
  let attente = 0, panne = false;
  document.querySelectorAll("#verify-tbody .verify-film").forEach(box => {
    const path = box.dataset.film;
    const e = _films.get(path);
    const etat = _etatFilm(path);
    const film = e.film;
    const champ = box.querySelector(".verify-tmdb");
    if (!e.saisie && !e.relecture) champ.value = film.id || "";
    const fiche = !e.saisie && !e.relecture && film.titre;
    box.querySelector(".verify-film-fiche").textContent =
      fiche ? `${film.titre}${film.annee ? ` (${film.annee})` : ""}` : "";
    const lien = box.querySelector(".verify-film-lien");
    lien.classList.toggle("d-none", !fiche);
    if (fiche) lien.href = `https://www.themoviedb.org/${film.genre}/${film.id}`;
    const badge = box.querySelector(".verify-film-etat");
    badge.textContent = t(`verify.tmdb.${etat}`);
    const couleur = etat === "sur" || etat === "confirme" ? "bg-success"
      : etat === "a_confirmer" ? "bg-warning text-dark"
      : etat === "relecture" ? "bg-secondary" : "bg-danger";
    badge.className = `badge text-wrap verify-film-etat ${couleur}`;
    // Rien à confirmer sans fiche lue pour le numéro affiché
    box.querySelector(".verify-film-btn").classList.toggle("d-none",
      !(etat === "a_confirmer" && fiche && film.genre === _genreNom(_filmNom(path))));
    if (etat !== "sur" && etat !== "confirme") attente++;
    if (etat === "panne" || etat === "limite") panne = true;
  });
  document.getElementById("btn-verify-search").classList.toggle("d-none", !panne);
  const count = document.getElementById("verify-count");
  count.textContent = t("verify.count", _verifyItems.length)
    + (attente ? ` · ${t("verify.tmdb.attente", attente)}` : "");
}

/** Relit la fiche d'un film ; la réponse à une demande dépassée est ignorée. */
async function _relireFilm(path, numero) {
  const e = _films.get(path);
  const seq = ++e.seq;
  Object.assign(e, { relecture: true, saisie: false, confirme: false });
  _updateDoubts();
  const envoye = _filmNom(path);
  const item = { id: e.item.id, name: e.item.name, path: e.item.path, type: "collection", files: [path],
                 films_partis: e.item.films_partis, noms: { [path]: envoye } };
  if (numero !== undefined) item.numeros = { [path]: numero };
  let sub = null;
  try {
    const resp = await fetch("/api/normalize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: [item] }),
    });
    if (resp.ok) sub = (await resp.json()).items?.[0]?.sub_items?.[0];
  } catch {}
  if (_films.get(path) !== e || e.seq !== seq) return;
  e.relecture = false;
  e.film = sub?.film?.etat ? sub.film
    : { etat: "panne", genre: _genreNom(_filmNom(path)), id: numero || 0 };
  const input = _filmInput(path);
  const renomme = _filmNom(path) !== envoye;
  // Nom pas retouché : recalculé avec la nouvelle fiche, ses doutes aussi
  if (sub?.name && input && input.value === input.dataset.original) {
    input.value = input.dataset.original = sub.name;
    delete input.dataset.confirme;
    delete input.dataset.doutes;
    if (sub.doutes.length) input.dataset.doutes = sub.doutes.join(",");
    const cellule = input.closest("td");
    cellule.querySelectorAll(".verify-doubt, .verify-hand").forEach(el => el.remove());
    cellule.querySelector(".verify-film").insertAdjacentHTML("beforebegin", _doubtHtml(sub.doutes));
  }
  if (input) e.cle = _titreAnnee(input.value.trim());
  _updateDoubts();
  if (renomme) _checkFilmGenre(input);   // renommé en épisode pendant la lecture
}

/** Un film après l'autre ; une nouvelle limite arrête là. */
async function _searchFilmsAgain() {
  for (const p of [..._films.keys()]) {
    if (!_films.has(p) || !["panne", "limite"].includes(_etatFilm(p))) continue;
    await _relireFilm(p, _films.get(p).film.id || undefined);
    if (_films.get(p)?.film.etat === "limite") return;
  }
}

/** Nom d'un film retouché : titre ou année changés, le numéro est à confirmer. */
function _onFilmName(input) {
  const e = _films.get(input.dataset.path);
  if (!e) return;
  const cle = _titreAnnee(input.value.trim());
  if (cle !== e.cle) Object.assign(e, { cle, confirme: false });
  _updateDoubts();
}

/** Nom devenu un épisode (ou un film) : la fiche cherchée n'est plus la bonne. */
function _checkFilmGenre(input) {
  const e = _films.get(input.dataset.path);
  if (e && !e.relecture && e.film.genre !== _genreNom(_filmNom(input.dataset.path))) {
    _relireFilm(input.dataset.path);
  }
}

function _bindFilms() {
  document.querySelectorAll("#verify-tbody .verify-film").forEach(box => {
    const path = box.dataset.film;
    const champ = box.querySelector(".verify-tmdb");
    champ.addEventListener("input", () => {
      // La réponse attendue pour l'ancien numéro ne vaut plus
      const e = _films.get(path);
      e.seq++;
      Object.assign(e, { saisie: true, relecture: false, confirme: false });
      _updateDoubts();
    });
    const relire = () => {
      const n = parseInt(champ.value, 10);
      _relireFilm(path, Number.isFinite(n) && n > 0 ? n : 0);
    };
    champ.addEventListener("change", relire);
    // Saisie revenue à l'ancienne valeur : « change » ne vient pas
    champ.addEventListener("blur", () => { if (_films.get(path).saisie) relire(); });
    box.querySelector(".verify-film-btn").addEventListener("click", () => {
      _films.get(path).confirme = true;
      _updateDoubts();
    });
    const input = _filmInput(path);
    input.addEventListener("change", () => _checkFilmGenre(input));
  });
}

/**
 * Open the verification modal for the given items.
 * Fetches normalized names from /api/normalize and populates the table.
 */
async function _openVerifyModal(items, relance = null) {
  _verifyRelance = relance;
  _verifyItems   = items;
  _verifyOriginals = {};
  _films.clear();

  const modal     = bootstrap.Modal.getOrCreateInstance(document.getElementById("modal-verify"));
  const tbody     = document.getElementById("verify-tbody");
  const loading   = document.getElementById("verify-loading");
  const tableWrap = document.getElementById("verify-table-wrap");
  const confirmBtn = document.getElementById("btn-verify-confirm");
  const countEl   = document.getElementById("verify-count");

  // Show loading state
  tbody.innerHTML = "";
  loading.classList.remove("d-none");
  tableWrap.classList.add("d-none");
  confirmBtn.disabled = true;
  countEl.textContent = "";
  const failedEl = document.getElementById("verify-failed");
  failedEl.classList.add("d-none");
  document.getElementById("btn-verify-confirm-all").classList.add("d-none");
  document.getElementById("btn-verify-search").classList.add("d-none");
  modal.show();

  // Sync any TMDB ID edits that may not have fired onchange yet (e.g. user typed
  // a new ID then immediately clicked "Lancer les jobs" without blurring first).
  // Also clear stale tmdb_origin when the ID was manually changed, so the server
  // fetches the correct English title for the new ID.
  // Relance : le numéro est celui du job, pas celui d'une ancienne ligne du tableau.
  if (!relance) items.forEach(it => {
    const input = document.querySelector(`.tmdb-id-input[data-item-id="${CSS.escape(it.id)}"]`);
    if (!input) return;
    const n = parseInt(input.value, 10);
    const liveId = (Number.isFinite(n) && n > 0) ? n : 0;
    if (liveId !== (it.tmdb_id || 0)) {
      _scanTmdbChanged(it.id, input.value); // commits to scanItems
      it.tmdb_id      = liveId;             // also update the local reference
      it.tmdb_saisi   = liveId;
      it.tmdb_modifie = true;
      it.tmdb_origin  = "";                 // stale — let server re-fetch for new ID
    }
  });

  // Fetch normalized names
  let normalizedMap = {};
  let subItemsMap   = {};
  let doubtsMap     = {};
  try {
    const resp = await fetch("/api/normalize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const data = await resp.json();
    if (_verifyItems !== items) return;   // fenêtre fermée puis rouverte entre-temps
    (data.items || []).forEach(n => {
      normalizedMap[n.id] = n.normalized || n.name;
      doubtsMap[n.id] = n.doutes || [];
      if (n.sub_items && n.sub_items.length) subItemsMap[n.id] = n.sub_items;
    });
  } catch (err) {
    if (_verifyItems !== items) return;
    console.warn("[verify] /api/normalize failed:", err);
    // Les noms bruts ne partent jamais sans être confirmés un par un
    failedEl.classList.remove("d-none");
    showToast(t("verify.doubt.failed"), "danger");
    items.forEach(it => {
      normalizedMap[it.id] = it.name;
      doubtsMap[it.id] = it.type === "collection" ? [] : ["echec"];
      if (it.type !== "collection") return;
      subItemsMap[it.id] = (it.files || []).map(f => {
        const nom = f.split("/").pop();
        return { type: "film", label: nom, path: f, name: nom, doutes: ["echec"],
                 film: { etat: "panne", genre: _genreNom(nom) } };
      });
    });
  }

  // Store originals for changed-detection styling
  items.forEach(it => { _verifyOriginals[it.id] = normalizedMap[it.id] || it.name; });

  // Populate table — main rows + optional accordion sub-rows for packs
  const rowsHtml = [];
  items.forEach((item, idx) => {
    const origName     = item.name || "";
    const normName     = normalizedMap[item.id] || origName;
    const normSafe     = escHtml(normName);
    const safeId       = escHtml(item.id);
    const subs         = subItemsMap[item.id] || [];
    const hasAccordion = subs.length > 0;
    const isCollection = item.type === "collection";     // un nom par film, aucun pour le dossier
    const doutes       = doubtsMap[item.id] || [];
    // Un pack s'ouvre de lui-même s'il contient un doute
    const open         = isCollection || subs.some(s => (s.doutes || []).length);

    const _isSerieEp = item.type === "file" && (item.episode_num != null || /\bS\d{1,2}E\d{1,2}\b/i.test(item.name));
    const _typeLbl   = _isSerieEp ? t("jobs.type.episode") : _typeLabel(item.type);
    const _typeCls   = _isSerieEp ? "bg-success" : "bg-secondary";
    const typeBadge  = `<span class="badge ${_typeCls} font-mono ms-1" style="font-size:.6rem">${escHtml(_typeLbl)}</span>`;
    const srcHtml   = _verifySourceHtml(origName, normName);
    const diffHtml  = _verifyDiffBadgesHtml(origName, normName);

    const numCell = hasAccordion
      ? `<span class="verify-toggle-btn me-1" data-verify-toggle="${safeId}"
              onclick="_toggleVerifyAccordion('${safeId}')"
              title="${t('verify.accordion.hint') || 'Voir les uploads prévus'}"
              style="cursor:pointer;user-select:none">${open ? "&#9660;" : "&#9654;"}</span>${idx + 1}`
      : String(idx + 1);

    rowsHtml.push(`<tr data-verify-id="${safeId}">
      <td class="text-muted small text-nowrap">${numCell}</td>
      <td class="font-mono small text-break" style="max-width:320px">
        ${srcHtml}${typeBadge}
      </td>
      <td style="min-width:${isCollection ? 220 : 260}px">
        ${isCollection ? "" : `<div class="d-flex gap-1 align-items-center">
          <input type="text"
                 ${doutes.length ? `data-doutes="${escHtml(doutes.join(","))}"` : ""}
                 class="form-control form-control-sm font-mono verify-name-input flex-grow-1"
                 data-item-id="${safeId}"
                 data-original="${normSafe}"
                 value="${escHtml(_verifyRelance?.nom || normName)}"
                 oninput="_onVerifyInput(this)"
                 autocomplete="off"
                 spellcheck="false">
          <button type="button" class="btn btn-sm btn-outline-secondary py-0 px-1 flex-shrink-0"
                  title="Réinitialiser au nom normalisé"
                  onclick="_resetVerifyInput(this)" style="font-size:.75rem">&#8634;</button>
        </div>
        <div class="mt-1">${diffHtml}</div>${_doubtHtml(doutes)}`}
      </td>
    </tr>`);

    // Accordion sub-rows (hidden by default, editable)
    subs.forEach((sub, si) => {
      const isLast     = si === subs.length - 1;
      const connector  = isLast ? "└─" : "├─";
      const badgeCls   = sub.type === "season" ? "bg-info text-dark" : "bg-secondary";
      const subNormSafe   = escHtml(sub.name || "");
      // Film d'une collection : repéré par son chemin ; autre sous-envoi : par son nom source
      const subKey        = sub.path ? `data-path="${escHtml(sub.path)}"`
                                     : `data-source-name="${escHtml(sub.source_name || "")}"`;
      const subDoutes     = sub.doutes || [];
      if (sub.path) {
        _films.set(sub.path, { item, film: sub.film || { etat: "panne", genre: _genreNom(sub.label) },
                               confirme: false, cle: _titreAnnee((sub.name || "").trim()), seq: 0 });
      }
      rowsHtml.push(`<tr class="verify-sub-row ${open ? "" : "d-none"} bg-body-secondary border-top border-bottom border-secondary-subtle" data-verify-parent="${safeId}">
        <td></td>
        <td class="small text-muted py-1 ps-1 ${sub.path ? "" : "text-nowrap"}">
          <span class="font-mono text-muted me-1" style="font-size:1rem;vertical-align:middle">${connector}</span><span class="badge ${badgeCls} font-mono ${sub.path ? "text-wrap text-break text-start" : ""}" style="font-size:.65rem${sub.path ? ";max-width:min(20rem,22vw)" : ""}">${escHtml(sub.label)}</span>
        </td>
        <td class="py-1" style="min-width:${sub.path ? 220 : 260}px">
          <div class="d-flex gap-1 align-items-center">
            <input type="text"
                   class="form-control form-control-sm font-mono verify-sub-input flex-grow-1"
                   ${subKey}
                   ${subDoutes.length ? `data-doutes="${escHtml(subDoutes.join(","))}"` : ""}
                   data-original="${subNormSafe}"
                   value="${subNormSafe}"
                   oninput="_onVerifyInput(this)"
                   autocomplete="off"
                   spellcheck="false">
            <button type="button" class="btn btn-sm btn-outline-secondary py-0 px-1 flex-shrink-0"
                    title="Réinitialiser"
                    onclick="_resetVerifyInput(this)" style="font-size:.75rem">&#8634;</button>
          </div>${_doubtHtml(subDoutes)}${sub.path ? _filmHtml(sub.path) : ""}
        </td>
      </tr>`);
    });
  });
  tbody.innerHTML = rowsHtml.join("");

  // Count badge
  countEl.textContent = t("verify.count", items.length) || `${items.length} élément(s)`;

  // Show table
  loading.classList.add("d-none");
  tableWrap.classList.remove("d-none");
  _bindFilms();
  // Relance : le dernier nom envoyé compte comme une saisie
  if (_verifyRelance?.nom) tbody.querySelectorAll(".verify-name-input").forEach(_onVerifyInput);
  _updateDoubts();
  // Nom proposé qui dit épisode quand la fiche cherchée dit film, ou l'inverse : relue
  _films.forEach((e, path) => _checkFilmGenre(_filmInput(path)));

  // Apply locale to new elements
  document.querySelectorAll("#modal-verify [data-i18n]").forEach(el => {
    el.textContent = t(el.dataset.i18n);
  });
}

/** Reset an input (main or sub) to the auto-normalized value. */
function _resetVerifyInput(btn) {
  const input = btn.closest(".d-flex").querySelector("input[data-original]");
  if (!input) return;
  input.value = input.dataset.original || "";
  _onVerifyInput(input);
  if (input.dataset.path) _checkFilmGenre(input);
}

/** Highlight input if value differs from the auto-normalized original. */
function _onVerifyInput(input) {
  const original = input.dataset.original || "";
  const changed  = input.value.trim() !== original.trim();
  input.classList.toggle("is-valid",   changed);
  input.classList.toggle("border-warning", changed);
  if (input.dataset.doutes) {
    if (changed) delete input.dataset.confirme;   // annuler la modification remet le doute
    _updateDoubts();
  }
  if (input.dataset.path) _onFilmName(input);
}

/** Toggle accordion sub-rows for an integrale / S01 pack row. */
function _toggleVerifyAccordion(id) {
  const subRows = document.querySelectorAll(`[data-verify-parent="${id}"]`);
  const btn     = document.querySelector(`[data-verify-toggle="${id}"]`);
  const isOpen  = subRows.length > 0 && !subRows[0].classList.contains("d-none");
  subRows.forEach(r => r.classList.toggle("d-none", isOpen));
  if (btn) btn.innerHTML = isOpen ? "&#9654;" : "&#9660;";
}

/**
 * Called when user clicks "Lancer les jobs" inside the verification modal.
 * Collects (possibly edited) names, stores as custom_name, then creates jobs.
 */
async function _confirmVerify() {
  if (_doubtInputs().length) return;
  if (_filmsEnRelecture()) return;
  const confirmBtn = document.getElementById("btn-verify-confirm");
  confirmBtn.disabled = true;

  // Lignes à envoyer à la main : aucun job n'est créé pour elles
  const ecartes = new Set();
  document.querySelectorAll("#verify-tbody input[data-doutes]").forEach(input => {
    const row  = input.closest("tr");
    const item = _verifyItems.find(i => i.id === (row.dataset.verifyParent || row.dataset.verifyId));
    if (!item) return;
    // Corrigé en série : l'ID TMDB trouvé comme film ne vaut plus
    if (item.type === "file" && item.season_num == null && item.episode_num == null
        && _numberingFix(input) === "serie") {
      item.tmdb_id = 0;
      item.tmdb_origin = "";
    }
    if (!_byHand(input)) return;
    if (input.classList.contains("verify-name-input")) ecartes.add(item.id);
    else if (input.dataset.path) {    // un film d'une collection
      item.files = (item.files || []).filter(f => f !== input.dataset.path);
      if (!item.files.length) ecartes.add(item.id);
    }   // saison ou épisode d'un pack : la CLI les refuse, le reste part
  });

  // Seuls les numéros sûrs ou confirmés partent : les autres films attendent
  _verifyItems.forEach(item => { delete item.film_tmdb; });
  _films.forEach((e, path) => {
    if (!["sur", "confirme"].includes(_etatFilm(path))) return;
    const { id, genre, origine } = e.film;
    const saisi = !!e.confirme;      // confirmé à la main : retenu pour ce titre une fois accepté
    (e.item.film_tmdb = e.item.film_tmdb || {})[path] = { id, genre, origine, saisi };
  });

  // Noms validés par l'utilisateur (confirmés ou saisis) : la CLI n'accepte qu'eux malgré un doute
  _verifyItems.forEach(item => {
    delete item.custom_name;
    delete item.sub_custom_names;
    delete item.film_names;
    delete item.noms_confirmes;
  });
  document.querySelectorAll("#verify-tbody input[data-original]").forEach(input => {
    const row  = input.closest("tr");
    const item = _verifyItems.find(i => i.id === (row.dataset.verifyParent || row.dataset.verifyId));
    const value = input.value.trim();
    if (!item || !value || (!input.dataset.confirme && value === input.dataset.original)) return;
    (item.noms_confirmes = item.noms_confirmes || []).push(value);
  });

  // Collect edited names from main rows
  document.querySelectorAll(".verify-name-input").forEach(input => {
    const id   = input.dataset.itemId;
    const item = _verifyItems.find(i => i.id === id);
    if (!item) return;
    const edited = input.value.trim();
    if (edited && edited !== (input.dataset.original || "")) {
      item.custom_name = edited;
    } else {
      // Store the normalized name even when unchanged — useful for display in job transcript
      item.custom_name = edited || item.name;
    }
  });

  // Collect sub-item edited names (season packs within integrale / S01E01)
  // Stored as sub_custom_names: { source_name → custom_name } on the parent item.
  const subNamesByParent = {};
  document.querySelectorAll(".verify-sub-input").forEach(input => {
    const parentId   = input.closest("tr").dataset.verifyParent;
    const sourceName = input.dataset.sourceName;
    const edited     = input.value.trim();
    if (!parentId || !edited) return;
    if (input.dataset.path) {
      const film = _verifyItems.find(i => i.id === parentId);
      if (film) (film.film_names = film.film_names || {})[input.dataset.path] = edited;
      return;
    }
    if (!sourceName) return;
    if (!subNamesByParent[parentId]) subNamesByParent[parentId] = {};
    subNamesByParent[parentId][sourceName] = edited;
  });
  _verifyItems.forEach(item => {
    const subs = subNamesByParent[item.id];
    if (subs) item.sub_custom_names = subs;
  });

  // Hide modal
  bootstrap.Modal.getOrCreateInstance(document.getElementById("modal-verify")).hide();

  if (ecartes.size) showToast(t("verify.doubt.manuel"), "warning");
  const aLancer = _verifyItems.filter(i => !ecartes.has(i.id));
  if (!aLancer.length) return;

  if (_verifyRelance) {
    const { jid, btn } = _verifyRelance;
    const { custom_name, noms_confirmes } = aLancer[0];
    await _relancer(jid, btn, { custom_name, noms_confirmes });
    return;
  }

  // Actually create the jobs
  await _doStartJobs(aLancer);
}

/**
 * Core job-creation logic (extracted from startJobs so it can be called
 * both directly and after the verification modal confirms).
 */
async function _doStartJobs(toSend) {
  // Vérifiée entre-temps et devenue autre chose : pas lancée sans nouvelle confirmation
  const actuels = new Map(scanItems.map(i => [i.id, i.status]));
  const changees = toSend.filter(i => actuels.has(i.id) && actuels.get(i.id) !== i.status);
  if (changees.length) {
    showToast(t("jobs.toast.changed_meanwhile", changees.length), "warning");
    toSend = toSend.filter(i => !changees.includes(i));
    if (!toSend.length) return;
  }
  document.getElementById("btn-start").disabled = true;

  const envoyer = async (items, force) => {
    const r = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items, force }),
    });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  };
  let data = {};
  try {
    data = await envoyer(toSend, false);
  } catch {
    showToast(t("jobs.toast.create_failed"), "danger");
  }
  let created = data.created || [];

  // Déjà en ligne ou en cours : une seule confirmation, puis nouvel envoi forcé
  const aConfirmer = data.a_confirmer || [];
  // En file ou en cours : jamais une seconde fois, même en forçant
  const enCours = [...(data.en_cours || [])];
  let refusees = aConfirmer.map(c => c.id);
  if (aConfirmer.length &&
      confirm(t("jobs.confirm.force_create", aConfirmer.map(c => c.nom).join("\n")))) {
    const renvoi = toSend.flatMap(item => {
      const siens = aConfirmer.filter(c => c.id === item.id);
      if (!siens.length) return [];
      // Collection : seulement les films refusés
      return [item.type === "collection" ? { ...item, files: siens.map(c => c.chemin) } : item];
    });
    try {
      const second = await envoyer(renvoi, true);
      created = created.concat(second.created || []);
      // Par identifiant de ligne : les jobs d'une collection en ont d'autres
      refusees = (second.a_confirmer || []).map(c => c.id);
      enCours.push(...(second.en_cours || []));
    } catch {
      showToast(t("jobs.toast.create_failed"), "danger");
    }
  }
  refusees.push(...enCours.map(c => c.id));
  // showToast n'a qu'un emplacement : un seul message dit les jobs et les films restés
  const envoyes = new Set(created.map(j => j.path));
  const films = toSend.filter(i => i.type === "collection").flatMap(item =>
    ((scanItems.find(i => i.id === item.id) || item).files || []).filter(f => !envoyes.has(f))
      .map(f => f.split("/").pop()));
  const bilan = () => {
    const noms = films.slice(0, 3).join(", ") + (films.length > 3 ? ` +${films.length - 3}` : "");
    const message = [created.length ? t("jobs.toast.jobs_created", created.length) : "",
                     films.length ? t("jobs.toast.films_restants", noms) : "",
                     enCours.length ? t("jobs.toast.en_cours", enCours.length) : ""].filter(Boolean).join(" · ");
    showToast(message, films.length || enCours.length ? "warning" : "success");
  };
  // Rien n'est parti (échec ou refus) : le tableau reste tel quel
  // (requête en échec : son message reste)
  if (!created.length) { if (data.created && (films.length || enCours.length)) bilan(); updateScanSummary(); return; }

  // Collection : seuls les films partis quittent la ligne, les autres restent à l'écran
  const restees = new Set(refusees);
  const finies = new Set(_verifyEcartes.map(i => i.id));
  toSend.forEach(item => {
    if (item.type !== "collection") {
      if (!restees.has(item.id)) finies.add(item.id);
      return;
    }
    const ligne = scanItems.find(i => i.id === item.id) || item;
    const partis = (ligne.files || []).filter(f => envoyes.has(f));
    const reste = (ligne.files || []).filter(f => !envoyes.has(f));
    if (!reste.length) { finies.add(item.id); return; }
    if (!partis.length) return;
    ligne.films_partis = [...(ligne.films_partis || []), ...partis];
    ligne.files = reste;
  });
  if (_analyse || _verifyPendantAnalyse || films.length) {
    // Le reste du tableau sert encore ; une ligne lancée n'est pas proposée une seconde fois
    _retirerLignes(finies);
  } else {
    document.getElementById("scan-preview").classList.add("d-none");
    scanItems = [];
  }
  _rangerDoublonsCertains(_verifyEcartes.filter(_prenable));   // pas ce qui est parti entre-temps
  _verifyEcartes = [];
  await ensureSocketConnected();

  await new Promise(resolve => {
    let i = 0;
    function renderBatch() {
      const end = Math.min(i + 10, created.length);
      for (; i < end; i++) {
        const j = created[i];
        activeJobs[j.id] = { ...j, tmdbId: j.tmdb_id || 0 };
        renderJob(j, { skipReorder: true });
      }
      if (i < created.length) {
        (window.requestIdleCallback || setTimeout)(renderBatch, 0);
      } else {
        reorderJobCards();
        resolve();
      }
    }
    renderBatch();
  });
  await syncJobsFromApi();
  refreshEmptyState();
  updateBadge();
  startJobsLiveSync();
  const jobsTabEl = document.getElementById("tab-jobs-btn");
  if (jobsTabEl) bootstrap.Tab.getOrCreateInstance(jobsTabEl).show();
  bilan();
}

async function startJobs() {
  _retenirChoix();  // derniers clics compris
  const checked = new Set(
    [...document.querySelectorAll(".item-chk:checked")].map(c => c.dataset.id)
  );
  const toSend = scanItems.filter(i => _prenable(i) && checked.has(i.id));

  if (!toSend.length) {
    showToast(t("jobs.toast.no_selected"), "warning");
    return;
  }

  // L: bulk confirm when starting many items at once
  if (toSend.length >= _BULK_CONFIRM_THRESHOLD) {
    if (!confirm(t("jobs.confirm.bulk_start", toSend.length))) return;
  }

  const forcedDups = toSend.filter(i => i.status === "duplicate_ask" || i.status === "duplicate");
  if (forcedDups.length && !confirm(t("jobs.confirm.upload_duplicates", forcedDups.length))) return;

  const nonVerifies = toSend.filter(i => i.dup_non_verifie).length;
  if (nonVerifies && !confirm(t("jobs.confirm.upload_unverified", nonVerifies))) return;

  // ── Verification step: show modal before creating jobs ────────────────────
  // Une analyse peut remplacer le tableau pendant la fenêtre : on relève les écartés ici.
  // Un doublon coché puis masqué par un filtre n'est pas « laissé de côté ».
  _verifyEcartes = scanItems.filter(i => i.status === "duplicate" && _prenable(i) && !checked.has(i.id) && !_choixPour(i));
  _verifyPendantAnalyse = !!_analyse;
  // Des copies : la vérification en cours ne change pas ce qui vient d'être confirmé
  await _openVerifyModal(toSend.map(i => ({ ...i })));
  // _confirmVerify() (modal button) will call _doStartJobs() when confirmed.
}

function cancelJob(btn) {
  const jid = btn.closest(".job-card").dataset.jobId;
  fetch(`/api/jobs/${jid}`, { method: "DELETE" });
}

async function retryJob(btn) {
  const jid = btn.closest(".job-card").dataset.jobId;
  // Refusé, rien d'envoyé : le nom peut être corrigé avant de repartir
  if (activeJobs[jid]?.outcome === "refuse") {
    let info = {};
    btn.disabled = true;
    try {
      const r = await fetch(`/api/jobs/${jid}/retry`);
      if (r.ok) info = await r.json();
    } catch { /* relance simple */ } finally {
      btn.disabled = false;
    }
    if (info.item) {
      await _openVerifyModal([info.item], { jid, btn, nom: info.nom });
      return;
    }
  }
  await _relancer(jid, btn);
}

async function _relancer(jid, btn, noms = {}) {
  const relancer = force => fetch(`/api/jobs/${jid}/retry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...noms, force }),
  });
  let r, data;
  btn.disabled = true;  // pas de second clic pendant la requête
  try {
    r    = await relancer(false);
    data = await r.json().catch(() => ({}));
    if (r.status === 409 && data.error === "force_requise") {
      if (!confirm(t("jobs.confirm.force_retry"))) return;
      r    = await relancer(true);
      data = await r.json().catch(() => ({}));
    }
  } finally {
    btn.disabled = false;
  }
  if (!r.ok || !data.created) {
    const cle = ["sans_numero", "nom_refuse", "en_cours"].includes(data.error) ? `retry_${data.error}` : "retry_failed";
    showToast(t(`jobs.toast.${cle}`), "danger");
    return;
  }
  const j = data.created;
  activeJobs[j.id] = { ...j, tmdbId: j.tmdb_id || 0 };
  renderJob(j);
  refreshEmptyState();
  updateBadge();
  _majEnvois();
  showToast(t("jobs.toast.retry_created"), "success");
}

function _collectTerminalJobIds() {
  const ids = new Set();
  Object.entries(activeJobs).forEach(([id, j]) => {
    if (_TERMINAL_JOB_STATUSES.has(j?.status)) ids.add(id);
  });
  document.querySelectorAll(".job-card").forEach(card => {
    const id = card.dataset.jobId;
    const st = activeJobs[id]?.status || card.dataset.jobStatus;
    if (id && _TERMINAL_JOB_STATUSES.has(st)) ids.add(id);
  });
  return [...ids];
}

function _removeJobCards(ids) {
  (ids || []).forEach(id => {
    if (!id) return;
    _resetTmdbPromptState(id);
    if (id === _activeConsoleJobId) hideActiveConsoleDock(id);
    document.querySelector(`.job-card[data-job-id="${id}"]`)?.remove();
    delete activeJobs[id];
    delete _pendingOutput[id];
  });
  refreshEmptyState();
  updateBadge();
  _majEnvois();
  if (!_hasActiveJobs()) stopJobsLiveSync();
}

async function clearDoneJobs() {
  const localIds  = _collectTerminalJobIds();
  const histRemoved = scanItems.filter(i => i.status === "history").length;
  scanItems = scanItems.filter(i => i.status !== "history");

  // Persist updated scanItems so stale "history" rows don't re-appear on next
  // page load from the localStorage cache.
  if (typeof _currentScanFolder !== "undefined" && _currentScanFolder) {
    setScanCache(_currentScanFolder, scanItems);
  }

  hideScanHistory   = true;
  hideDuplicateZero = false;
  hideSkipped       = false;
  const chkHist = document.getElementById("chk-show-history");
  if (chkHist) chkHist.checked = false;
  const chkDup  = document.getElementById("chk-hide-zero-dup");
  if (chkDup)  chkDup.checked = false;
  const chkSkip = document.getElementById("chk-hide-skipped");
  if (chkSkip) chkSkip.checked = false;
  renderPreview(scanItems);
  updateScanSummary();

  let jobsRemoved = 0;
  if (localIds.length) {
    try {
      const resp = await fetch("/api/jobs/clear", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      const allIds = [...new Set([...localIds, ...(data.ids || [])])];
      _removeJobCards(allIds);
      jobsRemoved = allIds.length;
    } catch {
      _removeJobCards(localIds);
      jobsRemoved = localIds.length;
    }
  }

  const total = histRemoved + jobsRemoved;
  if (!total) {
    showToast(t("jobs.toast.clear_none"), "info");
    return;
  }
  if (histRemoved && jobsRemoved) {
    showToast(t("jobs.toast.clear_done_mix", histRemoved, jobsRemoved), "success");
  } else if (histRemoved) {
    showToast(t("jobs.toast.clear_history", histRemoved), "success");
  } else {
    showToast(t("jobs.toast.clear_done", jobsRemoved), "success");
  }
}

// ── UI helpers ────────────────────────────────────────────────────────────
function refreshEmptyState() {
  const hasJobs = document.querySelector(".job-card") !== null;
  document.getElementById("jobs-empty")?.classList.toggle("d-none", hasJobs);
}

function updateBadge() {
  const n = Object.values(activeJobs).filter(j => ["pending", "running"].includes(j.status)).length;
  for (const id of ["badge-running", "badge-jobs-tab"]) {
    const el = document.getElementById(id);
    if (el) { el.textContent = n; el.classList.toggle("d-none", n === 0); }
  }
  updateQueueEta();
}

document.addEventListener("locale-changed", () => {
  document.querySelectorAll(".job-card").forEach(card => {
    const jid = card.dataset.jobId;
    if (activeJobs[jid]) applyStatus(card, activeJobs[jid].status);
    updateTmdbBadge(card);
  });
  refreshEmptyState();
});
