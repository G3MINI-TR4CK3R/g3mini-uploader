/* ── Scan folder, duplicates, preview table ─────────────────────────────────
 *
 * Depends on globals defined in dashboard.js:
 *   scanItems, hideScanHistory, hideDuplicateZero, hideSkipped, socket
 * Depends on: t(), showToast(), _notify(), escHtml()
 * ────────────────────────────────────────────────────────────────────────── */
"use strict";

// ── Sort state + cancel state ─────────────────────────────────────────────────
let _scanSortCol     = "";
let _scanSortAsc     = true;
let _currentScanTaskId = null;
let _scanGen         = 0;  // la réponse d'une analyse remplacée est ignorée
let _dossierTableau  = ""; // dossier auquel appartient le tableau affiché
// Tâche suivie : { taskId, dossier, genre, affiche (lignes à l'écran), depuis, lancees }
let _analyse         = null;
const _SUIVI_CLE     = "u3d-scan-suivi";  // pour reprendre le suivi après un rechargement

function _setCancelBtnVisible(show) {
  const btn = document.getElementById("btn-cancel-scan");
  if (!btn) return;
  btn.classList.toggle("d-none", !show);
  btn.disabled = false;
}

async function cancelScan() {
  if (!_currentScanTaskId) return;
  const btn = document.getElementById("btn-cancel-scan");
  if (btn) btn.disabled = true;
  try {
    await fetch(`/api/scan/${_currentScanTaskId}/cancel`, { method: "POST" });
  } catch {}
}

function sortScan(col) {
  if (_scanSortCol === col) { _scanSortAsc = !_scanSortAsc; }
  else { _scanSortCol = col; _scanSortAsc = col !== "size_gb"; } // size desc by default
  // Update indicators
  document.querySelectorAll("[id^='sort-'][id$='-ind']").forEach(el => el.textContent = "");
  const ind = document.getElementById(`sort-${col}-ind`);
  if (ind) ind.textContent = _scanSortAsc ? " ▲" : " ▼";
  renderPreview(scanItems);
}

// ── Scan progress bar ─────────────────────────────────────────────────────
const _SCAN_PHASES = {
  inventory:  { label: () => t("scan.progress.inventory"), pct: 15 },
  scanning:   { label: () => t("scan.progress.scanning"),  pct: 45 },
  tmdb:       { label: () => t("scan.progress.tmdb"),      pct: 70 },
  duplicates: { label: () => t("scan.progress.duplicates"),pct: 90 },
  done:       { label: () => t("scan.progress.done"),      pct: 100 },
};

function _setScanProgress(phase, detail, event) {
  const wrap  = document.getElementById("scan-progress-wrap");
  const bar   = document.getElementById("scan-progress-bar");
  const label = document.getElementById("scan-progress-label");
  const detEl = document.getElementById("scan-progress-detail");
  if (!wrap) return;
  if (phase === "done") {
    bar.style.width = "100%";
    bar.classList.remove("progress-bar-animated");
    setTimeout(() => {
      wrap.classList.add("d-none");
      bar.style.width = "0%";
      bar.classList.add("progress-bar-animated");
    }, 600);
    return;
  }
  wrap.classList.remove("d-none");
  const cfg = _SCAN_PHASES[phase] || _SCAN_PHASES.inventory;

  // For TMDB phase, compute a smooth % between 45 and 70 based on progress
  let pct = cfg.pct;
  if (phase === "tmdb" && event?.total > 0) {
    pct = Math.round(45 + 25 * (event.done / event.total));
  }
  bar.style.width = pct + "%";
  if (label) label.textContent = cfg.label();
  if (detEl) {
    if (phase === "tmdb" && event?.total > 0) {
      detEl.textContent = `${event.done}/${event.total}`;
    } else {
      detEl.textContent = detail || "";
    }
  }
}

// ── Échec d'analyse : un encadré reste à la place du tableau ────────────────
function _afficherEchec(message, reglage = "") {
  const box = document.getElementById("scan-echec");
  if (!box) return;
  box.textContent = message;
  box.insertAdjacentHTML("beforeend", lienReglage(reglage));
  box.classList.toggle("d-none", !message);
}

/** Rien de ce qui reste à l'écran ou en cache ne correspondrait au dossier : on l'ôte. */
function _echecScan(message, niveau = "danger", reglage = "") {
  scanItems = [];
  _dossierTableau = "";
  renderPreview(scanItems);
  updateScanSummary();
  _showScanActions(false);
  _updateIgnoreDupsBtn();
  clearScanCache(_currentScanFolder);
  fetch("/api/scan/cache", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: _currentScanFolder, action: "clear" }),
  }).catch(() => {});
  _afficherEchec(message, reglage);
  showToast(message, niveau, reglage);
}

/** Annulation ou refus : rien n'a changé, le tableau du même dossier reste. */
function _arretScan(message, niveau, reglage = "") {
  if (!scanItems.length || _dossierTableau !== _currentScanFolder) {
    _echecScan(message, niveau, reglage);
    return;
  }
  setScanCacheWithServer(_currentScanFolder, scanItems);
  _afficherEchec(message, reglage);
  showToast(message, niveau, reglage);
}

/** Changement de dossier : l'analyse en cours ne doit plus rien afficher. */
function _abandonnerScan() {
  _scanGen += 1;
  _afficherEchec("");
  cancelScan();  // sans effet tant que le serveur n'a pas rendu l'identifiant
  _currentScanTaskId = null;
  _setCancelBtnVisible(false);
  // Sans le délai de « done », qui masquerait la barre de l'analyse suivante
  document.getElementById("scan-progress-wrap")?.classList.add("d-none");
  _finSuivi();
}

// ── Scan actions ──────────────────────────────────────────────────────────
function _showScanActions(visible) {
  const el = document.getElementById("scan-actions");
  if (el) el.classList.toggle("d-none", !visible);
}

async function _doScan(extraParams = {}) {
  // E: use cached _currentScanFolder when available; only hit /api/settings on first call
  let src = _currentScanFolder || "";
  if (!src) {
    const settingsResp = await fetch("/api/settings");
    const { web } = await settingsResp.json();
    src = web?.source_folder || "";
  }
  if (!src) {
    showToast(t("jobs.toast.no_source"), "warning", "dossier");
    return;
  }

  // B: disable scan button for the duration of the request
  const _btnScan = document.getElementById("btn-scan");
  if (_btnScan) _btnScan.disabled = true;
  cancelScan();  // une vérification en cours est remplacée
  _finSuivi();
  if (_btnScan) _btnScan.disabled = true;

  const gen = ++_scanGen;
  _afficherEchec("");
  showToast(t("jobs.toast.scanning"), "info");
  _currentScanFolder = src;
  clearScanCache(src);
  // Also clear server cache
  fetch("/api/scan/cache", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: src, action: "clear" }),
  }).catch(() => {});
  _setScanProgress("inventory", "");
  try {
    const resp = await fetch("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_folder: src,
        include_history: !!document.getElementById("chk-show-history")?.checked,
        ...extraParams,
      }),
    });
    const init = await resp.json();
    if (gen !== _scanGen) {
      // Abandonnée avant de connaître son identifiant : on l'annule maintenant
      if (init.task_id) fetch(`/api/scan/${init.task_id}/cancel`, { method: "POST" }).catch(() => {});
      return;
    }
    if (!init.task_id) {
      _setScanProgress("done", "");
      _arretScan(t("scan.echec.erreur", init.error || resp.status), "danger", init.reglage);
      return;
    }
    _demarrerSuivi({ taskId: init.task_id, dossier: src, genre: "scan" });
    await _suivreAnalyse(gen);
  } catch (err) {
    console.error(err);
    if (gen !== _scanGen) return;
    _setScanProgress("done", "");
    if (_analyse?.affiche) showToast(t("jobs.toast.scan_error"), "danger");
    else _echecScan(t("scan.echec.injoignable"));
  } finally {
    // B: always re-enable the scan button and hide cancel button
    if (gen === _scanGen) {
      _currentScanTaskId = null;
      _setCancelBtnVisible(false);
      _finSuivi();
    }
  }
}

// ── Suivi d'une tâche : lignes affichées avant la fin ────────────────────────

/** Boutons qui relanceraient un travail sur le tableau, et libellé de l'arrêt. */
function _boutonsAnalyse(enCours) {
  ["btn-scan", "btn-rescan", "btn-recheck-tmdb", "btn-recheck-dup"].forEach(id => {
    const b = document.getElementById(id);
    if (b) b.disabled = enCours;
  });
  const libelle = document.querySelector("#btn-cancel-scan span");
  if (libelle) {
    const cle = enCours && _analyse?.affiche ? "scan.btn.stop" : "scan.btn.cancel";
    libelle.dataset.i18n = cle;
    libelle.textContent = t(cle);
  }
}

