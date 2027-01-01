/* ── Settings page ──────────────────────────────────────────────────────── */
"use strict";

let validTags = [];
let teamTags  = [];
// Tant que la page n'est pas remplie, l'enregistrer remettrait tout aux défauts
let _reglagesCharges = false;
// Clés et mots de passe : le serveur dit seulement s'ils sont enregistrés
const _secrets = {};   // chemin → { enregistre, mode: "ferme"|"saisie"|"efface", saisi }

// ── Load ─────────────────────────────────────────────────────────────────
async function loadSettings() {
  let data;
  try {
    const r = await fetch("/api/settings");
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
  } catch { showToast(t("settings.toast.save_error"), "danger"); return; }

  const web = data.web       || {};
  const u3d = data.unit3dbot || {};

  // Scan rules
  setVal("src-source_folder",       web.source_folder || "");
  setChk("src-confirm_mode",        !!web.confirm_mode);
  setChk("src-recursive_scan",      !!web.recursive_scan);
  setChk("src-envoi_episode_1",     web.envoi_episode_1 !== false);
  setVal("src-duplicate_ask_pct",        web.duplicate_ask_pct ?? 0);
  setVal("src-duplicate_cache_ttl_sec",  web.duplicate_cache_ttl_sec ?? 0);
  setVal("src-max_concurrent_jobs",      web.max_concurrent_jobs ?? 1);
  setChk("src-auto_retry_on_error",      !!web.auto_retry_on_error);
  setVal("src-auto_retry_max",           web.auto_retry_max ?? 1);
  setVal("src-job_timeout_minutes",      web.job_timeout_minutes ?? 0);
  setVal("src-log_retention_days",       web.log_retention_days ?? 30);
  setVal("src-webhook_format",           web.webhook_format || "raw");
  setVal("sec-session-timeout",          web.session_timeout_minutes ?? 0);
  const ri = (web.rules || {}).integrale          || {};
  const rs = (web.rules || {}).complete_or_season || {};
  setChk("rule-integrale-enabled",   ri.enabled            !== false);
  setChk("rule-integrale-seasons",   ri.upload_seasons     !== false);
  setChk("rule-season-enabled",      rs.enabled            !== false);
  setChk("rule-season-require-tag",  rs.require_valid_tag  !== false);
  const rc = (web.rules || {}).collection || {};
  setChk("rule-collection-enabled",     rc.enabled      !== false);
  setChk("rule-collection-require-tag", !!rc.require_valid_tag);
  setVal("rule-collection-tags",        (rc.collection_tags || []).join(", "));

  // Source folder bookmarks
  _renderSettingsBookmarks(web.source_folder_bookmarks || []);

  // Filter tags
  validTags = data.valid_tags || [];
  renderTags();

  // Team tags from UPLOADER_TAG
  teamTags = u3d?.UPLOADER_TAG?.TAGS_TEAM || [];
  renderTeamTags();

  // All [data-path] fields
  document.querySelectorAll("[data-path]").forEach(el => {
    const parts   = el.dataset.path.split(".");
    const section = parts[0];
    const field   = parts.slice(1).join(".");

    if (field === "MULTI_TRACKER_STR") {
      const arr = u3d?.TRACKER_CONFIG?.MULTI_TRACKER;
      el.value = Array.isArray(arr) ? arr.join(", ") : "";
      return;
    }

    let val = u3d?.[section];
    for (const k of parts.slice(1)) val = val?.[k];
    if (val === undefined || val === null) return;
    if (el.type === "checkbox") {
      const s = String(val).toLowerCase();
      el.checked = val === true || s === "true" || s === "1" || s === "yes";
    }
    else if (el.tagName === "SELECT") {
      // Sans tenir compte de la casse ; aucune option : rien de sélectionné
      const s = String(val).toLowerCase();
      el.selectedIndex = Array.from(el.options).findIndex(o => o.value.toLowerCase() === s);
    }
    else                        el.value   = String(val);
  });

  setVal("src-inventory_cache_ttl_hours", web.inventory_cache_ttl_hours ?? 24);
  _appliquerSecrets(data.secrets || {});
  _dessinerSecondCompte(data.second_compte);

  syncClientPanels();
  loadAutoManage(web);
  loadAutoScan(web);
  setChk("as-suivies", web.envoi_teams_suivies === true);
  loadRssCategories(web);
  _reglagesCharges = true;
  _enregistre = _valeursEnvoi();
  _dessinerEnvoi();
  initWatcher();
  loadInventoryStatus();
  chargerNumerosTmdb();
  montrerReglage(location.hash);   // seulement maintenant : les champs sont remplis
}

// ── Clés enregistrées : remplacer ou effacer, jamais relire ─────────────
// Seule une saisie de l'utilisateur part : ni champ bloqué, ni remplissage automatique
function _aSaisi(el) {
  return !el.disabled && !!_secrets[el.dataset.path]?.saisi && el.value.trim() !== "";
}

function _appliquerSecrets(etats) {
  document.querySelectorAll("[data-secret]").forEach(el => {
    const path = el.dataset.path;
    _secrets[path] = { enregistre: !!etats[path], mode: etats[path] ? "ferme" : "saisie", saisi: false };
    _dessinerSecret(el);
  });
  _dessinerAnciennes(etats);
}

// Montré, le bloc le reste jusqu'au rechargement (même après un effacement)
function _dessinerSecondCompte(etat) {
  if (!etat) return;
  if (etat.visible) document.getElementById("second-compte").classList.remove("d-none");
  document.getElementById("second-compte-incomplet").classList.toggle("d-none", !etat.incomplet);
}

// Clés de réglages retirés de la page : on peut seulement les effacer
const _ANCIENNES = {
  "TRACKER_CONFIG.FREE_IMAGE_KEY": "FreeImage",
  "TRACKER_CONFIG.LENSDUMP_KEY":   "LensDump",
  "TRACKER_CONFIG.PTSCREENS_KEY":  "PTScreens",
  "OPTIONS.PW_API_KEY":            "Prowlarr",
  "OPTIONS.FTPX_PASS":             "FTP",
  "TORRENT_CLIENT_CONFIG.RTORR_PASS": "rTorrent",
};

function _dessinerAnciennes(etats) {
  const liste = document.getElementById("anciennes-cles-liste");
  liste.textContent = "";
  Object.entries(_ANCIENNES).forEach(([path, nom]) => {
    delete _secrets[path];
    if (!etats[path]) return;
    const secret = _secrets[path] = { enregistre: true, mode: "ferme", saisi: false };
    const ligne = document.createElement("div");
    ligne.className = "d-flex align-items-center gap-2 border rounded px-2 py-1 small";
    const titre = document.createElement("span");
    const bouton = document.createElement("button");
    bouton.type = "button";
    const dessiner = () => {
      const efface = secret.mode === "efface";
      titre.textContent = nom;
      titre.classList.toggle("text-decoration-line-through", efface);
      const cle = efface ? "config.secret.annuler" : "config.secret.effacer";
      bouton.className = `btn btn-sm ${efface ? "btn-outline-secondary" : "btn-outline-danger"}`;
      bouton.setAttribute("data-i18n", cle);
      bouton.textContent = t(cle);
    };
    bouton.addEventListener("click", () => {
      if (secret.mode === "efface") secret.mode = "ferme";
      else if (confirm(t("config.secret.confirm_effacer"))) secret.mode = "efface";
      dessiner();
    });
    dessiner();
    ligne.append(titre, bouton);
    liste.appendChild(ligne);
  });
  document.getElementById("anciennes-cles").classList.toggle("d-none", !liste.childElementCount);
}

