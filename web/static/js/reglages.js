/* ── Du message « réglage manquant » au champ de la page Config ──────────────
 *
 * Chargé sur toutes les pages (base.html), avant leurs scripts.
 * REGLAGES : nom → champ de settings.html ; le libellé du lien est « reglage.<nom> ».
 * ────────────────────────────────────────────────────────────────────────── */
"use strict";

const REGLAGES = {
  dossier:       '#src-source_folder',
  adresse:       '[data-path="TRACKER_CONFIG.Gemini_URL"]',
  cle:           '[data-path="TRACKER_CONFIG.Gemini_APIKEY"]',
  cle_refusee:   '[data-path="TRACKER_CONFIG.Gemini_APIKEY"]',   // même champ, autre libellé
  config:        '[data-path="TRACKER_CONFIG.Gemini_APIKEY"]',   // rien n'est encore réglé
  passkey:       '[data-path="TRACKER_CONFIG.Gemini_PID"]',
  pseudo:        '[data-path="TRACKER_CONFIG.Gemini_USERNAME"]',
  tmdb:          '[data-path="TRACKER_CONFIG.TMDB_APIKEY"]',
  client:        '#client-selector',
  surveille:     '[data-path="USER_PREFERENCES.WATCHER_PATH"]',
  destination:   '[data-path="USER_PREFERENCES.WATCHER_DESTINATION_PATH"]',
  doublons:      '[data-path="USER_PREFERENCES.DUPLICATE_ON"]',
  confirmation:  '#src-confirm_mode',
  auto_scan:     '#as-enabled',
  equipes:       '#new-team-tag-input',
  second_compte: '[data-path="UPLOADER_TAG.APIKEY_OTHER"]',
};

// Codes d'erreur ou de refus → réglage à ouvrir
const REGLAGE_DU_MOTIF = { cle: "cle_refusee", categorie: "adresse", inattendu: "adresse" };
const REGLAGE_DU_CLIENT = { url: "adresse", client_autre: "client", injoignable: "client", cle: "cle_refusee" };
const REGLAGE_DU_SERVICE = { source: "dossier", torrent: "client", tmdb: "tmdb", config: "config" };

/** Lien (HTML) vers le champ ; vide si ce réglage n'est pas connu. */
function lienReglage(nom, classe = "btn btn-sm btn-primary py-0") {
  if (!Object.hasOwn(REGLAGES, nom || "")) return "";
  return ` <a class="${classe}" href="/config#regler-${nom}" data-regler="${nom}" data-i18n="reglage.${nom}">${t("reglage." + nom)}</a>`;
}

/** Lien vers un champ que la CLI refuse : elle en donne le nom, sans sa section. */
function lienChamp(champ) {
  if (!/^\w+$/.test(champ || "")) return "";
  const connu = Object.keys(REGLAGES)
    .find(nom => REGLAGES[nom].toLowerCase().includes(`.${champ.toLowerCase()}"`));
  return connu ? lienReglage(connu)
    : ` <a class="btn btn-sm btn-primary py-0" href="/config#champ-${champ}" data-i18n="reglage.autre">${t("reglage.autre")}</a>`;
}

/** Page Config : le champ visé par « #regler-… » ou « #champ-… », ou null. */
function champVise(ancre) {
  const [, genre, nom] = /^#(regler|champ)-(\w+)$/.exec(ancre || "") || [];
  // Des deux clés du compte alternatif, celle qui manque (_secrets : settings.js)
  if (nom === "second_compte" && !_secrets["UPLOADER_TAG.PID_OTHER"]?.enregistre) {
    return document.querySelector('[data-path="UPLOADER_TAG.PID_OTHER"]');
  }
  if (genre === "regler") return Object.hasOwn(REGLAGES, nom) ? document.querySelector(REGLAGES[nom]) : null;
  return genre ? document.querySelector(`[data-path$=".${nom}" i]`) : null;
}

/** Ouvre la section du champ, défile jusqu'à lui et le met en évidence. */
function montrerReglage(ancre) {
  const champ = champVise(ancre);
  if (!champ) return;
  const section = champ.closest(".accordion-collapse");
  const montrer = () => {
    // Le champ peut être caché (second compte, autre client) : sa section suffit alors
    const cible = champ.offsetParent ? champ.closest(".input-group, .form-check") || champ
                                     : section?.parentElement;
    if (!cible) return;
    cible.scrollIntoView({ block: "center", behavior: "smooth" });
    document.querySelectorAll(".reglage-vise").forEach(e => e.classList.remove("reglage-vise"));
    cible.classList.add("reglage-vise");
    setTimeout(() => cible.classList.remove("reglage-vise"), 6000);
    // Clé déjà enregistrée : le champ est fermé, son bouton « Modifier » l'ouvre
    const actif = champ.disabled ? cible.querySelector(".secret-btn") : champ;
    if (champ.offsetParent) actif?.focus({ preventScroll: true });
  };
  if (!section || section.classList.contains("show")) { montrer(); return; }
  section.addEventListener("shown.bs.collapse", montrer, { once: true });
  bootstrap.Collapse.getOrCreateInstance(section, { toggle: false }).show();
}

// Déjà sur la page Config : pas de rechargement, même si l'adresse porte déjà cette ancre
document.addEventListener("click", e => {
  const lien = e.target.closest('a[href^="/config#"]');
  if (!lien || !document.getElementById("src-source_folder") || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  montrerReglage(lien.hash);
});

// ── Carte « Premiers réglages » de la page Jobs ─────────────────────────────
let _premiers = null;

function _dessinerPremiers() {
  const carte = document.getElementById("premiers-reglages");
  if (!carte) return;
  const etapes = _premiers?.etapes || [];
  const reste = etapes.filter(e => !e.fait).length;
  carte.classList.toggle("d-none", !reste);
  if (!reste) return;
  document.getElementById("premiers-reste").textContent = t("premiers.reste", reste);
  document.getElementById("premiers-liste").innerHTML = etapes.map(e => `
    <li class="d-flex flex-wrap align-items-center gap-2 py-1">
      <i class="bi ${e.fait ? "bi-check-circle-fill text-success" : "bi-circle text-warning"}" aria-hidden="true"></i>
      <span class="${e.fait ? "text-muted" : "fw-semibold"}">${t("premiers.etape." + e.nom)}</span>
      <span class="visually-hidden">${t(e.fait ? "premiers.fait" : "premiers.a_faire")}</span>
      ${e.fait ? "" : lienReglage(e.nom)}
    </li>`).join("");
}

async function chargerPremiers() {
  if (!document.getElementById("premiers-reglages")) return;
  try {
    const r = await fetch("/api/premiers-reglages");
    if (r.ok) _premiers = await r.json();
  } catch { /* la carte reste comme elle est */ }
  _dessinerPremiers();
}

document.addEventListener("DOMContentLoaded", chargerPremiers);
document.addEventListener("locale-changed", _dessinerPremiers);
// Retour par le bouton « Précédent » : la page peut sortir de la mémoire du navigateur
window.addEventListener("pageshow", e => { if (e.persisted) chargerPremiers(); });