function _memoriserSuivi() {
  if (!_analyse) return;
  const { taskId, dossier, genre, lancees } = _analyse;
  let { decoches, saisies } = _analyse;   // tant que les lignes ne sont pas revenues
  if (_analyse.affiche) {
    decoches = scanItems.filter(i => _choix.get(i.id)?.coche === false).map(i => [i.id, i.status]);
    saisies  = scanItems.filter(i => i.tmdb_modifie || i.type_choisi || i.films_partis);
  }
  try {
    localStorage.setItem(_SUIVI_CLE, JSON.stringify(
      { taskId, dossier, genre, lancees: [...lancees], decoches, saisies }));
  }
  catch { /* quota : pas de reprise après rechargement */ }
}

function _demarrerSuivi(champs) {
  _analyse = { affiche: false, depuis: 0, lancees: new Set(), ...champs };
  _currentScanTaskId = _analyse.taskId;
  _memoriserSuivi();
  _setCancelBtnVisible(true);
  _boutonsAnalyse(true);
}

function _finSuivi() {
  if (_analyse) {
    try {
      // Un autre onglet a pu enregistrer sa propre tâche : on la lui laisse
      if (JSON.parse(localStorage.getItem(_SUIVI_CLE))?.taskId === _analyse.taskId) {
        localStorage.removeItem(_SUIVI_CLE);
      }
    } catch {}
    _analyse = null;
  }
  _boutonsAnalyse(false);
}

/** Lignes lancées ou ignorées : le serveur ne doit plus les ramener. */
function _oublierLignes(ids) {
  if (!_analyse) return;
  ids.forEach(id => _analyse.lancees.add(id));
  _memoriserSuivi();
}

/** Retire des lignes parties en jobs sans vider le reste du tableau. */
function _retirerLignes(ids) {
  _oublierLignes([...ids]);
  scanItems = scanItems.filter(i => !ids.has(i.id));
  if (_dossierTableau) setScanCacheWithServer(_dossierTableau, scanItems);
  renderPreview(scanItems, true);
  updateScanSummary();
  _updateIgnoreDupsBtn();
}

/** Au chargement de la page : reprendre le suivi d'une longue analyse. */
async function _reprendreAnalyse(dossier) {
  let garde = null;
  try { garde = JSON.parse(localStorage.getItem(_SUIVI_CLE)); } catch {}
  if (!garde?.taskId || garde.dossier !== dossier || _analyse) return;
  const gen = ++_scanGen;
  _currentScanFolder = dossier;
  _demarrerSuivi({ ...garde, lancees: new Set(garde.lancees), reprise: true });
  _setScanProgress("scanning", "");
  try {
    await _suivreAnalyse(gen);
  } finally {
    if (gen === _scanGen) {
      _currentScanTaskId = null;
      _setCancelBtnVisible(false);
      _finSuivi();
    }
  }
}

async function _suivreAnalyse(gen) {
  const analyse = _analyse;
  const data = await _waitForScanResult(analyse.taskId,
                                        d => { if (gen === _scanGen) _recevoir(d); }, analyse.depuis);
  if (gen !== _scanGen) return;
  const affiche = analyse.affiche;
  _finSuivi();
  _setScanProgress("done", "");
  if (!data || data.__cancelled || data.__echec) {
    const arretee = !!data?.__cancelled;
    const message = arretee
      ? (affiche ? t("scan.toast.stopped", scanItems.filter(i => i.dup_non_verifie).length)
                 : t("scan.toast.cancelled"))
      : data ? t("scan.echec." + data.__echec, data.detail || "") : t("scan.echec.injoignable");
    if (affiche) _redessiner();
    // Des lignes reçues restent : ce qui est vérifié le reste, le reste ne l'est pas
    if (arretee || affiche || analyse.reprise) _arretScan(message, arretee ? "secondary" : "danger", data?.reglage);
    else _echecScan(message, "danger", data?.reglage);
    return;
  }
  window._dupSkipTh = data.duplicate_skip_threshold_pct ?? 0;
  if (analyse.genre === "scan") _bilanScan(data, analyse, affiche);
  else _bilanDoublons(data);
}

function _recevoir(d) {
  if (!_analyse) return;
  _majBarre(d);
  if (!d.items?.length) return;
  if (_analyse.affiche) _majLignes(d.items);
  else _premieresLignes(d.items);
}

function _majBarre(d) {
  if (d.phase !== "verification" || d.status !== "running") return;
  const wrap = document.getElementById("scan-progress-wrap");
  if (!wrap) return;
  wrap.classList.remove("d-none");
  document.getElementById("scan-progress-bar").style.width =
    Math.round(45 + 55 * (d.fait / (d.total || 1))) + "%";
  document.getElementById("scan-progress-label").textContent = d.reprise_dans
    ? t(d.attendu === "tmdb" ? "scan.progress.reprise_tmdb" : "scan.progress.reprise", d.reprise_dans)
    : t("scan.progress.verification", d.fait, d.total);
  document.getElementById("scan-progress-detail").textContent = "";
}

function _filtresAZero() {
  hideDuplicateZero  = false;
  hideSkipped        = false;
  _scanFilterText    = "";
  const chkDup  = document.getElementById("chk-hide-zero-dup");
  if (chkDup)  chkDup.checked = false;
  const chkSkip = document.getElementById("chk-hide-skipped");
  if (chkSkip) chkSkip.checked = false;
  const filterInp = document.getElementById("scan-filter-input");
  if (filterInp) filterInp.value = "";
}

function _premieresLignes(items) {
  _analyse.affiche = true;
  const saisies = new Map((_analyse.saisies || []).map(i => [i.id, i]));
  scanItems = items.filter(i => !_analyse.lancees.has(i.id))
    .map(i => saisies.has(i.id) ? _fusionner(saisies.get(i.id), i) : i);
  _dossierTableau = _analyse.dossier;
  // Après un rechargement : les cases décochées le restent
  (_analyse.decoches || []).forEach(([id, status]) => _choix.set(id, { status, nv: false, coche: false }));
  _filtresAZero();
  renderPreview(scanItems);
  updateScanSummary();
  _showScanActions(true);
  _boutonsAnalyse(true);
  _updateIgnoreDupsBtn();
  if (!hideScanHistory) _chargerHistorique();
}

/** Version du serveur, sans écraser ce que l'utilisateur a choisi entre-temps.
 *  Vérifiée avec un autre type ou un autre ID que le sien, la ligne ne l'est pas. */
function _fusionner(ancien, neuf) {
  if (ancien.type_choisi && neuf.type !== ancien.type) return { ...ancien };
  const garde = {};
  ["type_choisi", "tmdb_modifie", "tmdb_id_locked", "tmdb_saisi"].forEach(k => { if (ancien[k]) garde[k] = ancien[k]; });
  // Films déjà lancés : une analyse en cours ne les remet pas dans la ligne
  if (ancien.films_partis) Object.assign(garde, { films_partis: ancien.films_partis, files: ancien.files });
  if (ancien.tmdb_modifie && (ancien.tmdb_id || 0) !== (neuf.tmdb_id || 0)) {
    return { ...neuf, ...garde, tmdb_id: ancien.tmdb_id, tmdb_title: "", tmdb_retenu: false,
             dup_non_verifie: !!(ancien.dup_non_verifie || neuf.dup_non_verifie) };
  }
  return { ...neuf, ...garde };
}

/** Nouvelle liste de l'auto-scan : numéros tapés, types choisis et cases gardés par chemin. */
function _garderSaisies(neufs) {
  _retenirChoix();
  const anciens = new Map(scanItems.map(i => [i.path, i]));
  return neufs.map(neuf => {
    const ancien = anciens.get(neuf.path);
    if (!ancien) return neuf;
    const garde = ancien.tmdb_modifie || ancien.type_choisi
      ? { ..._fusionner(ancien, neuf), id: neuf.id } : neuf;
    if (_choix.has(ancien.id)) _choix.set(neuf.id, _choix.get(ancien.id));
    return garde;
  });
}

/** Met à jour les seules lignes changées, en place : ni défilement ni cases perdus. */
function _majLignes(lignes) {
  const parId = new Map(scanItems.map(i => [i.id, i]));
  const cases = new Map([...document.querySelectorAll("#preview-body .item-chk")].map(c => [c.dataset.id, c]));
  const changees = [];
  for (const neuve of lignes) {
    const item = parId.get(neuve.id);
    if (!item) continue;   // lancée ou ignorée entre-temps
    const c = cases.get(item.id);
    if (c && !c.disabled && c.checked !== c.defaultChecked) _retenir(c);
    const fusion = _fusionner(item, neuve);
    // Même objet : un rendu par morceaux en cours lit la ligne à jour
    Object.keys(item).forEach(k => delete item[k]);
    Object.assign(item, fusion);
    changees.push(item);
  }
  const visibles = new Set(visibleScanItems().map(i => i.id));
  changees.forEach(i => _redessinerLigne(cases.get(i.id)?.closest("tr"), i, visibles.has(i.id)));
  _majCaseDuHaut();
  updateScanSummary();
  _updateIgnoreDupsBtn();
}

/** Saisie en cours dans le tableau (ID TMDB, type), ou null. */
function _saisie(dans) {
  const actif = document.activeElement;
  return actif?.matches(".tmdb-id-input, select") && dans?.contains(actif) ? actif : null;
}

