/* ── Résultat d'un envoi : badges et détails (cartes de job et historique) ──
 *
 * Dépend de t() (i18n.js). Tout texte venu du serveur est échappé ici.
 * ────────────────────────────────────────────────────────────────────────── */
"use strict";

const OUTCOMES = {
  en_seed:     { cls: "bg-success",           label: () => t("outcome.en_seed") },
  pas_en_seed: { cls: "bg-warning text-dark", label: () => t("outcome.pas_en_seed") },
  incertain:   { cls: "bg-warning text-dark", label: () => t("outcome.incertain") },
  erreur:      { cls: "bg-danger",            label: () => t("outcome.erreur") },
  refuse:      { cls: "bg-danger",            label: () => t("outcome.refuse") },
  doublon:     { cls: "bg-secondary",         label: () => t("outcome.doublon") },
  ignore:      { cls: "bg-secondary",         label: () => t("outcome.ignore") },
  a_confirmer: { cls: "bg-warning text-dark", label: () => t("outcome.a_confirmer") },
  inconnu:     { cls: "bg-danger",            label: () => t("outcome.inconnu") },
};
/** Peut-être en ligne : ne pas renvoyer sans vérifier. */
const OUTCOMES_A_VERIFIER = ["pas_en_seed", "incertain"];
/** Rien à faire : ni une réussite, ni une panne. */
const OUTCOMES_NEUTRES = ["doublon", "ignore", "a_confirmer"];

const _OUTCOME_HINTS = {
  pas_en_seed: () => t("outcome.hint.pas_en_seed"),
  incertain:   () => t("outcome.hint.incertain"),
};

/** Refus expliqués (même liste que ``core/refus.py``) : un motif inconnu n'ajoute rien. */
const MOTIFS = ["cle", "banni", "droits", "quota", "ip", "torrent", "fichiers", "nfo", "trop_gros",
  "categorie", "mediainfo", "nom_pris", "contenu", "maintenance", "limite", "en_cours",
  "tmdb", "titre_tmdb", "inattendu"];

function _outcomeEsc(s) {
  return String(s || "").replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

function outcomeBadgeHtml(outcome) {
  const o = OUTCOMES[outcome];
  return o
    ? `<span class="badge ${o.cls}">${_outcomeEsc(o.label())}</span>`
    : `<span class="badge bg-secondary">${_outcomeEsc(outcome)}</span>`;
}

/** Envoi incertain : prochaine vérification (ou fin) et bouton « Vérifier maintenant ». */
function verificationsHtml(verifications) {
  const liste = (verifications || []).filter(Boolean);
  return liste.map(v => {
    let etat;
    if (v.en_cours) etat = t("outcome.verif.en_cours");
    else if (v.prochaine) {
      const heure = new Date(v.prochaine * 1000).toLocaleTimeString(i18n.dateLocale(),
        { hour: "2-digit", minute: "2-digit" });
      etat = t("outcome.verif.prochaine", heure, v.numero, v.max);
    } else etat = t("outcome.verif.finie");
    const nom = liste.length > 1 ? `<span class="font-mono text-break">${_outcomeEsc(v.name)}</span>` : "";
    return `<div class="d-flex flex-wrap align-items-center gap-2 mt-1">${nom}
      <span class="badge bg-info text-dark text-wrap text-start">${_outcomeEsc(etat)}</span>
      <button type="button" class="btn btn-sm btn-outline-info py-0" data-verifier-path="${_outcomeEsc(v.path)}"
        ${v.en_cours ? "disabled" : ""}>${_outcomeEsc(t("outcome.verif.bouton"))}</button></div>`;
  }).join("");
}

document.addEventListener("click", async e => {
  const bouton = e.target.closest("[data-verifier-path]");
  if (!bouton) return;
  bouton.disabled = true;
  let message = "outcome.verif.erreur", couleur = "danger";
  try {
    const resp = await fetch("/api/history/verification", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: bouton.dataset.verifierPath }),
    });
    const data = await resp.json();
    if (data.ok) [message, couleur] = ["outcome.verif.demandee", "success"];
    else if (["en_cours", "trop_tot", "job", "absente", "limite"].includes(data.raison)) {
      [message, couleur] = [`outcome.verif.refus.${data.raison}`, "warning"];
    }
  } catch { /* message d'erreur ci-dessous */ }
  showToast(t(message), couleur);
  bouton.disabled = false;
  if (typeof refreshHistory === "function") refreshHistory(_histPage);
  else if (typeof syncJobsFromApi === "function") syncJobsFromApi();
});