function _dessinerSecret(el) {
  const secret = _secrets[el.dataset.path];
  const groupe = el.parentElement;
  secret.saisi = false;
  el.value = "";
  el.type = "password";
  el.disabled = secret.mode !== "saisie";
  const oeil = groupe.querySelector(".toggle-pass");
  oeil.disabled = el.disabled;
  oeil.querySelector("i").className = "bi bi-eye";

  el.removeAttribute("data-i18n-placeholder");
  el.placeholder = "";
  if (secret.mode !== "saisie") {
    const cle = secret.mode === "efface" ? "config.secret.sera_effacee" : "config.secret.enregistree";
    el.setAttribute("data-i18n-placeholder", cle);
    el.placeholder = t(cle);
  }

  groupe.querySelectorAll(".secret-btn").forEach(b => b.remove());
  if (!secret.enregistre) return;
  const bouton = (cle, classe, action) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `btn ${classe} secret-btn`;
    b.setAttribute("data-i18n", cle);
    b.textContent = t(cle);
    b.addEventListener("click", action);
    groupe.appendChild(b);
  };
  const passer = mode => { secret.mode = mode; _dessinerSecret(el); };
  if (secret.mode === "ferme") {
    bouton("config.secret.modifier", "btn-outline-secondary", () => { passer("saisie"); el.focus(); });
    bouton("config.secret.effacer", "btn-outline-danger", () => {
      const compte = el.dataset.path.startsWith("UPLOADER_TAG.");
      if (confirm(t(compte ? "config.team.confirm_effacer" : "config.secret.confirm_effacer"))) passer("efface");
    });
  } else {
    bouton("config.secret.annuler", "btn-outline-secondary", () => passer("ferme"));
  }
}

document.querySelectorAll("[data-secret]").forEach(el => {
  el.addEventListener("input", e => {
    const secret = _secrets[el.dataset.path];
    // Le remplissage automatique du navigateur agit sur un champ qui n'a pas le curseur
    if (secret && e.isTrusted && !el.disabled && document.activeElement === el) secret.saisi = true;
  });
});

function _nomsDesChamps(chemins) {
  return chemins.map(path => document.querySelector(`[data-path="${path}"]`)
    ?.closest("[class*='col-']")?.querySelector("label")?.textContent?.replace("*", "").trim() || path
  ).join(", ");
}

// ── Required field validation ─────────────────────────────────────────────
// Valeurs par défaut qui veulent dire « à remplir »
const _NON_RENSEIGNE = ["", "no_key", "no_pass", "no_pid"];
function _manque(el) {
  const secret = _secrets[el?.dataset?.path];
  if (secret && !_aSaisi(el)) return !secret.enregistre || secret.mode === "efface";
  return _NON_RENSEIGNE.includes((el?.value || "").trim().toLowerCase());
}

function validateRequiredFields() {
  const always = [
    "TRACKER_CONFIG.Gemini_URL",
    "TRACKER_CONFIG.Gemini_APIKEY",
    "TRACKER_CONFIG.Gemini_PID",
  ];
  // Le jeton TMDB remplace la clé API
  if (_manque(document.querySelector('[data-path="TRACKER_CONFIG.TMDB_ACCESS_TOKEN"]'))) {
    always.push("TRACKER_CONFIG.TMDB_APIKEY");
  }
  const byClient = {
    qbittorrent:  ["TORRENT_CLIENT_CONFIG.QBIT_HOST", "TORRENT_CLIENT_CONFIG.QBIT_PORT",
                   "TORRENT_CLIENT_CONFIG.QBIT_USER", "TORRENT_CLIENT_CONFIG.QBIT_PASS"],
    transmission: ["TORRENT_CLIENT_CONFIG.TRASM_HOST", "TORRENT_CLIENT_CONFIG.TRASM_PORT",
                   "TORRENT_CLIENT_CONFIG.TRASM_USER", "TORRENT_CLIENT_CONFIG.TRASM_PASS"],
    rtorrent:     ["TORRENT_CLIENT_CONFIG.RTORR_HOST", "TORRENT_CLIENT_CONFIG.RTORR_PORT"],
  };
  const client = document.getElementById("client-selector")?.value || "qbittorrent";
  const toCheck = [...always, ...(byClient[client] || [])];

  // Clear previous invalid state
  document.querySelectorAll("[data-path].is-invalid").forEach(el => el.classList.remove("is-invalid"));

  const missing = [];
  for (const path of toCheck) {
    const el = document.querySelector(`[data-path="${path}"]`);
    if (!el) continue;
    if (_manque(el)) {
      el.classList.add("is-invalid");
      const label = el.closest("[class*='col-']")?.querySelector("label")?.textContent?.trim() || path;
      missing.push(label);
    }
  }
  if (missing.length) {
    showToast(`${t("settings.validation.missing")} ${missing.join(", ")}`, "danger");
    // Open accordion sections containing invalid fields
    document.querySelectorAll(".is-invalid").forEach(el => {
      const collapse = el.closest(".accordion-collapse");
      if (collapse && !collapse.classList.contains("show")) {
        new bootstrap.Collapse(collapse, { toggle: true });
      }
    });
    return false;
  }
  return true;
}