// ── Envois : l'état d'une ligne vient du dernier job sur son chemin ──────────
let _envois = new Map();  // chemin → { etat: "cours" | "parti" | "retour", job }

function _lireEnvois() {
  const envois = new Map();
  Object.values(activeJobs).forEach(job => {
    const etat = ["pending", "running"].includes(job.status) ? "cours"
      : job.outcome === "en_seed" || OUTCOMES_A_VERIFIER.includes(job.outcome) ? "parti"
      : job.outcome && !(job.status === "cancelled" && job.outcome === "inconnu") ? "retour" : null;
    // Copie : activeJobs est modifié sur place, la comparaison d'après n'y verrait rien
    if (etat && envois.get(job.path)?.etat !== "cours") envois.set(job.path, { etat, job: { ...job } });
  });
  return envois;
}

/** Envoi en file ou en cours, parti, ou revenu avec une raison ; null : aucun. */
function _envoiDe(item, envois = _envois) {
  if (!_SELECTIONNABLES.has(item.status)) return null;
  if (item.type !== "collection") return envois.get(item.path) || null;
  const films = (item.files || []).map(f => envois.get(f));
  return films.find(e => e?.etat === "cours") || films.find(e => e?.etat === "retour")
    || (films.length && films.every(Boolean) ? films[0] : null);
}

/** Ligne que l'utilisateur peut encore cocher et envoyer. */
function _prenable(item) {
  return _SELECTIONNABLES.has(item.status) && !["cours", "parti"].includes(_envoiDe(item)?.etat);
}

function _envoiHtml({ etat, job }) {
  if (etat === "cours") {
    return `<span class="badge bg-info text-dark text-wrap" title="${escHtml(t("jobs.badge.sending_hint"))}"><i class="bi bi-cloud-upload"></i> ${escHtml(t("jobs.badge.sending"))}</span>`;
  }
  if (etat === "parti") {
    const badge = job.outcome === "en_seed"
      ? `<span class="badge bg-success">${escHtml(t("jobs.badge.sent"))}</span>` : outcomeBadgeHtml(job.outcome);
    return `<span title="${escHtml(t("jobs.badge.sent_hint"))}">${badge}</span>`;
  }
  const raison = outcomeRaison(job.outcome, job.detail, job.releases);
  return ` ${outcomeBadgeHtml(job.outcome)}${raison ? `<div class="small text-muted text-break">${escHtml(raison)}</div>` : ""}`;
}

/** Un job a changé : seules les lignes concernées sont redessinées. */
function _majEnvois() {
  const saisie = _saisie(document.getElementById("preview-body"));
  if (saisie) {
    saisie.addEventListener("blur", () => setTimeout(_majEnvois, 0), { once: true });
    return;
  }
  const avant = _envois;
  _envois = _lireEnvois();
  // Jobs terminés retirés de la liste : ce qu'ils ont envoyé n'est pas proposé de nouveau
  const finies = scanItems.filter(i => _envoiDe(i, avant)?.etat === "parti" && !_envoiDe(i)).map(i => i.id);
  if (finies.length) _retirerLignes(new Set(finies));
  const cle = e => e ? JSON.stringify([e.etat, e.job.outcome, e.job.detail]) : "";
  const changees = scanItems.filter(i => cle(_envoiDe(i, avant)) !== cle(_envoiDe(i)));
  if (!changees.length) return;
  _retenirChoix();
  const cases = new Map([...document.querySelectorAll("#preview-body .item-chk")].map(c => [c.dataset.id, c]));
  const visibles = new Set(visibleScanItems().map(i => i.id));
  changees.forEach(i => _redessinerLigne(cases.get(i.id)?.closest("tr"), i, visibles.has(i.id)));
  _majCaseDuHaut();
  updateScanSummary();
}

function _redessinerLigne(tr, item, visible) {
  if (!tr) return;
  if (!visible) { tr.remove(); return; }
  const saisie = _saisie(tr);
  if (saisie) {
    saisie.addEventListener("blur", () => _redessinerLigne(tr, item, visible), { once: true });
    return;
  }
  const modele = document.createElement("template");
  modele.innerHTML = _buildRows([item]).trim();
  tr.replaceWith(modele.content.firstElementChild);
}

/** Rendu complet, d'un bloc pour garder le défilement ; attend la fin d'une saisie. */
function _redessiner() {
  const saisie = _saisie(document.getElementById("preview-body"));
  if (saisie) {
    saisie.addEventListener("blur", () => setTimeout(_redessiner, 0), { once: true });
    return;
  }
  renderPreview(scanItems, true);
  updateScanSummary();
}

function _direArret(data) {
  if (data.arret !== "reseau") return false;
  const message = t("scan.echec.reseau", data.unchecked_paths?.length || 0);
  _afficherEchec(message, "adresse");
  showToast(message, "danger", "adresse");
  return true;
}

function _bilanScan(data, analyse, affiche) {
  const skipped = data.skipped || [];
  if (skipped.length) showToast(t("scan.toast.skipped", skipped.length), "warning");

  const invBadge = document.getElementById("inventory-cache-badge");
  if (data.inventory_cached) {
    if (invBadge) {
      invBadge.textContent = t("scan.inventory.cached");
      invBadge.classList.remove("d-none");
      invBadge.title = t("scan.inventory.cached_hint");
    }
  } else {
    if (invBadge) invBadge.classList.add("d-none");
    const invAdded = data.inventory_added ?? 0;
    const invTotal = data.inventory_total ?? 0;
    if (invTotal > 0) {
      showToast(t("jobs.toast.inventory_done", invAdded, invTotal), "info");
    } else if (data.inventory_total != null && invTotal === 0 && invAdded === 0) {
      showToast(t("jobs.toast.inventory_skipped"), "secondary");
    }
  }

  if (affiche) {
    _redessiner();
  } else {
    // Aucune ligne reçue : le dossier n'a rien à proposer
    scanItems = [];
    _dossierTableau = analyse.dossier;
    _filtresAZero();
    renderPreview(scanItems);
    updateScanSummary();
    _showScanActions(true);  // même sans résultat : tout est peut-être dans l'historique
    if (!hideScanHistory) _chargerHistorique();
  }
  // Persist scan cache in per-folder localStorage (24 h TTL) + server
  setScanCacheWithServer(analyse.dossier, scanItems);
  _updateIgnoreDupsBtn();
  if (!affiche) _afficherEchec(t("scan.echec.vide"));
  if (_direArret(data)) return;

  const total   = scanItems.length;
  const pending = visibleScanItems().filter(i => i.status === "pending").length;
  const dups    = scanItems.filter(i => i.status === "duplicate").length;
  const dupAsk  = visibleScanItems().filter(i => i.status === "duplicate_ask").length;
  if (dups)        showToast(t("jobs.toast.scan_done_dups", total, pending, dups), "warning");
  else if (dupAsk) showToast(t("jobs.toast.scan_done_dup_ask", total, pending, dupAsk), "warning");
  else             showToast(t("jobs.toast.scan_done", total, pending), "success");
  _notifierDoublons();
}

function _notifierDoublons() {
  const dupAsk = scanItems.filter(it => it.status === "duplicate_ask");
  if (dupAsk.length > 0) _notify(t("notif.dup.title"), `${dupAsk.length} ${t("notif.dup.body")}`);
}

function _bilanDoublons(data) {
  // Persist updated duplicate results so they survive a page reload
  if (_dossierTableau) setScanCacheWithServer(_dossierTableau, scanItems);
  _redessiner();
  _updateIgnoreDupsBtn();
  if (_direArret(data)) return;
  const dups   = scanItems.filter(i => i.status === "duplicate").length;
  const dupAsk = visibleScanItems().filter(i => i.status === "duplicate_ask").length;
  const nv     = scanItems.filter(i => i.dup_non_verifie).length;
  showToast(
    dups + dupAsk > 0
      ? t("jobs.toast.scan_done_dups", scanItems.length,
          visibleScanItems().filter(i => i.status === "pending").length, dups + dupAsk)
      : nv ? t("jobs.summary_unverified", nv) : t("jobs.toast.recheck_dup_done"),
    dups + dupAsk + nv > 0 ? "warning" : "success"
  );
  _notifierDoublons();
}

function scanFolder()  { _doScan(); }

function rescanFolder() {
  _doScan({ force_inventory: true, include_history: true });
}

// ── Async scan result waiter (Feature 10) ─────────────────────────────────────
const _SCAN_RELEVE_MS  = 3000;
const _SCAN_SILENCE_MS = 300_000;  // abandon après 5 min d'échecs consécutifs

/** Pas de durée limite : tant que le serveur répond « running », on attend.
 *  Une seule demande de statut à la fois ; ``scan_done`` ne fait que l'avancer.
 *  ``surLignes`` reçoit chaque réponse, avec les seules lignes changées depuis la précédente. */