/** Un message du tracker par ligne. */
function _lignesHtml(detail) {
  return String(detail || "").split("\n").filter(Boolean)
    .map(ligne => `<div class="text-muted text-break">${_outcomeEsc(ligne)}</div>`).join("");
}

/** Ce qui s'est passé, quoi faire, et les releases déjà en ligne. */
function _motifHtml(r) {
  let html = "";
  if (MOTIFS.includes(r.motif)) {
    html += `<div class="fw-semibold text-break">${_outcomeEsc(t(`outcome.motif.${r.motif}`))}</div>`
      + `<div class="text-break">${_outcomeEsc(t(`outcome.faire.${r.motif}`))}${lienReglage(REGLAGE_DU_MOTIF[r.motif])}</div>`;
  }
  return html + (r.existants || []).map(e => {
    const nom = /^https?:\/\//i.test(e.url || "")
      ? `<a href="${_outcomeEsc(e.url)}" target="_blank" rel="noopener noreferrer">${_outcomeEsc(e.name)}</a>`
      : _outcomeEsc(e.name);
    return `<div class="text-break">${_outcomeEsc(t("outcome.existant"))} ${nom}</div>`;
  }).join("");
}

/** Le nom parti au tracker, s'il diffère de celui de la ligne. */
function _nomEnvoyeHtml(r) {
  const ligne = String(r.name || "").replace(/\.(mkv|mp4|avi|ts|m2ts|m4v|mov|wmv|iso)$/i, "");
  if (!r.nom_envoye || [r.name, ligne].includes(r.nom_envoye)) return "";
  return `<div class="text-break">${_outcomeEsc(t("outcome.nom_envoye"))} `
    + `<span class="font-mono text-break">${_outcomeEsc(r.nom_envoye)}</span></div>`;
}

function _nomCorrigeHtml(r) {
  if (!r.nom_enregistre) return "";
  return `<div class="text-break" title="${_outcomeEsc((r.corrections || []).join("\n"))}">`
    + `${_outcomeEsc(t("outcome.nom_corrige"))} <span class="font-mono">${_outcomeEsc(r.nom_enregistre)}</span></div>`;
}

/** « L'envoi automatique peut la reprendre (essai 2/5) » d'un refus temporaire. */
function repriseHtml(reprise) {
  if (!reprise) return "";
  const cle = reprise.finie ? "outcome.reprise.finie" : "outcome.reprise.prochaine";
  return `<div class="fw-semibold">${_outcomeEsc(t(cle, reprise.n, reprise.max))}</div>`;
}

/** Première ligne de la raison, en clair si le refus est connu (notification). */
function outcomeRaison(outcome, detail, releases) {
  // La release qui donne son détail au job, pas une autre
  const r = (releases || []).find(x => x.outcome === outcome && x.detail);
  return MOTIFS.includes(r?.motif) ? t(`outcome.motif.${r.motif}`) : String(detail || "").split("\n")[0];
}

/** Vraie raison, puis une ligne par release s'il y en a plusieurs, puis quoi faire. */
function outcomeDetailHtml(outcome, detail, releases) {
  let html = "";
  if ((releases || []).length > 1) {
    html += releases.map(r =>
      `<div class="mt-1">${outcomeBadgeHtml(r.outcome)} <span class="font-mono text-break">${_outcomeEsc(r.name)}</span></div>`
      + _motifHtml(r) + _lignesHtml(r.detail) + _nomEnvoyeHtml(r) + _nomCorrigeHtml(r)
    ).join("");
    // La raison du job est déjà sur la ligne de sa release, sauf « interrompu… »
    if (detail && !releases.some(r => r.detail === detail)) html += _lignesHtml(detail);
  } else {
    const r = (releases || [])[0] || {};
    html += _motifHtml(r) + _lignesHtml(detail) + _nomEnvoyeHtml(r) + _nomCorrigeHtml(r);
  }
  const concernes = [outcome, ...(releases || []).map(r => r.outcome)];
  const aVerifier = OUTCOMES_A_VERIFIER.find(o => concernes.includes(o));
  if (aVerifier) {
    html += `<div class="fw-bold text-warning-emphasis">${_outcomeEsc(_OUTCOME_HINTS[aVerifier]())}</div>`;
  }
  return html;
}