// ── Import Unit3Dbot.json ─────────────────────────────────────────────────
function importUnit3dbot() {
  const input = document.getElementById("import-u3d-file");
  input.onchange = async () => {
    const file = input.files[0];
    if (!file) return;
    let data;
    try {
      data = JSON.parse(await file.text());
    } catch {
      showToast(t("config.import.error_parse"), "danger");
      input.value = "";
      return;
    }
    const resp = await fetch("/api/settings/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    const json = await resp.json().catch(() => ({}));
    if (resp.ok) {
      showToast(t("config.import.success"), "success");
      const refuses = json.refuses || [];
      if (refuses.length) {
        showToast(`${t("config.secret.adresse_refusee")} ${_nomsDesChamps(refuses)}`, "warning");
      }
      setTimeout(() => location.reload(), refuses.length ? 5000 : 900);
    } else {
      showToast(json.error || t("config.import.error"), "danger");
    }
    input.value = "";
  };
  input.click();
}

// ── Save ─────────────────────────────────────────────────────────────────
async function saveSettings() {
  if (!_reglagesCharges) {
    showToast(t("settings.toast.save_error"), "danger");
    return;
  }
  // Validate but do NOT block: web/scan settings must always be saveable even
  // if tracker credentials are incomplete. validateRequiredFields highlights
  // the missing fields in red and shows a warning toast, but we continue.
  validateRequiredFields();
  const web = {
    source_folder: getVal("src-source_folder"),
    confirm_mode:  getChk("src-confirm_mode"),
    recursive_scan: getChk("src-recursive_scan"),
    envoi_episode_1: getChk("src-envoi_episode_1"),
    duplicate_ask_pct:        parseFloat(getVal("src-duplicate_ask_pct") || "0") || 0,
    duplicate_cache_ttl_sec:  Math.max(0, parseInt(getVal("src-duplicate_cache_ttl_sec") || "0", 10) || 0),
    max_concurrent_jobs:      Math.max(1, parseInt(getVal("src-max_concurrent_jobs") || "1", 10) || 1),
    auto_retry_on_error:      getChk("src-auto_retry_on_error"),
    auto_retry_max:           Math.max(1, parseInt(getVal("src-auto_retry_max") || "1", 10) || 1),
    job_timeout_minutes:      Math.max(0, parseInt(getVal("src-job_timeout_minutes") || "0", 10) || 0),
    log_retention_days:          Math.max(0, parseInt(getVal("src-log_retention_days") || "30", 10) || 0),
    inventory_cache_ttl_hours:   Math.max(0, parseInt(getVal("src-inventory_cache_ttl_hours") || "24", 10) || 0),
    webhook_format:              getVal("src-webhook_format") || "raw",
    session_timeout_minutes:  Math.max(0, parseInt(getVal("sec-session-timeout")    || "0", 10) || 0),
    rules: {
      integrale:          { enabled: getChk("rule-integrale-enabled"), upload_seasons: getChk("rule-integrale-seasons") },
      complete_or_season: { enabled: getChk("rule-season-enabled"), require_valid_tag: getChk("rule-season-require-tag") },
      collection: {
        enabled:          getChk("rule-collection-enabled"),
        require_valid_tag: getChk("rule-collection-require-tag"),
        collection_tags:  getVal("rule-collection-tags").split(",").map(s => s.trim()).filter(Boolean),
      },
    },
    auto_manage: getAutoManage(),
    auto_scan: {
      enabled:          getChk("as-enabled"),
      interval_minutes: Math.max(1, parseInt(getVal("as-interval") || "60", 10) || 60),
    },
    rss_categories: _getRssCategoriesConfig(),
    envoi_teams_suivies: getChk("as-suivies"),
  };

  // Rebuild u3d from [data-path]
  const u3d = {};
  document.querySelectorAll("[data-path]").forEach(el => {
    const parts   = el.dataset.path.split(".");
    const section = parts[0];
    const keys    = parts.slice(1);
    // Le webhook est un réglage du dashboard, pas de la CLI
    if (section === "web") {
      if (_aSaisi(el)) web[keys.join(".")] = el.value.trim();
      return;
    }
    if (!u3d[section]) u3d[section] = {};
    // Valeur du fichier absente de la liste : ne pas l'écraser
    if (el.tagName === "SELECT" && el.selectedIndex < 0) return;
    // Clé non saisie : absente de l'envoi (``null`` serait pris pour un effacement)
    if (el.hasAttribute("data-secret") && !_aSaisi(el)) return;

    if (keys.join(".") === "MULTI_TRACKER_STR") {
      u3d[section]["MULTI_TRACKER"] = el.value.split(",").map(s => s.trim()).filter(Boolean);
      return;
    }

    const raw = el.type === "checkbox" ? (el.checked ? "true" : "false")
              : el.type === "number"   ? (el.value === "" ? null : Number(el.value))
              : (el.value || null);

    let obj = u3d[section];
    keys.slice(0, -1).forEach(k => { obj[k] = obj[k] || {}; obj = obj[k]; });
    obj[keys[keys.length - 1]] = raw;
  });

  // UPLOADER_TAG team tags
  if (!u3d.UPLOADER_TAG) u3d.UPLOADER_TAG = {};
  u3d.UPLOADER_TAG.TAGS_TEAM = teamTags;

  const effacer = Object.keys(_secrets).filter(path => _secrets[path].mode === "efface");
  const envoye = _valeursEnvoi();   // ce qui part, pas ce qui sera tapé pendant la demande

  try {
    const resp = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ web, unit3dbot: u3d, valid_tags: validTags, effacer }),
    });
    showToast(resp.ok ? t("settings.toast.saved") : t("settings.toast.save_error"),
              resp.ok ? "success" : "danger");
    if (!resp.ok) return;
    _enregistre = envoye;
    updateAutoScanStatus();
    const json = await resp.json();
    // Les valeurs tapées quittent la page
    if (json.secrets) _appliquerSecrets(json.secrets);
    _dessinerSecondCompte(json.second_compte);
    if (json.second_compte?.incomplet) showToast(t("config.team.compte_incomplet"), "warning", "second_compte");
    const refuses = json.refuses || [];
    const adresse = document.querySelector('[data-path="TRACKER_CONFIG.Gemini_URL"]');
    if (adresse && !refuses.includes(adresse.dataset.path)) {
      adresse.value = adresse.value.replace(/^([a-z][a-z0-9+.-]*:\/\/)?.*@/i, "$1");
    }
    if (refuses.length) {
      showToast(`${t("config.secret.adresse_refusee")} ${_nomsDesChamps(refuses)}`, "warning");
    }
  } catch {
    showToast(t("settings.toast.save_error"), "danger");
  }
}

// ── Webhook ──────────────────────────────────────────────────────────────
document.getElementById("src-webhook_url")?.addEventListener("change", e => {
  if (!_aSaisi(e.target)) return;
  let hote;
  try { hote = new URL(e.target.value.trim()).hostname.toLowerCase(); } catch { return; }
  if (["discord.com", "discordapp.com"].some(d => hote === d || hote.endsWith("." + d))) {
    setVal("src-webhook_format", "discord");
  }
});

const _ERREURS_WEBHOOK = {
  aucune:      "config.webhook.erreur.aucune",
  adresse:     "config.webhook.erreur.adresse",
  introuvable: "config.webhook.erreur.introuvable",
  interdite:   "config.webhook.erreur.interdite",
  delai:       "config.webhook.erreur.delai",
  certificat:  "config.webhook.erreur.certificat",
  connexion:   "config.webhook.erreur.connexion",
  trop:        "config.webhook.erreur.trop",
  autre:       "config.webhook.erreur.autre",
};

// L'adresse tapée, sinon celle enregistrée (le serveur la connaît)
async function testWebhook() {
  const el = document.getElementById("src-webhook_url");
  const secret = _secrets[el.dataset.path];
  const corps = { format: getVal("src-webhook_format") };
  if (_aSaisi(el)) corps.url = el.value.trim();
  else if (!secret?.enregistre || secret.mode === "efface") {
    showToast(t(_ERREURS_WEBHOOK.aucune), "warning");
    return;
  }
  const bouton = document.getElementById("webhook-test-btn");
  const essayer = async () => {
    try {
      const r = await fetch("/api/settings/webhook-test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(corps),
      });
      return await r.json();
    } catch { return { ok: false, error: "autre" }; }
  };
  bouton.disabled = true;
  try {
    let d = await essayer();
    if (d.error === "interne") {
      if (!confirm(t("config.webhook.confirm_interne"))) return;
      corps.interne = true;
      d = await essayer();
    }
    if (d.ok) showToast(t("config.webhook.test_ok", d.code), "success");
    else if (d.code >= 300 && d.code < 400) showToast(t("config.webhook.test_redirection", d.code), "warning");
    else if (d.code) showToast(t("config.webhook.test_refus", d.code), "danger");
    else showToast(t(_ERREURS_WEBHOOK[d.error] || _ERREURS_WEBHOOK.autre), "danger");
  } finally {
    bouton.disabled = false;
  }
}

// ── Filter tags ───────────────────────────────────────────────────────────
function renderTags() {
  document.getElementById("tags-pills").innerHTML = validTags.map((tag, i) =>
    `<span class="badge bg-primary d-flex align-items-center gap-1 fs-6 px-2 py-1">
       ${esc(tag)}
       <button type="button" class="btn-close btn-close-white ms-1" style="font-size:.5rem"
               onclick="removeTag(${i})"></button>
     </span>`
  ).join("");
}
function addTag() {
  const inp = document.getElementById("new-tag-input");
  const tag = inp.value.trim().toUpperCase();
  if (!tag) return;
  if (validTags.includes(tag)) { showToast(t("settings.toast.tag_exists"), "warning"); return; }
  validTags.push(tag); inp.value = ""; renderTags();
}
function removeTag(i) { validTags.splice(i, 1); renderTags(); }
document.getElementById("new-tag-input")?.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); addTag(); }
});