function _waitForScanResult(taskId, surLignes, depuis = 0) {
  return new Promise(resolve => {
    // Le silence se compte depuis le premier échec d'une série : au réveil d'une
    // machine en veille, la dernière réponse est vieille sans que rien n'ait échoué
    let timer = null, enCours = false, rappel = false, premierEchec = 0;
    function finir(resultat) {
      socket.off("scan_done", reveil);
      socket.off("scan_lignes", reveil);
      resolve(resultat);
    }
    async function relever() {
      clearTimeout(timer);
      enCours = true;
      let repondu = false;
      try {
        const r = await fetch(`/api/scan/status/${taskId}?depuis=${depuis}`,
                              { signal: AbortSignal.timeout(_SCAN_SILENCE_MS) });
        const d = await r.json();
        if (d.items) {
          surLignes(d);
          depuis = d.n;
        }
        if (d.status === "done")      return finir(d.result);
        if (d.status === "cancelled") return finir({ __cancelled: true });
        if (d.status === "error")     return finir({ __echec: "erreur", detail: d.error, reglage: d.reglage });
        if (d.status === "not_found") return finir({ __echec: "redemarrage" });
        repondu = d.status === "running";
      } catch { /* serveur occupé ou coupure : on réessaie */ }
      premierEchec = repondu ? 0 : premierEchec || Date.now();
      if (premierEchec && Date.now() - premierEchec > _SCAN_SILENCE_MS) return finir({ __echec: "injoignable" });
      enCours = false;
      timer = setTimeout(relever, rappel ? 0 : _SCAN_RELEVE_MS);
      rappel = false;
    }
    function reveil(ev) {
      if (ev.task_id !== taskId) return;
      if (enCours) rappel = true;
      else relever();
    }
    socket.on("scan_done", reveil);
    socket.on("scan_lignes", reveil);   // le tableau est prêt
    timer = setTimeout(relever, _SCAN_RELEVE_MS);
  });
}

async function recheckTmdb() {
  if (!scanItems.length) return;
  const btn = document.getElementById("btn-recheck-tmdb");
  if (btn) btn.disabled = true;
  _setScanProgress("tmdb", "", { phase: "tmdb", done: 0, total: 0 });
  try {
    const resp = await fetch("/api/scan/tmdb", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: scanItems, force: true }),
    });
    const data = await resp.json();
    _setScanProgress("done", "");
    if (data.error) { showToast(data.error, "danger"); return; }
    const byId = Object.fromEntries((data.items || []).map(i => [i.id, i]));
    // Merge tmdb results back into scanItems.
    // Locked items (user-edited ID): keep their tmdb_id, update title/year/origin from server.
    // Other items: full update from server.
    scanItems = scanItems.map(i => {
      const updated = byId[i.id];
      if (!updated) return i;
      // Propagate season_num from the server when it was just resolved
      // (absolute-episode anime OR text-based "Second Season" detection).
      const absEpFix = updated.season_num != null && !i.season_num
        ? { season_num: updated.season_num,
            ...(i.absolute_episode && updated.episode_num != null
                ? { episode_num: updated.episode_num } : {}) }
        : {};
      if (i.tmdb_id_locked) {
        // Server did an ID lookup for our locked ID — use fresh metadata, keep our ID.
        return {
          ...i,
          tmdb_title:  updated.tmdb_title  || i.tmdb_title  || "",
          tmdb_year:   updated.tmdb_year   || i.tmdb_year   || "",
          tmdb_origin: updated.tmdb_origin || i.tmdb_origin || "",
          ...absEpFix,
        };
      }
      return {
        ...i,
        tmdb_id:     updated.tmdb_id     || 0,
        tmdb_retenu: !!updated.tmdb_retenu,
        tmdb_title:  updated.tmdb_title  || "",
        tmdb_year:   updated.tmdb_year   || i.tmdb_year   || "",
        tmdb_origin: updated.tmdb_origin || i.tmdb_origin || "",
        ...absEpFix,
      };
    });
    if (_currentScanFolder) setScanCache(_currentScanFolder, scanItems);
    renderPreview(scanItems);
    const found = scanItems.filter(i => i.tmdb_id > 0).length;
    showToast(t("jobs.toast.tmdb_done", found, scanItems.length), "success");

    // Phase 4: re-check duplicates using the (possibly updated) TMDB IDs.
    // Non-critical — TMDB metadata was already applied above.
    try {
      const resp2 = await fetch("/api/scan/recheck-tmdb-dup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: scanItems }),
      });
      if (resp2.ok) {
        const d2 = await resp2.json();
        if (!d2.error && Array.isArray(d2.items)) {
          const byId2 = Object.fromEntries(d2.items.map(i => [i.id, i]));
          scanItems = scanItems.map(i => {
            const upd = byId2[i.id];
            if (!upd) return i;
            return {
              ...i,
              status:           upd.status           ?? i.status,
              // Absents de la réponse : le verdict a été retiré
              duplicate:        upd.duplicate,
              duplicate_source: upd.duplicate_source,
              gemini_releases:  upd.gemini_releases,
              tracker_id:       upd.tracker_id,
              tracker_url:      upd.tracker_url,
              dup_non_verifie:  !!upd.dup_non_verifie,
            };
          });
          if (_currentScanFolder) setScanCache(_currentScanFolder, scanItems);
          renderPreview(scanItems);
          updateScanSummary();
        }
      }
    } catch { /* non-bloquant */ }
  } catch {
    _setScanProgress("done", "");
    showToast(t("jobs.toast.tmdb_error"), "danger");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function recheckDuplicates() {
  if (!scanItems.length || _analyse) return;
  const gen = ++_scanGen;
  _boutonsAnalyse(true);
  _setScanProgress("duplicates", "");
  try {
    const resp = await fetch("/api/scan/duplicates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: scanItems }),
    });
    const data = await resp.json();
    if (gen !== _scanGen) {
      // Abandonnée avant de connaître son identifiant : on l'annule maintenant
      if (data.task_id) fetch(`/api/scan/${data.task_id}/cancel`, { method: "POST" }).catch(() => {});
      return;
    }
    if (!data.task_id) {
      _setScanProgress("done", "");
      showToast(data.error || t("jobs.toast.dup_error"), "danger");
      return;
    }
    _afficherEchec("");
    _demarrerSuivi({ taskId: data.task_id, dossier: _dossierTableau, genre: "doublons",
                     affiche: true, depuis: data.n });
    _boutonsAnalyse(true);
    _redessiner();
    await _suivreAnalyse(gen);
  } catch {
    _setScanProgress("done", "");
    showToast(t("jobs.toast.dup_error") || "Erreur réseau lors de la vérification", "danger");
  } finally {
    if (gen === _scanGen) {
      _currentScanTaskId = null;
      _setCancelBtnVisible(false);
      _finSuivi();
    }
  }
}

// ── Preview table ─────────────────────────────────────────────────────────
function _typeLabel(type) {
  return t({
    integrale:  "jobs.type.integrale",
    season:     "jobs.type.season",
    file:       "jobs.type.file",
    unknown:    "jobs.type.unknown",
    collection: "jobs.type.collection",
  }[type] || "jobs.type.unknown");
}

function _fmtGb(n) {
  if (n == null || n === "" || Number.isNaN(Number(n))) return "—";
  return `${Number(n).toFixed(2)} Go`;
}

function _dupMatchLine(label, deltaPct, geminiGb) {
  return `${escHtml(label)} <span class="text-warning">Δ ${deltaPct}%</span>`
    + ` <span class="text-muted">·</span> ${t("jobs.duplicate.gemini_size", _fmtGb(geminiGb))}`;
}

function _dupDeltasHtml(duplicate) {
  if (!duplicate) return "";
  const localLine = duplicate.local_gb != null
    ? `<div class="small font-mono mb-1 text-info">${t("jobs.duplicate.local_size", _fmtGb(duplicate.local_gb))}</div>`
    : "";
  // Le nom de la release en cause est déjà écrit au-dessus
  const _nameLine = name => name && !(duplicate.raison && name === duplicate.name)
    ? `<div class="text-muted lh-1 mb-1" style="font-size:.7rem;max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${escHtml(name)}">${escHtml(name)}</div>`
    : "";

  // Toutes les releases signalées : confirmer l'envoi les laisse passer
  const matches = duplicate.matches;
  if (Array.isArray(matches) && matches.length) {
    const parts = matches.map(m => {
      const label = m.tmdb_id ? `TMDB ${m.tmdb_id}`
        : m.igdb_id ? `IGDB ${m.igdb_id}` : `#${m.tracker_id ?? "?"}`;
      return `<div>${_dupMatchLine(label, m.delta_pct, m.size_gb)}${_nameLine(m.name)}</div>`;
    });
    return localLine + `<div class="small font-mono lh-sm">${parts.join("")}</div>`;
  }
  if (duplicate.delta_pct != null) {
    const id    = duplicate.tmdb_id ? `TMDB ${duplicate.tmdb_id}`
      : duplicate.igdb_id ? `IGDB ${duplicate.igdb_id}` : "";
    const label    = id || duplicate.name || "?";
    const showName = id && duplicate.name ? _nameLine(duplicate.name) : "";
    return localLine
      + `<div class="small font-mono">${_dupMatchLine(label, duplicate.delta_pct, duplicate.size_gb)}${showName}</div>`;
  }
  return localLine;
}

/** Infobulle : la release, pourquoi, puis les tailles et l'écart, une seule fois. */
function _duplicateTitle(d) {
  if (!d) return "";
  const chiffres = [
    d.local_gb != null && t("jobs.duplicate.local_size", _fmtGb(d.local_gb)),
    d.size_gb  != null && t("jobs.duplicate.gemini_size", _fmtGb(d.size_gb)),
    d.delta_pct != null && d.delta_pct < 100 && t("jobs.duplicate.gap", d.delta_pct),
    d.seuil != null && t("jobs.duplicate.threshold", d.seuil),
  ].filter(Boolean).join(" · ");
  return [d.name, _dupRaison(d), chiffres].filter(Boolean).join("\n");
}

/** La raison en clair, pour la ligne et son infobulle. */
function _dupRaison(d) {
  const raison = {
    meme_team:         () => t("jobs.duplicate.reason.same_team"),
    meme_team_version: () => t("jobs.duplicate.reason.same_team_version"),
    meme_team_taille:  () => t("jobs.duplicate.reason.same_team_size"),
    taille:            () => t("jobs.duplicate.reason.size"),
    pack_saison:       () => t("jobs.duplicate.reason.season_pack"),
    pack_incertain:    () => t("jobs.duplicate.reason.uncertain_pack"),
    titre_incertain:   () => t("jobs.duplicate.reason.uncertain_title"),
    pack_partiel:      () => t("jobs.duplicate.reason.partial_pack"),
    categorie:         () => t("jobs.duplicate.reason.category"),
    meme_fichier:      () => t("jobs.duplicate.reason.same_file"),
    meme_nom:          () => t("jobs.duplicate.reason.same_name"),
    version:           () => t("jobs.duplicate.reason.version"),
    info_manquante:    () => t("jobs.duplicate.reason.missing"),
    collection:        () => t("jobs.duplicate.reason.collection", d.trouves, d.total),
  }[d?.raison];
  return [
    d?.par === "tmdb" && t("jobs.duplicate.same_tmdb"),
    raison && raison(),
    d?.mienne && t("jobs.duplicate.mine"),
  ].filter(Boolean).join(" · ");
}

/** Pourquoi la ligne est un doublon (ou ignorée), et la release Gemini en cause. */
function _dupCauseHtml(item) {
  const d = item.duplicate;
  if (!d?.raison || !["duplicate", "duplicate_ask", "skip"].includes(item.status)) return "";
  const nom = escHtml(d.name || "");
  const release = d.url
    ? `<a href="${escHtml(d.url)}" target="_blank" rel="noopener">${nom}</a>` : nom;
  return `<div class="small mt-1" style="max-width:300px">${escHtml(_dupRaison(d))}`
    + `<div class="font-mono text-break" style="font-size:.7rem">${release}</div></div>`;
}

// ── Gemini releases column ────────────────────────────────────────────────────

/** Compact label for a resolution string from guessit (e.g. "1080p" → "1080p", "4K" → "4K"). */
function _resLabel(res) {
  if (!res) return "";
  // Normalize common guessit output: "2160p" → "4K", keep others as-is
  if (res === "2160p" || res === "4K UHD") return "4K";
  return res;
}

/** Compact label for a source string from guessit. */
function _srcLabel(src) {
  if (!src) return "";
  const map = {
    "Blu-ray": "BluRay", "BluRay": "BluRay",
    "WEB-DL": "WEB-DL", "WEBRip": "WEBRip", "WEB": "WEB",
    "HDTV": "HDTV", "DVD": "DVD", "UHD Blu-ray": "UHD BluRay",
  };
  return map[src] || src;
}

/** Compact label for a video_codec string from guessit. */
function _codecLabel(codec) {
  if (!codec) return "";
  const map = {
    "H.264": "H264", "H.265": "H265",
    "x264": "x264", "x265": "x265",
    "Xvid": "Xvid", "HEVC": "H265",
    "AVC": "H264", "VP9": "VP9",
  };
  return map[codec] || codec;
}

/**
 * Build HTML for the Gemini releases column.
 *
 * For each release in item.gemini_releases, shows a badge with resolution + tag.
 * Highlights in danger when BOTH the item's tag AND resolution match the release
 * (indicating the same group released the same quality — likely an exact duplicate).
 * Warning colour when only resolution matches.
 */
function _geminiReleasesHtml(item) {
  const releases = item.gemini_releases;
  if (!Array.isArray(releases) || !releases.length) {
    return item.tmdb_id ? '<span class="text-muted small">—</span>' : '';
  }
  const itemTag = (item.tag || "").toUpperCase();
  const itemRes = (item.resolution || "").toLowerCase();
  const itemEp  = item.episode_num != null ? Number(item.episode_num) : null;
  const itemSn  = item.season_num  != null ? Number(item.season_num)  : null;

  // Keep only releases that match the local episode, season and resolution.
  // Releases that lack a parseable episode/season/resolution when the local
  // item has one are excluded — they cannot be confirmed as the same content.
  const filtered = releases.filter(r => {
    // Season-pack guard: local is a pack (season known, no episode) but
    // tracker release is an individual episode → cannot be the same content.
    if (itemEp === null && itemSn !== null && r.episode != null) return false;
    if (itemEp !== null) {
      const rEp = r.episode != null ? Number(r.episode) : null;
      if (rEp === null || rEp !== itemEp) return false;
    }
    if (itemSn !== null) {
      const rSn = r.season != null ? Number(r.season) : null;
      if (rSn === null || rSn !== itemSn) return false;
    }
    if (itemRes) {
      const rRes = (r.resolution || "").toLowerCase();
      if (!rRes || rRes !== itemRes) return false;
    }
    return true;
  });

  if (!filtered.length) {
    return item.tmdb_id ? '<span class="text-muted small">—</span>' : '';
  }

  return filtered.slice(0, 6).map(r => {
    const rTag = (r.tag || "").toUpperCase();
    const rRes = (r.resolution || "").toLowerCase();
    const tagMatch = itemTag && rTag && rTag === itemTag;
    const resMatch = itemRes && rRes && rRes === itemRes;
    let cls;
    if (tagMatch && resMatch) {
      cls = "bg-danger";
    } else if (resMatch) {
      cls = "bg-warning text-dark";
    } else if (tagMatch) {
      cls = "bg-info text-dark";
    } else {
      cls = "bg-secondary bg-opacity-50";
    }
    const parts = [_resLabel(r.resolution), r.tag].filter(Boolean);
    const label = parts.length ? escHtml(parts.join("·")) : "?";
    return `<span class="badge ${cls} me-1 mb-1 font-mono" style="font-size:.65rem"
                  title="${escHtml(r.name)}">${label}</span>`;
  }).join("") + (filtered.length > 6
    ? `<span class="text-muted small">+${filtered.length - 6}</span>` : "");
}

// Current text filter (lowercase) applied on top of checkbox filters
let _scanFilterText = "";

// Current folder — set when a scan starts; used for per-folder filter prefs (#14)
let _currentScanFolder = "";

function filterScanPreview(value) {
  _scanFilterText = (value || "").toLowerCase().trim();
  renderPreview(scanItems);
  updateScanSummary();
}

function visibleScanItems() {
  let items = hideScanHistory ? scanItems.filter(i => i.status !== "history") : scanItems;
  if (hideDuplicateZero) {
    items = items.filter(i => {
      if (i.status !== "duplicate") return true;
      const delta = i.duplicate?.delta_pct ?? i.duplicate?.deltas_by_id?.[0]?.delta_pct;
      return delta == null || delta > 0;
    });
  }
  if (hideSkipped) {
    items = items.filter(i => i.status !== "skip");
  }
  if (_scanFilterText) {
    items = items.filter(i =>
      (i.name  || "").toLowerCase().includes(_scanFilterText) ||
      (i.tag   || "").toLowerCase().includes(_scanFilterText) ||
      (i.type  || "").toLowerCase().includes(_scanFilterText)
    );
  }
  return items;
}

// ── Per-folder filter preferences (#14) ──────────────────────────────────────
const _FILTER_PREFS_GLOBAL_KEY = "u3d-scan-filter-prefs";

function _filterPrefsKey(folder) {
  try {
    return folder
      ? "u3d-scan-filter-prefs-" + btoa(encodeURIComponent(folder))
      : _FILTER_PREFS_GLOBAL_KEY;
  } catch { return _FILTER_PREFS_GLOBAL_KEY; }
}

function _saveFilterPrefs() {
  try {
    const data = JSON.stringify({ hideDuplicateZero, hideSkipped });
    localStorage.setItem(_filterPrefsKey(_currentScanFolder), data);
    // Also update global fallback
    localStorage.setItem(_FILTER_PREFS_GLOBAL_KEY, data);
  } catch {}
}