// ── Team tags ─────────────────────────────────────────────────────────────
function renderTeamTags() {
  const box = document.getElementById("team-tags-pills");
  if (!box) return;
  box.innerHTML = teamTags.map((tag, i) =>
    `<span class="badge bg-warning text-dark d-flex align-items-center gap-1 fs-6 px-2 py-1">
       ${esc(tag)}
       <button type="button" class="btn-close ms-1" style="font-size:.5rem"
               onclick="removeTeamTag(${i})"></button>
     </span>`
  ).join("");
}
// Extensions retirées d'un nom de fichier collé : celles de la CLI
const _EXT_VIDEO = /\.(mkv|mp4|avi|mov|wmv|flv|webm|m4v|mpg|mpeg|ts|m2ts|vob|iso|divx)$/i;

// « -equipe », « EQUIPE, ABC » ou un nom de release entier. L'équipe est ce qui suit
// le dernier « - ». Une virgule suivie d'un point appartient à un nom de release.
function _lireEquipes(saisie) {
  const equipes = [], refus = [];
  saisie.split(/[,;](?![._])/).map(s => s.trim()).filter(Boolean).forEach(morceau => {
    const nom = morceau.replace(_EXT_VIDEO, "");
    const tag = nom.slice(nom.lastIndexOf("-") + 1).trim().toUpperCase();
    // Un point ou un espace : un nom sans équipe, pas un tag
    if (!tag || /[\s./\\]/.test(tag)) refus.push(morceau);
    else equipes.push(tag);
  });
  return { equipes, refus };
}

function addTeamTag() {
  const inp = document.getElementById("new-team-tag-input");
  const { equipes, refus } = _lireEquipes(inp.value);
  let deja = false;
  equipes.forEach(tag => {
    if (teamTags.some(x => String(x).trim().toUpperCase() === tag)) deja = true;
    else teamTags.push(tag);
  });
  inp.value = refus.join(", ");   // le refusé reste à corriger
  renderTeamTags();
  if (refus.length) showToast(`${t("config.team.refuse")} ${refus.join(", ")}`, "warning");
  else if (deja) showToast(t("settings.toast.team_tag_exists"), "warning");
}
function removeTeamTag(i) { teamTags.splice(i, 1); renderTeamTags(); }
document.getElementById("new-team-tag-input")?.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); addTeamTag(); }
});

// ── Client panels ─────────────────────────────────────────────────────────
document.getElementById("client-selector")?.addEventListener("change", syncClientPanels);
function syncClientPanels() {
  const v = document.getElementById("client-selector")?.value || "qbittorrent";
  document.getElementById("client-qbit") ?.classList.toggle("d-none", v !== "qbittorrent");
  document.getElementById("client-trasm")?.classList.toggle("d-none", v !== "transmission");
  document.getElementById("client-rtorr")?.classList.toggle("d-none", v !== "rtorrent");
  // Categories section only visible for qBittorrent
  const catItem = document.getElementById("acc-rss-categories-item");
  if (catItem) catItem.classList.toggle("d-none", v !== "qbittorrent");
}

// ── Password reveal ───────────────────────────────────────────────────────
document.querySelectorAll(".toggle-pass").forEach(btn => {
  btn.addEventListener("click", () => {
    const inp  = btn.previousElementSibling;
    const show = inp.type === "password";
    inp.type   = show ? "text" : "password";
    btn.querySelector("i").className = show ? "bi bi-eye-slash" : "bi bi-eye";
  });
});

// ── Auto-scan ─────────────────────────────────────────────────────────────
function loadAutoScan(web) {
  const as = web?.auto_scan || {};
  setChk("as-enabled",  !!as.enabled);
  setVal("as-interval", as.interval_minutes ?? 60);
}

// Rend l'état de l'envoi automatique, ou null s'il n'a pas pu être lu
async function updateAutoScanStatus() {
  const rang = ++_envoiRang;
  try {
    const r = await fetch("/api/autoscan/status");
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (rang === _envoiRang) {   // rien de plus récent n'est arrivé entre-temps
      _arretSerie = d.arret || null;
      _recevoirEnvoi(d.envoi || null);
    }
    const lr = document.getElementById("as-last-run");
    const lc = document.getElementById("as-last-count");
    if (lr) lr.textContent = d.last_run
      ? new Date(d.last_run).toLocaleString(typeof i18n !== "undefined" ? i18n.dateLocale?.() : undefined)
      : "—";
    if (lc) {
      if (d.last_count > 0) {
        lc.textContent = `${d.last_count} ${t("jobs.badge.to_upload")}`;
        lc.classList.remove("d-none");
      } else {
        lc.classList.add("d-none");
      }
    }
  } catch {
    if (rang === _envoiRang) _recevoirEnvoi(null);
  }
  return _envoi;
}

// ── Envoi automatique ─────────────────────────────────────────────────────
// Rien d'ici ne passe par /api/settings. Les conditions se jugent sur ce qui est
// enregistré : le serveur les donne (``manque``, ``prevu``).
let _envoi = null;          // null : état inconnu
let _arretSerie = null;     // série d'envois arrêtée après un refus du tracker
let _envoiRang = 0;
let _envoiOccupe = false;   // fenêtre ouverte ou demande en cours : ne pas toucher aux champs
let _envoiAccord = null;    // ce que la fenêtre montre, renvoyé tel quel
let _enregistre = null;     // champs de la page qui comptent, au dernier chargement ou enregistrement

const _RAISONS_ENVOI = {
  reglages_illisibles:       "config.envoi.raison.reglages_illisibles",
  auto_scan_eteint:          "config.envoi.raison.auto_scan_eteint",
  sans_dossier:              "config.envoi.raison.sans_dossier",
  equipes_vides:             "config.envoi.raison.equipes_vides",
  doublons_coupes:           "config.envoi.raison.doublons_coupes",
  confirmation:              "config.envoi.raison.confirmation",
  accord_absent:             "config.envoi.raison.accord_absent",
  accord_perime:             "config.envoi.raison.accord_perime",
  accord_suivies:            "config.envoi.raison.accord_suivies",
  second_compte_incomplet:   "config.envoi.raison.second_compte_incomplet",
  accord_different:          "config.envoi.raison.accord_different",
  max_invalide:              "config.envoi.raison.max_invalide",
  watcher_overlaps_source:   "config.envoi.raison.watcher_overlaps_source",
  destination_inside_source: "config.envoi.raison.destination_inside_source",
  corps_invalide:            "config.envoi.raison.corps_invalide",
  ecriture_impossible:       "config.envoi.raison.ecriture_impossible",
  coupure_non_enregistree:   "config.envoi.raison.coupure_non_enregistree",
};
const _phraseEnvoi = code => t(_RAISONS_ENVOI[code] || "config.envoi.raison.autre");
// Réglage à ouvrir pour lever la raison
const _REGLAGES_ENVOI = {
  auto_scan_eteint: "auto_scan", sans_dossier: "dossier", equipes_vides: "equipes",
  doublons_coupes: "doublons", confirmation: "confirmation", second_compte_incomplet: "second_compte",
  watcher_overlaps_source: "surveille", destination_inside_source: "destination",
};
// Raisons qu'un nouvel accord suffit à lever
const _A_REDONNER = ["accord_absent", "accord_perime", "accord_suivies", "max_invalide"];

function _valeursEnvoi() {
  return JSON.stringify([
    getChk("as-enabled"), getVal("as-interval"), getVal("src-source_folder"),
    getChk("src-recursive_scan"), getChk("src-confirm_mode"), teamTags,
    getChk("as-suivies"), validTags,
    document.querySelector('[data-path="USER_PREFERENCES.DUPLICATE_ON"]')?.checked,
  ]);
}
const _nonEnregistre = () => _enregistre === null || _valeursEnvoi() !== _enregistre;

function _recevoirEnvoi(etat) {
  _envoi = etat;
  _dessinerEnvoi();
}

const _dateLocale = iso => iso ? new Date(iso).toLocaleString(i18n.dateLocale()) : "—";