function _restoreFilterPrefs() {
  try {
    // Try folder-specific key first, fall back to global
    const raw = localStorage.getItem(_filterPrefsKey(_currentScanFolder))
              || localStorage.getItem(_FILTER_PREFS_GLOBAL_KEY);
    if (!raw) return;
    const p = JSON.parse(raw);
    if (p.hideDuplicateZero != null) {
      hideDuplicateZero = !!p.hideDuplicateZero;
      const el = document.getElementById("chk-hide-zero-dup");
      if (el) el.checked = hideDuplicateZero;
    }
    if (p.hideSkipped != null) {
      hideSkipped = !!p.hideSkipped;
      const el = document.getElementById("chk-hide-skipped");
      if (el) el.checked = hideSkipped;
    }
  } catch {}
}

function toggleHideZeroDup(chk) {
  hideDuplicateZero = chk.checked;
  _saveFilterPrefs();
  renderPreview(scanItems);
  updateScanSummary();
}

function toggleHideSkipped(chk) {
  hideSkipped = chk.checked;
  _saveFilterPrefs();
  renderPreview(scanItems);
  updateScanSummary();
}

function updateScanSummary() {
  const el       = document.getElementById("scan-summary");
  const btnStart = document.getElementById("btn-start");
  if (!el) return;
  if (!scanItems.length) {
    el.textContent = "";
    if (btnStart) btnStart.disabled = true;
    return;
  }
  const visible = visibleScanItems();
  const pending = visible.filter(i => i.status === "pending" && _prenable(i)).length;
  const envois  = visible.map(i => _envoiDe(i)?.etat);
  const enCours = envois.filter(e => e === "cours").length;
  const partis  = envois.filter(e => e === "parti").length;
  const histN   = scanItems.filter(i => i.status === "history").length;
  const invN    = scanItems.filter(i => i.status === "inventory").length;
  let text = t("jobs.summary", pending, visible.length - pending - enCours - partis, visible.length);
  if (enCours) text += ` · ${t("jobs.summary_sending", enCours)}`;
  if (partis)  text += ` · ${t("jobs.summary_sent", partis)}`;
  if (hideScanHistory && histN > 0) {
    text += ` · ${t("jobs.summary_history_hidden", histN)}`;
  }
  if (invN > 0) {
    text += ` · ${t("jobs.summary_inventory", invN)}`;
  }
  const nvN = visible.filter(i => i.dup_non_verifie && _prenable(i)).length;
  if (nvN > 0) {
    text += ` · ${t("jobs.summary_unverified", nvN)}`;
  }
  el.textContent = text;
  if (btnStart) btnStart.disabled = !visible.some(_prenable);
}

function toggleScanHistory(chk) {
  hideScanHistory = !chk.checked;
  renderPreview(scanItems);
  updateScanSummary();
  if (chk.checked) _chargerHistorique(true);
}

/** Une analyse normale laisse l'historique de côté : on le demande à part, sans rien
 *  refaire sur le tracker. ``dire`` : signaler qu'il n'y a rien. */
async function _chargerHistorique(dire = false) {
  const dossier = _currentScanFolder;
  let anciens;
  try {
    const r = await fetch("/api/scan/history?folder=" + encodeURIComponent(dossier));
    if (!r.ok) throw new Error("HTTP " + r.status);
    anciens = (await r.json()).items || [];
  } catch {
    showToast(t("jobs.toast.history_failed"), "danger");
    return;
  }
  // Entre-temps : case décochée ou autre dossier
  if (hideScanHistory || dossier !== _currentScanFolder) return;
  const connus = new Set(scanItems.map(i => i.path));
  anciens = anciens.filter(i => !connus.has(i.path));
  if (!anciens.length) {
    if (dire && !scanItems.some(i => i.status === "history")) showToast(t("jobs.toast.history_empty"), "info");
    return;
  }
  if (!scanItems.length) _afficherEchec("");
  scanItems = scanItems.concat(anciens);
  renderPreview(scanItems);
  updateScanSummary();
}

const _LAZY_CHUNK = 60;   // rows per animation frame (#12)
let   _lazyTimer  = null; // handle for any in-progress lazy render

function _cancelLazy() {
  if (_lazyTimer != null) { cancelAnimationFrame(_lazyTimer); _lazyTimer = null; }
}

function renderPreview(items, complet = false) {
  _cancelLazy();
  _retenirChoix();
  const body    = document.getElementById("preview-body");
  const preview = document.getElementById("scan-preview");
  if (!body || !preview) return;

  if (!items.length) {
    body.innerHTML = "";
    preview.classList.add("d-none");
    return;
  }

  const rows = _trier(visibleScanItems());   // toute la liste, avant de la découper
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="11" class="text-center text-muted py-3">${
      escHtml(t("jobs.preview_empty_visible"))
    }</td></tr>`;
    preview.classList.remove("d-none");
    _majCaseDuHaut();
    return;
  }

  // ── Lazy-load: render the first chunk immediately, rest via rAF (#12) ──────
  if (rows.length > _LAZY_CHUNK && !complet) {
    body.innerHTML = _buildRows(rows.slice(0, _LAZY_CHUNK));
    preview.classList.remove("d-none");
    _majCaseDuHaut();
    let offset = _LAZY_CHUNK;
    const renderChunk = () => {
      if (offset >= rows.length) { _lazyTimer = null; return; }
      body.insertAdjacentHTML("beforeend", _buildRows(rows.slice(offset, offset + _LAZY_CHUNK)));
      offset += _LAZY_CHUNK;
      _majCaseDuHaut();
      _lazyTimer = requestAnimationFrame(renderChunk);
    };
    _lazyTimer = requestAnimationFrame(renderChunk);
    return;
  }

  body.innerHTML = _buildRows(rows);
  preview.classList.remove("d-none");
  _majCaseDuHaut();
}

function _trier(rows) {
  if (!_scanSortCol) return rows;
  return [...rows].sort((a, b) => {
    let va = a[_scanSortCol] ?? "";
    let vb = b[_scanSortCol] ?? "";
    if (typeof va === "number" && typeof vb === "number") {
      return _scanSortAsc ? va - vb : vb - va;
    }
    va = String(va).toLowerCase(); vb = String(vb).toLowerCase();
    return _scanSortAsc ? va.localeCompare(vb) : vb.localeCompare(va);
  });
}

/** Collection dont des films sont déjà partis : combien il en reste. */
function _filmsRestantsHtml(item) {
  const partis = item.films_partis?.length;
  if (!partis || !item.files?.length) return "";
  const noms = item.files.map(f => f.split("/").pop()).join(", ");
  return ` <span class="badge bg-info text-dark" title="${escHtml(noms)}">${
    escHtml(t("jobs.films_restants", item.files.length, item.files.length + partis))}</span>`;
}

/** Release ou collection que l'envoi automatique retient : pourquoi, et pour quels films. */
function _collectionRetenueHtml(item) {
  const attente = item.status === "pending" && autoCollections[item.path];
  if (attente?.raison) {
    const aide = attente.raison.startsWith("saison_") ? "jobs.auto.saison_hint" : "jobs.auto.attente_hint";
    return ` <span class="badge bg-info text-dark text-wrap text-start" title="${escHtml(t(aide))}">${escHtml(t(`jobs.auto.${attente.raison}`, attente.n, attente.sur))}</span>`;
  }
  // Les films partis depuis (envoyés depuis la page) ne comptent plus
  const films = attente ? (attente.films || []).filter(f => item.files?.includes(f)) : [];
  if (!films.length) return "";
  const noms = films.map(f => f.split("/").pop()).join(", ");
  const texte = attente.panne ? t("jobs.collection.tmdb_panne")
                              : t("jobs.collection.a_confirmer", films.length);
  return ` <span class="badge bg-warning text-dark text-wrap text-start" title="${escHtml(noms)}">${escHtml(texte)}</span>`;
}

function _buildRows(rows) {
  return rows.map(item => {
    const isSerieEp = (item.type === "file" || item.type === "season") && (
      item.episode_num != null || /\bS\d{1,2}E\d{1,2}\b/i.test(item.name)
    );
    const typeLabel = isSerieEp ? t("jobs.type.episode") : _typeLabel(item.type);
    const typeCls   = isSerieEp ? "bg-success" : ({
      integrale:  "bg-info text-dark",
      season:     "bg-success",
      file:       "bg-warning text-dark",
      unknown:    "bg-secondary",
      collection: "bg-primary",
    }[item.type] || "bg-secondary");
    const tagBadge  = item.tag
      ? `<span class="badge font-mono ${item.tag_valid ? "bg-success" : "bg-warning text-dark"}">${escHtml(item.tag)}</span>`
      : `<span class="text-muted">—</span>`;
    const envoi = _envoiDe(item);
    const statusBadge  = envoi && envoi.etat !== "retour" ? _envoiHtml(envoi)
      : item.status === "pending"
      ? `<span class="badge bg-primary">${t("jobs.badge.to_upload")}</span>`
      : item.status === "duplicate"
      ? `<span class="badge bg-danger">${t("jobs.badge.duplicate")}</span>`
      : item.status === "duplicate_ask"
      ? `<span class="badge bg-warning text-dark">${t("jobs.badge.duplicate_ask")}</span>`
      : item.status === "inventory"
      ? (() => {
          let _h = `<span class="badge bg-success">${t("jobs.badge.inventory")}</span>`;
          if (item.tracker_url)
            _h += ` <a href="${escHtml(item.tracker_url)}" target="_blank" rel="noopener"
                        class="btn btn-sm btn-outline-success py-0 px-1 ms-1"
                        title="${escHtml(t("jobs.inv.open_tracker"))}"><i class="bi bi-box-arrow-up-right"></i></a>`;
          if (item.job_id)
            _h += ` <a href="/history?search=${encodeURIComponent(item.name)}" target="_blank"
                        class="btn btn-sm btn-outline-secondary py-0 px-1 ms-1"
                        title="${escHtml(t("jobs.inv.open_history"))}"><i class="bi bi-clock-history"></i></a>`;
          return _h;
        })()
      : item.status === "history"
      ? `<span class="badge bg-secondary">${t("jobs.badge.history")}</span>`
      : `<span class="badge bg-secondary">${t("jobs.badge.ignored")}</span>`;
    const dupDeltas = (item.status === "duplicate" || item.status === "duplicate_ask")
      ? _dupDeltasHtml(item.duplicate) : "";
    // "duplicate" reste sélectionnable (non coché) pour permettre de forcer l'upload
    // en cas de faux positif — confirmation demandée dans startJobs().
    const selectable = _prenable(item);
    const disabled   = selectable ? "" : "disabled";
    // tag_valid===false → item sélectionnable mais NON coché par défaut (avertissement tag)
    // non vérifié → jamais coché d'office
    const parDefaut  = item.status === "pending" && item.tag_valid !== false && !item.dup_non_verifie;
    const checked    = selectable && (_choixPour(item) ?? parDefaut) ? "checked" : "";
    const nvBadge    = item.dup_non_verifie && selectable
      ? ` <span class="badge bg-dark border border-warning text-warning" title="${escHtml(t("jobs.badge.unverified_hint"))}">${t(_analyse?.affiche ? "jobs.badge.to_check" : "jobs.badge.unverified")}</span>`
      : "";
    const rowCls     = (item.status === "duplicate_ask" || item.status === "duplicate") ? "" : (selectable ? "" : "opacity-50");
    const dup        = item.duplicate;
    const dupHint    = (item.status === "duplicate" || item.status === "duplicate_ask") && dup
      ? ` title="${escHtml(_duplicateTitle(dup))}"` : "";
    const parFilm   = item.type === "collection";   // un numéro par film, aucun pour le dossier
    const tmdbVal   = item.tmdb_id ? String(item.tmdb_id) : "";
    const tmdbTitle = item.tmdb_title ? ` title="${escHtml(item.tmdb_title)}"` : "";

    // Media info columns
    const resBadge  = item.resolution
      ? `<span class="badge bg-dark border font-mono" style="font-size:.65rem">${escHtml(_resLabel(item.resolution))}</span>`
      : `<span class="text-muted small">—</span>`;
    const srcBadge  = item.source_type
      ? `<span class="badge bg-dark border font-mono" style="font-size:.65rem">${escHtml(_srcLabel(item.source_type))}</span>`
      : `<span class="text-muted small">—</span>`;
    const codecBadge = item.encoding
      ? `<span class="badge bg-dark border font-mono" style="font-size:.65rem">${escHtml(_codecLabel(item.encoding))}</span>`
      : `<span class="text-muted small">—</span>`;
    const geminiReleases = _geminiReleasesHtml(item);
    const sizeGb = item.size_gb;
    const sizeHtml = sizeGb > 0
      ? `<td class="small text-muted font-mono">${sizeGb < 1 ? (sizeGb * 1024).toFixed(0) + " Mo" : sizeGb.toFixed(2) + " Go"}</td>`
      : `<td class="text-muted small">—</td>`;

    return `<tr class="${rowCls}"${dupHint}>
      <td><input type="checkbox" class="item-chk scan-checkbox" data-id="${escHtml(item.id)}" data-item-id="${escHtml(item.id)}"
                 data-status="${escHtml(item.status)}"
                 ${item.dup_non_verifie ? "data-non-verifie" : ""} ${checked} ${disabled}></td>
      <td class="font-mono small" style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
          title="${escHtml(item.name)}">${escHtml(item.name)}</td>
      <td>${item.type === "unknown"
        ? `<select class="form-select form-select-sm font-mono p-0 px-1" style="width:7.5rem;font-size:.75rem"
                   data-item-id="${escHtml(item.id)}"
                   onchange="_scanTypeChanged(this.dataset.itemId, this.value)">
             <option value="unknown" selected>${t("jobs.type.unknown")}</option>
             <option value="file">${t("jobs.type.file")}</option>
             <option value="season">${t("jobs.type.season")}</option>
             <option value="integrale">${t("jobs.type.integrale")}</option>
             <option value="collection">${t("jobs.type.collection")}</option>
           </select>`
        : `<span class="badge ${typeCls}">${typeLabel}</span>`
      }</td>
      <td>${tagBadge}</td>
      <td class="text-center small font-mono">${item.season_num  != null ? item.season_num  : '<span class="text-muted">—</span>'}</td>
      <td class="text-center small font-mono">${item.episode_num != null ? item.episode_num : '<span class="text-muted">—</span>'}</td>
      <td class="text-center small font-mono">${item.tmdb_year   && !parFilm ? escHtml(String(item.tmdb_year)) : '<span class="text-muted">—</span>'}</td>
      <td class="text-center small font-mono">${item.tmdb_origin && !parFilm ? escHtml(item.tmdb_origin) : '<span class="text-muted">—</span>'}</td>
      <td>
        ${parFilm ? `<span class="text-muted small">${escHtml(t("jobs.tmdb_par_film"))}</span>` : `<input type="number" min="0" step="1"
               class="form-control form-control-sm font-mono p-0 px-1 tmdb-id-input"
               style="width:6.5rem"
               value="${escHtml(tmdbVal)}"
               placeholder="TMDB ID"${tmdbTitle}
               data-item-id="${escHtml(item.id)}"
               onchange="_scanTmdbChanged(this.dataset.itemId, this.value)">`}
        ${item.tmdb_retenu && item.tmdb_id && !parFilm
          ? `<div class="small text-info tmdb-retenu" title="${escHtml(t("jobs.tmdb.retenu_hint"))}"><i class="bi bi-bookmark-check me-1"></i>${escHtml(t("jobs.tmdb.retenu"))}</div>` : ""}
      </td>
      <td class="text-center">${(() => {
        if (!item.tmdb_id || parFilm) return '<span class="text-muted">—</span>';
        return `<button type="button"
                        class="btn btn-sm btn-outline-info py-0 px-1" style="font-size:.7rem"
                        title="Voir sur TMDB"
                        onclick="_openTmdbPage('${escHtml(item.id)}')">
                  <i class="bi bi-image"></i></button>`;
      })()}</td>
      <td>${resBadge}</td>
      <td>${srcBadge}</td>
      <td>${codecBadge}</td>
      <td style="max-width:12rem">${geminiReleases}</td>
      ${sizeHtml}
      <td>${statusBadge}${envoi?.etat === "retour" ? _envoiHtml(envoi) : ""}${_filmsRestantsHtml(item)}${_collectionRetenueHtml(item)}${nvBadge}${_dupCauseHtml(item)}${dupDeltas}</td>
    </tr>`;
  }).join("");
}

function toggleAll(master) {
  const coche = master.checked;
  // Doublons confirmés et non vérifiés : jamais cochés en masse, case par case uniquement.
  // Tout décocher les décoche aussi. Le choix vaut pour les lignes pas encore affichées.
  visibleScanItems().forEach(i => {
    if (_prenable(i) && !(coche && (i.status === "duplicate" || i.dup_non_verifie))) {
      _choix.set(i.id, { status: i.status, nv: !!i.dup_non_verifie, coche });
    }
  });
  _cases().forEach(c => {
    if (!(coche && _horsMasse(c))) c.checked = coche;
  });
  _majCaseDuHaut();
  _memoriserSuivi();
}

// ── Choix de l'utilisateur, gardés quand le tableau est redessiné ───────────
const _SELECTIONNABLES = new Set(["pending", "duplicate_ask", "duplicate"]);
const _choix = new Map();  // id → { status, nv, coche }

/** Choix fait par l'utilisateur, ou undefined. Il ne vaut plus si le statut a changé ;
 *  un « coché » tombe aussi quand la marque « non vérifié » change. */
function _choixPour(item) {
  const c = _choix.get(item.id);
  return c && c.status === item.status && (!c.coche || c.nv === !!item.dup_non_verifie)
    ? c.coche : undefined;
}

/** Ligne qu'aucune sélection en masse ne coche. */
function _horsMasse(c) {
  return c.dataset.status === "duplicate" || c.hasAttribute("data-non-verifie");
}

function _cases() {
  return [...document.querySelectorAll("#preview-body .item-chk:not([disabled])")];
}

/** Retient une case qui n'est plus telle qu'elle a été dessinée : une case laissée
 *  comme le tableau l'a mise n'est pas un choix. */
function _retenir(c) {
  _choix.set(c.dataset.id, { status: c.dataset.status, nv: c.hasAttribute("data-non-verifie"), coche: c.checked });
  c.defaultChecked = c.checked;
}

function _retenirChoix() {
  _cases().filter(c => c.checked !== c.defaultChecked).forEach(_retenir);
}

/** Cochée si tout ce qu'elle peut cocher l'est, partielle si une partie seulement. */
function _majCaseDuHaut() {
  const haut = document.getElementById("chk-all");
  if (!haut) return;
  const cases = _cases();
  const enMasse = cases.filter(c => !_horsMasse(c));
  haut.checked = enMasse.length > 0 && enMasse.every(c => c.checked);
  haut.indeterminate = !haut.checked && cases.some(c => c.checked);
  haut.disabled = !cases.length;
}

document.addEventListener("change", ev => {
  if (!ev.target.classList?.contains("item-chk")) return;
  _retenir(ev.target);
  _majCaseDuHaut();
  _memoriserSuivi();
});

/** Update scanItems when user edits a TMDB ID cell manually. */
function _scanTmdbChanged(itemId, rawValue) {
  const item = scanItems.find(i => i.id === itemId);
  if (!item) return;
  const n = parseInt(rawValue, 10);
  const ancien = item.tmdb_id;
  item.tmdb_id     = (Number.isFinite(n) && n > 0) ? n : 0;
  item.tmdb_title  = ""; // clear old title on manual override
  item.tmdb_id_locked = item.tmdb_id > 0; // protect from recheckTmdb overwrite
  item.tmdb_modifie = true;              // la vérification en cours ne l'écrase pas
  item.tmdb_saisi  = item.tmdb_id;       // donné à la main : retenu pour ce titre une fois accepté
  item.tmdb_retenu = false;
  // Jugée sur l'ancien numéro : la ligne est libérée, à revérifier (bouton TMDB)
  if (item.duplicate?.par === "tmdb" && item.tmdb_id !== ancien
      && ["duplicate", "duplicate_ask", "skip", "inventory"].includes(item.status)) {
    item.status = "pending";
    item.dup_non_verifie = true;
    ["duplicate", "duplicate_source", "tracker_id", "tracker_url", "gemini_releases"].forEach(k => delete item[k]);
    renderPreview(scanItems);
    updateScanSummary();
  }
  // Persist in scan cache so the edit survives a re-render
  if (_currentScanFolder) setScanCache(_currentScanFolder, scanItems);
  _memoriserSuivi();
}

/** Update scanItems when user manually overrides the type of an unknown item. */
async function _scanTypeChanged(itemId, newType) {
  const item = scanItems.find(i => i.id === itemId);
  if (!item || newType === "unknown") return;
  item.type    = newType;
  item.type_choisi = true;
  item.status  = "pending";
  item.tag_valid = true;
  item.dup_non_verifie = true;  // aucun doublon n'a été cherché
  renderPreview(scanItems);
  updateScanSummary();
  _memoriserSuivi();
  try {
    if ((await (await fetch("/api/scan/doublons")).json()).coupes) {
      delete item.dup_non_verifie;
      renderPreview(scanItems);
      updateScanSummary();
    }
  } catch { /* dans le doute, la marque reste */ }
  if (_currentScanFolder) setScanCache(_currentScanFolder, scanItems);
}

/** Open the TMDB page for the current (possibly unsaved) ID in the row's input. */
function _openTmdbPage(itemId) {
  // Read the live input value — may differ from item.tmdb_id if onchange hasn't fired yet
  const input = document.querySelector(`.tmdb-id-input[data-item-id="${CSS.escape(itemId)}"]`);
  const rawId = input ? input.value.trim() : "";
  const id    = parseInt(rawId, 10);
  if (!Number.isFinite(id) || id <= 0) return;
  const item = scanItems.find(i => i.id === itemId);
  if (!item) return;
  // Commit the value to scanItems immediately (in case onchange hasn't fired).
  // Regarder la fiche d'un numéro trouvé tout seul n'en fait pas un numéro saisi
  if (id !== (item.tmdb_id || 0)) _scanTmdbChanged(itemId, rawId);
  const isTv = item.type === "integrale" || item.type === "season"
    || (item.type === "file" && /\bS\d{1,2}E\d{1,2}\b/i.test(item.name));
  window.open(`https://www.themoviedb.org/${isTv ? "tv" : "movie"}/${id}`, "_blank", "noopener");
}