function _dessinerEnvoi() {
  const caseEnvoi = document.getElementById("envoi-actif");
  if (!caseEnvoi) return;
  const e = _envoi;
  const max = document.getElementById("envoi-max");
  const badge = document.getElementById("envoi-badge");
  const bouton = document.getElementById("envoi-accord-btn");
  const nonEnregistre = _nonEnregistre();
  const bloque = !e || !!e.manque || nonEnregistre;

  const code = e && (e.actif ? e.raison : e.manque);
  const reglage = nonEnregistre && !e?.actif ? "" : code ? _REGLAGES_ENVOI[code] : e?.actif && REGLAGE_DU_MOTIF[_arretSerie?.motif];
  let etat = "inconnu", couleur = "bg-secondary", raison = t("config.envoi.inconnu");
  if (e && !e.actif) {
    etat = "eteint";
    raison = e.manque ? _phraseEnvoi(e.manque) : "";
  } else if (e && e.raison) {
    [etat, couleur, raison] = ["suspendu", "bg-warning text-dark", _phraseEnvoi(e.raison)];
  } else if (e && _arretSerie) {
    [etat, couleur] = ["arrete", "bg-danger"];
    raison = [`outcome.motif.${_arretSerie.motif}`, `outcome.faire.${_arretSerie.motif}`,
              _arretSerie.bloque ? "jobs.auto.reprise_bloque" : "jobs.auto.reprise_cycle"]
      .map(cle => t(cle)).join(" ");
  } else if (e) {
    [etat, couleur, raison] = ["actif", "bg-success", ""];
  }
  if (e && nonEnregistre && _enregistre !== null) {
    // Envoi éteint : ce qui manquait est peut-être déjà saisi
    raison = [e.actif ? raison : "", t("config.envoi.enregistrer")].filter(Boolean).join(" ");
  }

  badge.className = `badge ${couleur}`;
  badge.textContent = t(`config.envoi.etat.${etat}`);
  document.getElementById("envoi-raison").textContent = raison;
  document.getElementById("envoi-raison").insertAdjacentHTML("beforeend", lienReglage(reglage));
  document.getElementById("envoi-raison-zone").classList.toggle("d-none", !raison);
  bouton.classList.toggle("d-none", !(e?.actif && _A_REDONNER.includes(e.raison)));
  bouton.disabled = bloque || _envoiOccupe;

  document.getElementById("envoi-derniere").textContent = e ? _dateLocale(e.derniere) : "—";
  document.getElementById("envoi-prochaine").textContent = e ? _dateLocale(e.prochaine) : "—";
  document.getElementById("envoi-envoyes").textContent = e?.derniere ? String(e.envoyes) : "—";

  if (_envoiOccupe) return;
  caseEnvoi.indeterminate = !e;
  caseEnvoi.checked = !!e?.actif;
  // Couper reste toujours possible
  caseEnvoi.disabled = !e || (!e.actif && bloque);
  // Coupure pas encore écrite : seule la coupure se refait ici
  max.disabled = bloque || e.raison === "coupure_non_enregistree";
  // Actif : le maximum accordé ; éteint : ce que l'utilisateur tape est gardé
  if (e?.max && (e.actif ? document.activeElement !== max : !max.dataset.saisi)) max.value = e.max;
}

function _maximumSaisi() {
  const n = Number(getVal("envoi-max"));
  return Number.isInteger(n) && n >= 1 && n <= 50 ? n : null;
}

// Fenêtre d'accord, remplie avec ce que le serveur dit d'enregistré à cet instant
async function _demanderAccord() {
  if (_envoiOccupe) return;
  _envoiOccupe = true;
  const e = await updateAutoScanStatus();
  const max = _maximumSaisi();
  const refus = !e ? t("config.envoi.inconnu")
              : e.manque ? _phraseEnvoi(e.manque)
              : _nonEnregistre() ? t("config.envoi.enregistrer")
              : max === null ? _phraseEnvoi("max_invalide") : "";
  if (refus) {
    showToast(refus, "warning", _REGLAGES_ENVOI[e?.manque]);
    _finAccord();
    return;
  }
  const p = e.prevu;
  const minutes = p.minutes;
  _envoiAccord = { dossier: p.dossier, sous_dossiers: p.sous_dossiers, intervalle: p.intervalle,
                   suivies: p.suivies, max };
  const ecrire = (id, texte) => { document.getElementById(id).textContent = texte; };
  ecrire("envoi-f-dossier", p.dossier);
  ecrire("envoi-f-sous-dossiers", t(p.sous_dossiers ? "config.envoi.fenetre.oui" : "config.envoi.fenetre.non"));
  ecrire("envoi-f-frequence", t("config.envoi.fenetre.toutes_les", minutes));
  ecrire("envoi-f-maximum", t("config.envoi.fenetre.par_vague", max, max * Math.ceil(1440 / minutes)));
  ecrire("envoi-f-equipes", p.equipes.join(", "));
  ecrire("envoi-f-ajoutees", p.ajoutees.join(", ") || "—");
  ecrire("envoi-f-premiere", t("config.envoi.fenetre.vers",
    _dateLocale(new Date(Date.now() + minutes * 60000).toISOString())));
  bootstrap.Modal.getOrCreateInstance(document.getElementById("modal-envoi")).show();
}

// Refus, annulation ou fin : la page revient à ce que dit le serveur
function _finAccord() {
  _envoiOccupe = false;
  _envoiAccord = null;
  const max = document.getElementById("envoi-max");
  delete max.dataset.saisi;
  if (_envoi?.actif && _envoi.max) max.value = _envoi.max;
  _dessinerEnvoi();
}

async function _envoyerReglageEnvoi(corps, reussite) {
  try {
    const r = await fetch("/api/autoscan/envoi", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(corps),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok) showToast(t(reussite), "success");
    else showToast(_phraseEnvoi(d.error), "danger");
  } catch {
    showToast(t("config.envoi.sans_reponse"), "danger");
  }
  // Sans réponse, on ne sait pas : le serveur le dit, ou l'état reste « inconnu »
  await updateAutoScanStatus();
  _finAccord();
}

// ── AutoManager ───────────────────────────────────────────────────────────
function loadAutoManage(web) {
  const am = web?.auto_manage || {};
  setChk("am-enabled",         !!am.enabled);
  setVal("am-interval",        am.interval_minutes ?? 60);
  const ar = am.auto_remove   || {};
  setChk("am-remove-enabled",  !!ar.enabled);
  setVal("am-remove-days",     ar.after_days   ?? 30);
  setVal("am-remove-seeders",  ar.min_seeders  ?? 5);
  const rs = am.auto_reseed   || {};
  setChk("am-reseed-enabled",  !!rs.enabled);
  setVal("am-reseed-seeders",  rs.below_seeders ?? 2);
  setChk("am-gemini-scan",     !!rs.gemini_dead_scan);
  const nm = am.night_mode || {};
  setChk("am-night-enabled", !!nm.enabled);
  setVal("am-night-start",   nm.start_hour ?? 0);
  setVal("am-night-end",     nm.end_hour   ?? 7);
  loadAutoManageLog();
}

function getAutoManage() {
  const num = id => Number(document.getElementById(id)?.value || 0);
  return {
    enabled:          getChk("am-enabled"),
    interval_minutes: num("am-interval") || 60,
    auto_remove: {
      enabled:     getChk("am-remove-enabled"),
      after_days:  num("am-remove-days")    || 30,
      min_seeders: num("am-remove-seeders") || 5,
    },
    auto_reseed: {
      enabled:          getChk("am-reseed-enabled"),
      below_seeders:    num("am-reseed-seeders") || 2,
      gemini_dead_scan: getChk("am-gemini-scan"),
    },
    night_mode: {
      enabled:    getChk("am-night-enabled"),
      start_hour: num("am-night-start") || 0,
      end_hour:   num("am-night-end")   || 7,
    },
  };
}

async function runAutoManage() {
  await fetch("/api/automanage/run", { method: "POST" });
  showToast(t("settings.toast.am_started"), "info");
  setTimeout(loadAutoManageLog, 2000);
}

async function loadAutoManageLog() {
  const box = document.getElementById("am-log");
  if (!box) return;
  try {
    const r = await fetch("/api/automanage/status");
    const d = await r.json();
    const lines = (d.log || []).map(e => {
      const ts  = (e.ts || "").substring(11, 19);
      const pfx = e.level === "warning" ? "⚠ " : e.level === "error" ? "✖ " : "· ";
      return `[${ts}] ${pfx}${e.msg}`;
    });
    box.textContent = lines.length ? lines.join("\n") : t("config.am.log.no_log");
  } catch { box.textContent = t("config.am.log.error"); }
  box.scrollTop = box.scrollHeight;
}

// ── Helpers ───────────────────────────────────────────────────────────────
const setVal = (id, v) => { const e = document.getElementById(id); if (e) e.value = v; };
const getVal = id => document.getElementById(id)?.value || "";
const setChk = (id, v) => { const e = document.getElementById(id); if (e) e.checked = !!v; };
const getChk = id => !!document.getElementById(id)?.checked;
const esc    = s => String(s || "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));

// ── Watcher (état JSON + console live) ────────────────────────────────────
const socket = typeof io !== "undefined" ? io() : null;

const _WATCHER_PHASE_BADGE = {
  stopped:   "secondary",
  starting:  "info",
  running:   "primary",
  idle:      "success",
  processing:"warning",
  watchdog:  "info",
};

function renderWatcherState(st) {
  const pre = document.getElementById("watcher-state-json");
  if (!pre || !st) return;
  const { events, ...rest } = st;
  const view = {
    ...rest,
    events_count: (events || []).length,
    events_recent: events || [],
  };
  pre.textContent = JSON.stringify(view, null, 2);

  const badge = document.getElementById("watcher-phase-badge");
  if (badge) {
    const ph = st.phase || "stopped";
    badge.className = `badge bg-${_WATCHER_PHASE_BADGE[ph] || "secondary"} font-mono`;
    badge.textContent = st.running ? t(`config.watcher.phase.${ph}`) : t("config.watcher.phase.stopped");
  }

  const summary = document.getElementById("watcher-queue-summary");
  if (summary) {
    const n = st.queue_count ?? (st.queue || []).length;
    const wd = st.watchdog_remaining_sec;
    let extra = "";
    if (wd != null && st.phase === "watchdog") {
      extra = ` · ${t("config.watcher.watchdog", Math.ceil(wd))}`;
    }
    summary.textContent = t("config.watcher.queue_summary", n) + extra
      + (st.running ? st.attentes || [] : []).map(a => ` · ${a.name} : ${t(`jobs.auto.${a.raison}`, a.n, a.sur)}`).join("");
  }

  const startBtn = document.getElementById("watcher-btn-start");
  const stopBtn  = document.getElementById("watcher-btn-stop");
  const stdinInp = document.getElementById("watcher-stdin");
  if (startBtn) startBtn.disabled = !!st.running;
  if (stopBtn)  stopBtn.disabled  = !st.running;
  if (stdinInp) stdinInp.disabled = !st.running;
}

async function refreshWatcherState() {
  try {
    const r = await fetch("/api/watcher/status");
    renderWatcherState(await r.json());
  } catch { /* ignore */ }
}

function appendWatcherConsole(text, op) {
  const box = document.getElementById("watcher-console");
  if (!box || !text) return;
  if (op === "replace") {
    const parts = box.textContent.split("\n");
    parts.pop();
    parts.push(text.replace(/\n$/, ""));
    box.textContent = parts.join("\n");
  } else {
    box.textContent += text;
  }
  box.scrollTop = box.scrollHeight;
}

function initWatcher() {
  if (!socket) return;
  refreshWatcherState();

  socket.on("watcher_state", renderWatcherState);
  socket.on("watcher_output", data => appendWatcherConsole(data.text || "", data.op));
  socket.on("watcher_console_sync", data => {
    const box = document.getElementById("watcher-console");
    if (!box) return;
    box.textContent = (data.lines || []).join("");
    box.scrollTop = box.scrollHeight;
  });
}

async function startWatcher() {
  try {
    const r = await fetch("/api/watcher/start", { method: "POST" });
    const d = await r.json();
    if (!d.ok) {
      const key = d.error ? `config.watcher.error.${d.error}` : "config.watcher.error.generic";
      const reglage = /^destination_/.test(d.error) ? "destination"
                    : /^watcher_(?!error)/.test(d.error) ? "surveille" : "";
      showToast(t(key), "danger", reglage);
      if (d.state) renderWatcherState(d.state);
      return;
    }
    const box = document.getElementById("watcher-console");
    if (box) box.textContent = "";
    renderWatcherState(d.state);
    showToast(t("config.watcher.toast.started"), "success");
  } catch {
    showToast(t("config.watcher.error.generic"), "danger");
  }
}

async function stopWatcher() {
  try {
    await fetch("/api/watcher/stop", { method: "POST" });
    showToast(t("config.watcher.toast.stopped"), "info");
    refreshWatcherState();
  } catch {
    showToast(t("config.watcher.error.generic"), "danger");
  }
}

function sendWatcherStdin() {
  const inp = document.getElementById("watcher-stdin");
  const text = (inp?.value || "").trim();
  if (!text || !socket) return;
  socket.emit("watcher_stdin", { text });
  inp.value = "";
}

document.getElementById("watcher-stdin")?.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); sendWatcherStdin(); }
});

document.addEventListener("DOMContentLoaded", loadSettings);

// ── Inventaire Gemini ─────────────────────────────────────────────────────────

function _fmtRelative(isoStr) {
  if (!isoStr) return null;
  try {
    const diff = Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000);
    if (diff < 60)   return `< 1 min`;
    if (diff < 3600) return `${Math.floor(diff / 60)} min`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
    return `${Math.floor(diff / 86400)}j`;
  } catch { return null; }
}

// ── Numéros TMDB retenus ─────────────────────────────────────────────────────
async function chargerNumerosTmdb() {
  const liste = document.getElementById("tmdb-retenus");
  if (!liste) return;
  let numeros;
  try {
    const r = await fetch("/api/tmdb/numeros");
    if (!r.ok) throw new Error();
    numeros = (await r.json()).numeros;
  } catch {
    liste.textContent = t("config.tmdb_retenus.erreur");
    return;
  }
  if (!numeros.length) {
    liste.textContent = t("config.tmdb_retenus.vide");
    return;
  }
  liste.innerHTML = numeros.map(n => `
    <div class="d-flex flex-wrap align-items-center gap-2 py-1 border-bottom border-secondary">
      <span class="text-break">${escHtml(n.titre)}${n.annee ? ` (${escHtml(n.annee)})` : ""}</span>
      <span class="badge bg-secondary">${t(n.genre === "tv" ? "config.tmdb_retenus.serie" : "config.tmdb_retenus.film")}</span>
      <a class="font-mono" href="https://www.themoviedb.org/${n.genre === "tv" ? "tv" : "movie"}/${Number(n.id)}"
         target="_blank" rel="noopener">${Number(n.id)}</a>
      ${n.suspendu ? `<span class="badge bg-warning text-dark" title="${escHtml(t("config.tmdb_retenus.suspendu_hint"))}">${escHtml(t("config.tmdb_retenus.suspendu"))}</span>` : ""}
      <button type="button" class="btn btn-sm btn-outline-danger py-0 px-1 ms-auto" data-cle="${escHtml(n.cle)}"
              title="${escHtml(t("config.tmdb_retenus.oublier"))}"><i class="bi bi-trash"></i></button>
    </div>`).join("");
  liste.querySelectorAll("[data-cle]").forEach(b =>
    b.addEventListener("click", () => _oublierNumeroTmdb(b)));
}