// ── Ignore duplicates button ──────────────────────────────────────────────────

/** Show/hide the "Ignorer les doublons" button depending on whether there are any dup items. */
function _updateIgnoreDupsBtn() {
  const btn = document.getElementById("btn-ignore-dups");
  if (!btn) return;
  const hasDups = scanItems.some(i => i.status === "duplicate" || i.status === "duplicate_ask");
  btn.classList.toggle("d-none", !hasDups);
}

// ── Smart selection (Feature 2) ───────────────────────────────────────────────

function _updateStartBtn() {
  // Trigger updateScanSummary which also updates btn-start
  updateScanSummary();
  _majCaseDuHaut();
}

/** Sélection en masse, notée dans _choix comme toggleAll : elle vaut aussi pour les
 *  lignes pas encore affichées ou pas encore vérifiées. ``voulu(item)`` rend true,
 *  false, null (sans choix) ou undefined (ne pas toucher). */
function _selectionner(voulu) {
  _retenirChoix();
  const lignes = new Map();
  visibleScanItems().forEach(i => {
    if (!_prenable(i)) return;
    lignes.set(i.id, i);
    const coche = voulu(i);
    if (coche === null) _choix.delete(i.id);
    else if (coche !== undefined) _choix.set(i.id, { status: i.status, nv: !!i.dup_non_verifie, coche });
  });
  _cases().forEach(c => {
    const item = lignes.get(c.dataset.id);
    if (item) c.checked = c.defaultChecked = _choixPour(item) === true;
  });
  _updateStartBtn();
  _memoriserSuivi();
}

// Une ligne non vérifiée n'est jamais cochée en masse ; retenue par la sélection,
// elle reste sans choix et se cochera une fois vérifiée
function _selectByStatus(status) {
  _selectionner(i => i.status !== status ? false : i.dup_non_verifie ? null : true);
}

function _selectByType(type) {
  _selectionner(i => i.type !== type || i.status === "duplicate" ? false : i.dup_non_verifie ? null : true);
}

function _invertSelection() {
  _selectionner(i => {
    if (i.status === "duplicate") return undefined;
    const choix = _choixPour(i);
    const coche = choix ?? (i.status === "pending" && i.tag_valid !== false);
    if (!i.dup_non_verifie) return !coche;
    if (choix === true) return undefined;   // cochée à la main
    return coche ? false : null;
  });
}

/** Save all checked scan items to history without launching any upload. */
async function ignoreSelectedReleases() {
  const selected = scanItems.filter(i => {
    if (["history", "skip"].includes(i.status)) return false;
    const cb = document.querySelector(`.scan-checkbox[data-item-id="${CSS.escape(i.id)}"]`);
    return cb && cb.checked;
  });
  if (!selected.length) {
    showToast(t("jobs.toast.no_selected"), "warning");
    return;
  }
  if (!confirm(t("jobs.confirm.ignore_selected", selected.length))) return;

  const btn = document.getElementById("btn-ignore-selected");
  if (btn) btn.disabled = true;
  try {
    await fetch("/api/jobs/ignore-selected", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: selected }),
    });
  } catch { /* ignore network errors */ }
  finally {
    if (btn) btn.disabled = false;
  }
  const ids = new Set(selected.map(i => i.id));
  _oublierLignes([...ids]);
  scanItems = scanItems.filter(i => !ids.has(i.id));
  if (_currentScanFolder) setScanCacheWithServer(_currentScanFolder, scanItems);
  renderPreview(scanItems);
  updateScanSummary();
  _updateIgnoreDupsBtn();
  _showScanActions(scanItems.length > 0);
  showToast(t("jobs.toast.ignore_selected", selected.length), "secondary");
}

/** Save all duplicate / duplicate_ask items to history without launching any upload. */
async function ignoreAllDuplicates() {
  const dups = scanItems.filter(i => ["duplicate", "duplicate_ask"].includes(i.status) && _prenable(i));
  if (!dups.length) return;
  if (!confirm(t("jobs.confirm.ignore_all_dups", dups.length))) return;

  // Disable the button for the duration of the fetch to prevent double-clicks
  const btn = document.getElementById("btn-ignore-dups");
  if (btn) btn.disabled = true;
  try {
    await fetch("/api/jobs/skip-duplicates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: dups }),
    });
  } catch { /* ignore network errors — items are removed from local list either way */ }
  finally {
    if (btn) btn.disabled = false;
  }
  // Remove them from the local list and refresh
  _oublierLignes(dups.map(i => i.id));
  scanItems = scanItems.filter(i => !dups.includes(i));
  if (_currentScanFolder) setScanCacheWithServer(_currentScanFolder, scanItems);
  renderPreview(scanItems);
  updateScanSummary();
  _updateIgnoreDupsBtn();
  _showScanActions(scanItems.length > 0);
  showToast(t("jobs.toast.dup_ask_ignored", dups.length), "secondary");
}