async function _oublierNumeroTmdb(bouton) {
  bouton.disabled = true;
  try {
    const r = await fetch("/api/tmdb/numeros", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cle: bouton.dataset.cle }),
    });
    if (!r.ok && r.status !== 404) throw new Error();
    chargerNumerosTmdb();
  } catch {
    bouton.disabled = false;
    showToast(t("config.tmdb_retenus.erreur"), "danger");
  }
}

async function loadInventoryStatus() {
  try {
    const r = await fetch("/api/inventory/status");
    if (!r.ok) return;
    const d = await r.json();
    _renderInventoryStatus(d);
  } catch {}
}

function _renderInventoryStatus(d) {
  const badge = document.getElementById("inventory-running-badge");
  const text  = document.getElementById("inventory-status-text");

  if (badge) badge.classList.toggle("d-none", !d.running);

  if (!text) return;
  if (d.running) {
    text.textContent = t("config.inventory.status_running");
    return;
  }
  if (!d.last_run_at) {
    text.textContent = t("config.inventory.status_never");
    return;
  }
  const age   = _fmtRelative(d.last_checked_at || d.last_run_at);
  const total = d.total_fetched || 0;
  const added = d.added || 0;
  text.innerHTML =
    `<i class="bi bi-check-circle text-success me-1"></i>` +
    `${t("config.inventory.status_last")} ${age} — ` +
    `<strong>${total}</strong> ${t("config.inventory.status_total")}` +
    (added > 0 ? `, <strong>+${added}</strong> ${t("config.inventory.status_added")}` : "");
}

async function syncInventory(force = false) {
  const badge = document.getElementById("inventory-running-badge");
  if (badge) badge.classList.remove("d-none");

  try {
    const r = await fetch("/api/inventory/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    const d = await r.json();
    if (!r.ok) {
      if (d.reglage === "dossier") showToast(t("jobs.toast.no_source"), "warning", "dossier");
      else showToast(d.error || t("config.inventory.toast_error"), "danger");
      return;
    }
    if (d.already_running) {
      showToast(t("config.inventory.toast_already_running"), "warning");
      return;
    }
    showToast(t("config.inventory.toast_started"), "info");
    // Poll until done
    const _poll = setInterval(async () => {
      try {
        const rs = await fetch("/api/inventory/status");
        const ds = await rs.json();
        _renderInventoryStatus(ds);
        if (!ds.running) {
          clearInterval(_poll);
          if (ds.error) {
            showToast(`${t("config.inventory.toast_error")} : ${ds.error}`, "danger");
          } else {
            showToast(t("config.inventory.toast_done"), "success");
          }
        }
      } catch { clearInterval(_poll); }
    }, 2000);
  } catch {
    showToast(t("config.inventory.toast_error"), "danger");
    if (badge) badge.classList.add("d-none");
  }
}

// ── Security / Auth ───────────────────────────────────────────────────────────
(async function _initSecuritySection() {
  try {
    const r = await fetch("/api/auth/status");
    if (!r.ok) return;
    const d = await r.json();
    const statusEl = document.getElementById("security-status");
    if (statusEl) {
      statusEl.className = `alert alert-${d.auth_disabled ? "warning" : "success"} py-2 mb-3 small`;
      statusEl.textContent = t(d.auth_disabled ? "config.security.status_disabled" : "config.security.status_enabled");
    }
    // Mot de passe désactivé par réglage d'environnement : rien à changer ici
    if (d.auth_disabled) document.getElementById("sec-password-form")?.classList.add("d-none");
  } catch(_) {}
})();

async function savePassword() {
  const newPwd  = document.getElementById("sec-new-pwd")?.value || "";
  const confirm = document.getElementById("sec-confirm-pwd")?.value || "";
  const current = document.getElementById("sec-current-pwd")?.value || "";
  if (!newPwd) { showToast(t("config.security.error_empty"), "warning"); return; }
  if (newPwd !== confirm) { showToast(t("config.security.error_mismatch"), "warning"); return; }
  if (newPwd.length < 10) { showToast(t("config.security.error_short"), "warning"); return; }
  const resp = await fetch("/api/auth/password", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ new_password: newPwd, current_password: current }),
  });
  const d = await resp.json().catch(() => ({}));
  if (resp.ok) {
    showToast(t("config.security.saved"), "success");
    document.getElementById("sec-new-pwd").value = "";
    document.getElementById("sec-confirm-pwd").value = "";
    document.getElementById("sec-current-pwd").value = "";
    setTimeout(() => location.reload(), 800);
  } else {
    const msg = d.error === "wrong_current" ? t("config.security.error_wrong_current")
              : d.error === "too_short"      ? t("config.security.error_short")
              : d.error === "too_many_attempts" ? t("auth.error.too_many_attempts")
              : t("config.security.error_save");
    showToast(msg, "danger");
  }
}

// ── Source folder bookmarks (settings page) ───────────────────────────────
let _bookmarksSortable = null;

function _renderSettingsBookmarks(bookmarks) {
  const container = document.getElementById("settings-bookmarks-list");
  if (!container) return;

  // Destroy existing Sortable instance before replacing innerHTML
  if (_bookmarksSortable) { _bookmarksSortable.destroy(); _bookmarksSortable = null; }

  if (!bookmarks.length) {
    container.innerHTML = `<span class="text-muted small fst-italic" data-i18n="config.scan.bookmarks_empty">${t("config.scan.bookmarks_empty")}</span>`;
    return;
  }
  container.innerHTML = bookmarks.map(b => `
    <div class="badge bg-body-secondary border text-body d-flex align-items-center gap-1 py-1 px-2 font-mono"
         style="max-width:300px;overflow:hidden;cursor:grab" title="${escHtml(b)}"
         data-dossier="${escHtml(b)}">
      <i class="bi bi-grip-vertical text-muted flex-shrink-0" style="cursor:grab" title="Réordonner"></i>
      <i class="bi bi-folder2-open text-info flex-shrink-0"></i>
      <span class="text-truncate" style="max-width:220px;cursor:pointer"
            onclick="document.getElementById('src-source_folder').value=this.closest('[data-dossier]').dataset.dossier">${escHtml(b)}</span>
      <button class="btn btn-link btn-sm p-0 text-danger ms-1 flex-shrink-0"
              onclick="_settingsRemoveBookmark(this.closest('[data-dossier]').dataset.dossier)" title="Supprimer">
        <i class="bi bi-x"></i>
      </button>
    </div>`).join("");

  _initBookmarksSortable(container);
}

function _initBookmarksSortable(container) {
  if (typeof Sortable === "undefined") return;
  _bookmarksSortable = new Sortable(container, {
    animation: 150,
    ghostClass: "opacity-50",
    onEnd() {
      const newOrder = [...container.querySelectorAll("[data-dossier]")]
        .map(el => el.dataset.dossier);
      fetch("/api/settings", {
        method:  "POST",
        headers: { "Content-Type": "application/json" },
        body:    JSON.stringify({ web: { source_folder_bookmarks: newOrder } }),
      }).catch(() => {});
    },
  });
}

async function _settingsAddBookmark() {
  const path = (document.getElementById("src-source_folder")?.value || "").trim();
  if (!path) { showToast(t("jobs.toast.no_source"), "warning", "dossier"); return; }
  const res  = await fetch("/api/settings/bookmarks", {
    method:  "POST",
    headers: { "Content-Type": "application/json" },
    body:    JSON.stringify({ action: "add", path }),
  });
  const data = await res.json();
  _renderSettingsBookmarks(data.bookmarks || []);
  showToast(t("jobs.bookmark.added", path), "success");
}

async function _settingsRemoveBookmark(path) {
  const res  = await fetch("/api/settings/bookmarks", {
    method:  "POST",
    headers: { "Content-Type": "application/json" },
    body:    JSON.stringify({ action: "remove", path }),
  });
  const data = await res.json();
  _renderSettingsBookmarks(data.bookmarks || []);
}

function escHtml(s) {
  return String(s).replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

// ── RSS Categories ────────────────────────────────────────────────────────────

const _RSS_CAT_DEFS = [
  { key: "movies",             icon: "bi-film",          color: "text-primary", i18n: "config.rss_categories.cat.movies" },
  { key: "series",             icon: "bi-display",       color: "text-success", i18n: "config.rss_categories.cat.series" },
  { key: "movies_animation",   icon: "bi-stars",         color: "text-warning", i18n: "config.rss_categories.cat.movies_animation" },
  { key: "series_animation",   icon: "bi-magic",         color: "text-warning", i18n: "config.rss_categories.cat.series_animation" },
  { key: "movies_documentary", icon: "bi-camera-video",  color: "text-info",    i18n: "config.rss_categories.cat.movies_documentary" },
  { key: "series_documentary", icon: "bi-camera-reels",  color: "text-info",    i18n: "config.rss_categories.cat.series_documentary" },
];

function loadRssCategories(web) {
  const cfg = web?.rss_categories || {};
  setChk("rss-cat-enabled", !!cfg.enabled);
  _renderRssCategories(cfg.categories || {});
}

function _renderRssCategories(cats) {
  const container = document.getElementById("rss-cat-rows");
  if (!container) return;
  container.innerHTML = _RSS_CAT_DEFS.map(def => {
    const c       = cats[def.key] || {};
    const enabled = !!c.enabled;
    const name    = c.qbit_name || "";
    return `
      <div class="col-md-6 col-lg-4">
        <div class="card bg-body-secondary h-100">
          <div class="card-body d-flex flex-column gap-2 py-2 px-3">
            <div class="d-flex align-items-center gap-2">
              <i class="bi ${escHtml(def.icon)} ${escHtml(def.color)}"></i>
              <span class="fw-semibold small">${t(def.i18n)}</span>
              <div class="form-check form-switch mb-0 ms-auto">
                <input class="form-check-input" type="checkbox" id="rss-cat-${escHtml(def.key)}-enabled"
                       ${enabled ? "checked" : ""} data-bwignore="true" data-1p-ignore data-lpignore="true" autocomplete="off">
              </div>
            </div>
            <div class="input-group input-group-sm">
              <input type="text" class="form-control form-control-sm font-monospace"
                     id="rss-cat-${escHtml(def.key)}-name"
                     value="${escHtml(name)}"
                     placeholder="${t("config.rss_categories.qbit_name_placeholder")}" data-bwignore="true" data-1p-ignore data-lpignore="true" autocomplete="off">
              <span class="input-group-text p-1" id="rss-cat-${escHtml(def.key)}-status"></span>
            </div>
          </div>
        </div>
      </div>`;
  }).join("");
}

function _getRssCategoriesConfig() {
  const cats = {};
  for (const def of _RSS_CAT_DEFS) {
    const enabled  = document.getElementById(`rss-cat-${def.key}-enabled`)?.checked ?? false;
    const qbitName = (document.getElementById(`rss-cat-${def.key}-name`)?.value || "").trim();
    cats[def.key]  = { qbit_name: qbitName, enabled };
  }
  return { enabled: getChk("rss-cat-enabled"), categories: cats };
}

async function rssCatCheck() {
  const btn = document.getElementById("rss-cat-check-btn");
  if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spinner-border spinner-border-sm me-1"></span>${t("config.rss_categories.checking")}`; }
  try {
    const r = await fetch("/api/rss/categories/check");
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      showToast(d.error || t("config.rss_categories.check_error"), "danger");
      return;
    }
    const data = await r.json();
    if (data.error) showToast(data.error, "warning");

    for (const def of _RSS_CAT_DEFS) {
      const statusEl = document.getElementById(`rss-cat-${def.key}-status`);
      if (!statusEl) continue;
      const info = data.categories?.[def.key];
      if (!info) { statusEl.innerHTML = ""; continue; }
      if (!info.qbit_name) {
        statusEl.innerHTML = "";
        continue;
      }
      if (info.exists) {
        const tip = info.save_path ? ` title="${escHtml(info.save_path)}"` : "";
        statusEl.innerHTML = `<i class="bi bi-check-circle-fill text-success"${tip}></i>`;
      } else {
        statusEl.innerHTML = `<i class="bi bi-x-circle-fill text-danger" title="${t("config.rss_categories.check_missing")}"></i>`;
      }
    }
    showToast(t("config.rss_categories.check_ok"), "success");
  } catch (e) {
    showToast(t("config.rss_categories.check_error"), "danger");
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = `<i class="bi bi-patch-check me-1"></i>${t("config.rss_categories.check_btn")}`; }
  }
}

// ── Envoi automatique : branchements (après la déclaration de ``socket``) ─────
(function _initEnvoi() {
  const caseEnvoi = document.getElementById("envoi-actif");
  if (!caseEnvoi) return;
  const max = document.getElementById("envoi-max");
  const fenetre = document.getElementById("modal-envoi");

  caseEnvoi.addEventListener("change", () => {
    if (caseEnvoi.checked) return _demanderAccord();
    _envoiOccupe = true;   // couper : tout de suite, sans fenêtre
    _envoyerReglageEnvoi({ actif: false }, "config.envoi.coupe");
  });
  max.addEventListener("input", () => { max.dataset.saisi = "1"; });
  // Envoi actif : un autre maximum demande un nouvel accord
  max.addEventListener("change", () => {
    if (_envoi?.actif && _maximumSaisi() !== _envoi.max) _demanderAccord();
  });
  document.getElementById("envoi-accord-btn").addEventListener("click", _demanderAccord);

  let accepte = false;
  document.getElementById("envoi-accepter").addEventListener("click", () => {
    const accord = _envoiAccord;
    if (!accord) return;
    _envoiAccord = null;   // un seul envoi de l'accord
    accepte = true;
    _envoyerReglageEnvoi({ actif: true, accord }, "config.envoi.active");
    bootstrap.Modal.getOrCreateInstance(fenetre).hide();
  });
  fenetre.addEventListener("hidden.bs.modal", () => {
    if (!accepte) _finAccord();
    accepte = false;
  });

  // Un champ changé et pas encore enregistré bloque l'activation
  ["input", "change", "click", "keyup"].forEach(nom =>
    document.addEventListener(nom, ev => {
      // Pas sur l'interrupteur lui-même : « click » passe avant « change » et le remettrait
      if (ev.target !== caseEnvoi) _dessinerEnvoi();
    }));
  document.addEventListener("locale-changed", _dessinerEnvoi);

  if (socket) {
    socket.on("auto_scan_envoi", etat => { _envoiRang++; _recevoirEnvoi(etat); });
    socket.on("auto_scan_arret", arret => { _arretSerie = arret; _dessinerEnvoi(); });
    // À la connexion et après une coupure : l'état est gardé par le serveur
    socket.on("connect", updateAutoScanStatus);
    socket.on("disconnect", updateAutoScanStatus);
  }
  document.addEventListener("DOMContentLoaded", updateAutoScanStatus);
})();
