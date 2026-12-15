"""
FERMIA LAB v0.2 — projet.py (Raspberry Pi ou PC)

Role du Python :
  - USB vers l'Arduino (recoit DATA;, envoie CMD; et IA;)
  - ALIVEcode : update_doc (tableau de bord) + get_doc (verification / lecture)
  - IA (scikit-learn) : IsolationForest + regression lineaire sur la temperature
  - MediaPipe : gestes de la main
  - Tableau de bord tactile (dashboard.py) : http://IP:8080, IA score qualite + apprentissage thermique
  - NOUVEAU v0.2 : badge RFID RC-522 (acces au labo) + journal des evenements + statistiques
  - Pompe : circule pendant la chauffe et vide le bain a la fin ; remplissage a la main

Lancer :  python projet.py
L'Arduino garde la regulation temps reel. Le Python commande, analyse et enregistre.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import serial
from serial.tools import list_ports
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

# =============================================================================
# REGLAGES
# =============================================================================
ROOT = Path(__file__).resolve().parent
CAPTURES = ROOT / "captures"
DONNEES = ROOT / "donnees"
CAPTURES.mkdir(exist_ok=True)
DONNEES.mkdir(exist_ok=True)
FICHIER_BADGES = ROOT / "badges.txt"
FICHIER_JOURNAL = DONNEES / "journal.jsonl"
FICHIER_STATS = DONNEES / "stats_jours.json"
FICHIER_THERMIQUE = DONNEES / "thermique.json"
DASH_HOTE = os.environ.get("FERMIA_DASH_HOST", "0.0.0.0")
DASH_PORT = int(os.environ.get("FERMIA_DASH_PORT", "8080"))

ALIOT_OBJ = os.environ.get("ALIOT_OBJ", "fermia")
FRAMES_GESTE = 6                     # un geste doit tenir 6 images pour etre execute
AFFICHE_TOUTES_LES_S = 10.0
RFID_ANTI_REBOND_S = 3.0             # meme carte ignoree pendant 3 s
HYST_IA = 0.5                        # ecart sous lequel on ne calcule pas d'heure d'arrivee

PROFILS_CYCLE = ["YAOURT", "BIERE", "PATE", "TERRE", "DEMO"]
PELTIER_CYCLE = ["OFF", "HEAT", "COOL"]
DUREES_CIBLE_H = {"YAOURT": 8.0, "BIERE": 168.0, "PATE": 1.5, "TERRE": 24.0, "DEMO": 0.1}
CONSIGNES = {"YAOURT": 42.0, "BIERE": 19.0, "PATE": 27.0, "TERRE": 25.0, "DEMO": 18.0}

COMMANDES = {
    "yaourt": "CMD;PROFILE=YAOURT", "yogurt": "CMD;PROFILE=YAOURT",
    "biere": "CMD;PROFILE=BIERE", "bierre": "CMD;PROFILE=BIERE", "beer": "CMD;PROFILE=BIERE",
    "pate": "CMD;PROFILE=PATE", "terre": "CMD;PROFILE=TERRE", "demo": "CMD;PROFILE=DEMO",
    "chauffer": "CMD;PELTIER=HEAT", "heat": "CMD;PELTIER=HEAT",
    "refroidir": "CMD;PELTIER=COOL", "cool": "CMD;PELTIER=COOL",
    "auto": "CMD;MODE=AUTO", "manuel": "CMD;MODE=MANUAL", "manual": "CMD;MODE=MANUAL",
    "ouvrir": "CMD;UNLOCK", "open": "CMD;UNLOCK", "fermer": "CMD;LOCK", "lock": "CMD;LOCK",
    "fini": "CMD;DONE",
    "airmauvais": "CMD;AIR=600", "airbon": "CMD;AIR=100", "airauto": "CMD;AIR=AUTO",
    "von": "CMD;FAN=1", "voff": "CMD;FAN=0", "vauto": "CMD;FAN=AUTO",
    "pon": "CMD;PUMP=1", "poff": "CMD;PUMP=0", "pauto": "CMD;PUMP=AUTO",
    "silence": "CMD;BUZZER=0", "bipoff": "CMD;BUZZER=0", "buzzer_auto": "CMD;BUZZER=AUTO",
}

AIDE = """
Commandes :
  yaourt / biere / pate / terre / demo     profil
  chauffer / refroidir / stop / auto       climat (stop = Peltier + ventilo off)
  sp 30                                    consigne perso (4 a 45 C)
  von / voff / vauto                       ventilo
  pon / poff / pauto                       pompe (jamais sans eau)
  silence / buzzer_auto                    buzzer
  ouvrir / fermer                          labo (comme un badge)
  badge <uid>                              simuler un badge (test sans lecteur)
  ajouter_badge <nom>                      le prochain badge lu est autorise
  badges / journal / stats                 listes et statistiques
  verifier                                 relit ALIVEcode (get_doc) et compare
  rapport                                  compte rendu IA
  photo / fini / aide / quit
Gestes :
  poing = ventilo off   1 doigt = ventilo on   pouce = buzzer off
  2 doigts = froid   3 doigts = chaud   main ouverte = stop
"""

# =============================================================================
# ETAT PARTAGE (tous les threads lisent / ecrivent ici, protege par un verrou)
# =============================================================================
etat = {
    "temp": None, "sp": None, "mode": "AUTO", "peltier": "OFF",
    "fan": 0, "pump": 0, "air": None, "aq": "--",
    "water": None, "wet": 1,
    "profile": "YAOURT", "ok": 0, "lock": 1, "done": 0, "buzz": 0, "lcd": "",
    "connected": False,
    "geste": "AUCUN", "geste_confirme": "AUCUN",
    "ia_etat": "APPRENTISSAGE", "ia_pente": 0.0, "ia_pred_10m": None, "ia_eta_min": None,
    "ia_reco": "", "ia_rapport": "",
    "ia_score": None, "ia_grade": "--", "ia_progres": 0.0, "ia_restant_min": None,
    "ia_vit_chauffe": None, "ia_vit_froid": None, "ia_sante_chauffe": None, "ia_sante_froid": None,
    "ia_eta_appris": None, "ia_details": {},
    "dernier_acces": "aucun",
}
etat_lock = threading.RLock()
print_lock = threading.Lock()
arduino = None
arduino_lock = threading.Lock()
iot = None
iot_lock = threading.Lock()
stop_event = threading.Event()
camera_kind = "sim"
camera = None
camera_lock = threading.Lock()
erreur_mediapipe = ""
labo_voulu_ouvert = False            # retenu pour re-ouvrir si l'Uno redemarre (ouverture du port USB)
_t_affichage = 0.0
_cle_etat = ""


def log(message: str) -> None:
    with print_lock:
        print(message, flush=True)


# =============================================================================
# JOURNAL + STATISTIQUES (fonctionnalite creative n°1, avec le badge)
# =============================================================================
class Journal:
    """Evenements (badges, profils, fins, alertes) + statistiques par jour, sauvegardes sur disque."""

    def __init__(self, fichier_evts: Path, fichier_stats: Path):
        self.fichier_evts = fichier_evts
        self.fichier_stats = fichier_stats
        self.lock = threading.RLock()
        self.evenements: list[dict] = []
        self.jours: dict[str, dict] = {}
        self._t_derniere_mesure: float | None = None
        self._t_sauvegarde = 0.0
        self._charger()

    def _charger(self) -> None:
        if self.fichier_evts.exists():
            for ligne in self.fichier_evts.read_text(encoding="utf-8").splitlines()[-2000:]:
                try:
                    self.evenements.append(json.loads(ligne))
                except json.JSONDecodeError:
                    pass
        if self.fichier_stats.exists():
            try:
                self.jours = json.loads(self.fichier_stats.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.jours = {}

    @staticmethod
    def _jour(dt: datetime | None = None) -> str:
        return (dt or datetime.now()).strftime("%Y-%m-%d")

    def _stats_jour(self, jour: str) -> dict:
        return self.jours.setdefault(jour, {
            "temp_somme": 0.0, "temp_n": 0, "temp_min": None, "temp_max": None,
            "chauffe_s": 0.0, "froid_s": 0.0,
            "badges_ok": 0, "badges_refuses": 0, "ouvertures": 0,
            "fermentations": 0, "profils": 0, "alertes_ia": 0, "eau_basse": 0,
        })

    def ajouter(self, type_evt: str, detail: str = "") -> None:
        maintenant = datetime.now()
        evt = {"ts": maintenant.isoformat(timespec="seconds"), "type": type_evt, "detail": detail}
        compteurs = {
            "BADGE_OK": "badges_ok", "BADGE_REFUSE": "badges_refuses", "OUVERTURE": "ouvertures",
            "FIN": "fermentations", "PROFIL": "profils", "ALERTE_IA": "alertes_ia",
            "EAU_BASSE": "eau_basse",
        }
        with self.lock:
            self.evenements.append(evt)
            if type_evt in compteurs:
                self._stats_jour(self._jour(maintenant))[compteurs[type_evt]] += 1
            with self.fichier_evts.open("a", encoding="utf-8") as f:
                f.write(json.dumps(evt, ensure_ascii=False) + "\n")
            self.sauvegarder()
        log(f"[JOURNAL] {maintenant:%H:%M:%S} {type_evt} {detail}")

    def mesure(self, temp: float | None, peltier: str) -> None:
        """Appelee a chaque DATA; : moyenne / min / max T et temps de chauffe / froid."""
        t = time.time()
        with self.lock:
            dt = 0.0 if self._t_derniere_mesure is None else min(t - self._t_derniere_mesure, 30.0)
            self._t_derniere_mesure = t
            s = self._stats_jour(self._jour())
            if temp is not None:
                s["temp_somme"] += temp
                s["temp_n"] += 1
                s["temp_min"] = temp if s["temp_min"] is None else min(s["temp_min"], temp)
                s["temp_max"] = temp if s["temp_max"] is None else max(s["temp_max"], temp)
            if peltier == "HEAT":
                s["chauffe_s"] += dt
            elif peltier == "COOL":
                s["froid_s"] += dt
            if t - self._t_sauvegarde > 60:
                self.sauvegarder()

    def sauvegarder(self) -> None:
        with self.lock:
            self._t_sauvegarde = time.time()
            self.fichier_stats.write_text(json.dumps(self.jours, indent=1), encoding="utf-8")

    def resume(self, nb_jours: int) -> dict:
        """Somme des nb_jours derniers jours (1 = aujourd'hui, 7 = semaine)."""
        total = {k: 0 for k in ("chauffe_s", "froid_s", "badges_ok", "badges_refuses",
                                "ouvertures", "fermentations", "profils", "alertes_ia", "eau_basse")}
        temp_somme, temp_n, mins, maxs = 0.0, 0, [], []
        with self.lock:
            for i in range(nb_jours):
                jour = self._jour(datetime.now() - timedelta(days=i))
                s = self.jours.get(jour)
                if not s:
                    continue
                for k in total:
                    total[k] += s.get(k, 0)
                temp_somme += s["temp_somme"]
                temp_n += s["temp_n"]
                if s["temp_min"] is not None:
                    mins.append(s["temp_min"])
                    maxs.append(s["temp_max"])
        total["temp_moy"] = round(temp_somme / temp_n, 2) if temp_n else None
        total["temp_min"] = min(mins) if mins else None
        total["temp_max"] = max(maxs) if maxs else None
        for k in ("chauffe_s", "froid_s"):
            total[k.replace("_s", "_min")] = round(total.pop(k) / 60, 1)
        return total

    def derniers(self, n: int = 8) -> list[str]:
        with self.lock:
            return [f"{e['ts'][11:16]} {e['type']} {e['detail']}".strip() for e in self.evenements[-n:]]

    def total_fermentations(self) -> int:
        with self.lock:
            return sum(s.get("fermentations", 0) for s in self.jours.values())


journal = Journal(FICHIER_JOURNAL, FICHIER_STATS)


# =============================================================================
# IA (iteration 4, amelioree en v0.2)
# =============================================================================
class AnalyseurFermiaIA:
    """
    1) Regression lineaire sur les 10 dernieres minutes -> pente (C/min), prevision a 10 min,
       temps estime avant d'atteindre la consigne.
    2) IsolationForest -> comportement anormal.
       v0.2 : on n'apprend plus la temperature brute (42, 19...) mais l'ECART a la consigne,
       la pente et le sens du Peltier. Ca marche pour tous les profils, et ca detecte
       "le Peltier chauffe mais la temperature ne monte pas" (panne 12 V / L298N).
    3) Regle de securite en plus du modele : Peltier actif depuis 3 min sans effet = anomalie.
    """

    FENETRE_S = 600
    MIN_DUREE_S = 120
    MIN_POINTS = 8

    def __init__(self, tolerance: float = 1.5):
        self.tolerance = tolerance
        self.historique: deque[tuple[float, float]] = deque()
        self._regime = None
        self._depuis_anomalie = None
        self.details: dict = {}
        rng = np.random.default_rng(42)
        n = 400
        chauffe = np.column_stack([rng.uniform(-25, -0.3, n), rng.uniform(0.02, 0.8, n), np.ones(n)])
        froid = np.column_stack([rng.uniform(0.3, 25, n), rng.uniform(-0.8, -0.02, n), -np.ones(n)])
        repos = np.column_stack([rng.uniform(-1, 1, n), rng.normal(0, 0.03, n), np.zeros(n)])
        self.donnees_normales = np.vstack([chauffe, froid, repos])
        self.modele = IsolationForest(n_estimators=150, contamination=0.02, random_state=42)
        self.modele.fit(self._mettre_a_echelle(self.donnees_normales))

    @staticmethod
    def _mettre_a_echelle(x: np.ndarray) -> np.ndarray:
        x = np.array(x, dtype=float)
        return np.column_stack([x[:, 0] / 10.0, x[:, 1] * 20.0, x[:, 2]])

    def _pente(self) -> tuple[float, float | None]:
        t = np.array([p[0] for p in self.historique])
        y = np.array([p[1] for p in self.historique])
        t_min = ((t - t[0]) / 60.0).reshape(-1, 1)
        reg = LinearRegression().fit(t_min, y)
        pente = float(reg.coef_[0])
        pred = float(reg.predict(np.array([[t_min[-1][0] + 10.0]]))[0])
        return round(pente, 3), round(pred, 2)

    def analyser(self, temp, sp, peltier: str, profil: str) -> dict:
        if temp is None:
            return {"etat": "ATTENTE_SONDE", "pente": 0.0, "pred_10m": None, "eta_min": None,
                    "reco": "En attente de la sonde de temperature."}
        cible = float(sp) if sp is not None else CONSIGNES.get(profil, 22.0)
        sens = {"HEAT": 1, "COOL": -1}.get(peltier.upper(), 0)
        maintenant = time.time()

        regime = (profil, round(cible, 1), sens)
        if regime != self._regime:            # nouveau profil / consigne / sens : on repart a zero
            self._regime = regime
            self.historique.clear()
            self._depuis_anomalie = None
        self.historique.append((maintenant, float(temp)))
        while self.historique and maintenant - self.historique[0][0] > self.FENETRE_S:
            self.historique.popleft()

        ecart = float(temp) - cible
        duree = self.historique[-1][0] - self.historique[0][0]
        self.details = {"ecart": round(ecart, 2), "pente": 0.0, "sens": sens, "score": None,
                        "points": len(self.historique), "duree_s": int(duree)}
        if duree < self.MIN_DUREE_S or len(self.historique) < self.MIN_POINTS:
            etat_ia = "NORMAL" if abs(ecart) <= self.tolerance else "APPRENTISSAGE"
            return {"etat": etat_ia, "pente": 0.0, "pred_10m": None, "eta_min": None,
                    "reco": f"Collecte des mesures ({int(duree)} s / {self.MIN_DUREE_S} s)."}

        pente, pred = self._pente()
        eta = None
        if abs(ecart) > HYST_IA and pente != 0 and (ecart * pente) < 0:
            eta = round(abs(ecart / pente), 1)

        anomalie = False
        if profil != "DEMO":                   # en DEMO la temperature est simulee (trop rapide)
            x = self._mettre_a_echelle(np.array([[ecart, pente, sens]]))
            anomalie = int(self.modele.predict(x)[0]) == -1
            self.details["score"] = round(float(self.modele.decision_function(x)[0]), 3)
        self.details["pente"] = pente

        bloque = sens != 0 and abs(ecart) > self.tolerance and pente * sens <= 0.005 and duree >= 180
        if (anomalie or bloque) and sens != 0 and pente * sens <= 0.005:
            nom = "chauffe" if sens > 0 else "refroidit"
            etat_ia = "ANOMALIE"
            effet = "ne monte pas" if sens > 0 else "ne descend pas"
            reco = (f"Le Peltier {nom} mais la T {effet} ({pente:+.3f} C/min) : "
                    "verifier 12 V, masse commune, jumper ENA du L298N, fils OUT1/OUT2.")
        elif anomalie and sens != 0 and pente * sens < 0.05:
            etat_ia = "ANOMALIE"
            reco = (f"Le Peltier agit trop lentement ({pente:+.3f} C/min, ~{abs(pente) * 60:.1f} C/h) : "
                    "L298N trop faible pour le Peltier ? couvercle ouvert ?")
        elif anomalie:
            etat_ia = "ANOMALIE"
            reco = f"Comportement inhabituel ({profil}, ecart {ecart:+.1f} C, pente {pente:+.3f}) : verifier sonde et Peltier."
        elif abs(pred - cible) > self.tolerance and abs(pred - cible) > abs(ecart) + 0.3:
            etat_ia = "DERIVE"
            reco = f"S'eloigne de la consigne : prevu {pred:.1f} C dans 10 min (cible {cible:.1f} C)."
        elif abs(ecart) > self.tolerance:
            etat_ia = "EN_ROUTE"
            reco = (f"Vers {cible:.1f} C, arrivee estimee dans {eta:.0f} min." if eta
                    else f"Ecart {ecart:+.1f} C, la regulation agit.")
        else:
            etat_ia = "NORMAL"
            reco = f"{profil} stable a {temp:.1f} C (cible {cible:.1f} C)."
        return {"etat": etat_ia, "pente": pente, "pred_10m": pred, "eta_min": eta, "reco": reco}


class SuiviFermentation:
    """
    IA n°1 — SCORE DE QUALITE + PROGRES : note la fermentation de 0 a 100 en direct.
    Score = temps passe dans la plage (65 %) + stabilite de la T sur 30 min (25 %) + absence d'anomalies (10 %).
    Progres = temps cumule DANS la plage / duree cible du profil (yaourt 8 h, pate 1 h 30...).
    Le chrono ne tourne que si la T est bonne : une panne repousse l'heure de fin.
    """

    def __init__(self):
        self.profil = None
        self.reset(None)

    def reset(self, profil) -> None:
        self.profil = profil
        self.debut = time.time()
        self.dans_plage_s = self.total_s = self.anomalie_s = 0.0
        self.recent: deque[tuple[float, float]] = deque()
        self._t_prec = None

    def maj(self, temp, cible, profil: str, etat_ia: str, fini: bool, tolerance: float = 1.5) -> dict:
        now = time.time()
        if profil != self.profil:
            self.reset(profil)
        dt = 0.0 if self._t_prec is None else min(now - self._t_prec, 30.0)
        self._t_prec = now
        if temp is not None and cible is not None and not fini:
            ecart = float(temp) - float(cible)
            self.total_s += dt
            if abs(ecart) <= tolerance:
                self.dans_plage_s += dt
            if etat_ia == "ANOMALIE":
                self.anomalie_s += dt
            self.recent.append((now, ecart))
            while self.recent and now - self.recent[0][0] > 1800:
                self.recent.popleft()
        cible_s = DUREES_CIBLE_H.get(profil, 8.0) * 3600
        progres = min(1.0, self.dans_plage_s / cible_s)
        if self.total_s < 60 or len(self.recent) < 5:
            return {"score": None, "grade": "--", "progres": round(progres, 3), "restant_min": None,
                    "dans_plage_pct": None, "stabilite": None, "ecart_type": None}
        ratio = self.dans_plage_s / self.total_s
        ecarts = np.array([e for _, e in self.recent])
        std = float(np.std(ecarts))
        stabilite = max(0.0, 1.0 - std / 3.0)
        propre = 1.0 - min(1.0, 5.0 * self.anomalie_s / self.total_s)
        score = int(round(100 * (0.65 * ratio + 0.25 * stabilite + 0.10 * propre)))
        grade = "EXCELLENT" if score >= 85 else "BON" if score >= 65 else "MOYEN" if score >= 40 else "FAIBLE"
        restant = None if fini else round(max(0.0, cible_s - self.dans_plage_s) / 60.0, 1)
        return {"score": score, "grade": grade, "progres": round(progres, 3), "restant_min": restant,
                "dans_plage_pct": round(100 * ratio), "stabilite": round(100 * stabilite),
                "ecart_type": round(std, 2)}


class ApprentissageThermique:
    """
    IA n°2 — APPRENTISSAGE THERMIQUE : l'IA apprend la vitesse reelle de CHAUFFE et de REFROIDISSEMENT
    de TON labo (C/min, moyenne glissante) et la garde sur disque. Elle sert a :
      - donner une heure d'arrivee des la 1re seconde (sans attendre 2 min de mesures) ;
      - juger la SANTE du Peltier : vitesse actuelle / vitesse de reference (apprise au debut).
        Sous 50 % : alerte "Peltier / dissipateur / couvercle a verifier" avant la panne complete.
    """
    ALPHA = 0.15
    PAS_S = 30.0
    N_REFERENCE = 20

    def __init__(self, fichier: Path):
        self.fichier = fichier
        self.v = {"HEAT": None, "COOL": None}
        self.ref = {"HEAT": None, "COOL": None}
        self.n = {"HEAT": 0, "COOL": 0}
        self._t = {"HEAT": 0.0, "COOL": 0.0}
        self._t_sauve = 0.0
        if fichier.exists():
            try:
                d = json.loads(fichier.read_text(encoding="utf-8"))
                for k in self.v:
                    self.v[k], self.ref[k], self.n[k] = d["v"].get(k), d["ref"].get(k), d["n"].get(k, 0)
            except (json.JSONDecodeError, KeyError, AttributeError):
                pass

    def observer(self, peltier: str, pente: float, ecart: float, tolerance: float) -> None:
        sens = peltier.upper()
        if sens not in self.v or abs(ecart) <= 2 * tolerance:
            return
        signe = 1 if sens == "HEAT" else -1
        if pente * signe <= 0.005 or time.time() - self._t[sens] < self.PAS_S:
            return
        self._t[sens] = time.time()
        vit = abs(pente)
        self.v[sens] = vit if self.v[sens] is None else (1 - self.ALPHA) * self.v[sens] + self.ALPHA * vit
        self.n[sens] += 1
        if self.ref[sens] is None and self.n[sens] >= self.N_REFERENCE:
            self.ref[sens] = self.v[sens]
        if time.time() - self._t_sauve > 60:
            self.sauvegarder()

    def sauvegarder(self) -> None:
        self._t_sauve = time.time()
        self.fichier.write_text(json.dumps({"v": self.v, "ref": self.ref, "n": self.n}, indent=1),
                                encoding="utf-8")

    def eta_min(self, ecart: float, tolerance: float) -> float | None:
        if abs(ecart) <= tolerance:
            return None
        v = self.v["HEAT" if ecart < 0 else "COOL"]
        return round((abs(ecart) - tolerance) / v, 1) if v else None

    def sante(self, sens: str) -> int | None:
        if self.v[sens] and self.ref[sens]:
            return int(round(100 * self.v[sens] / self.ref[sens]))
        return None


analyseur_ia = AnalyseurFermiaIA()
suivi_fermentation = SuiviFermentation()
thermique = ApprentissageThermique(FICHIER_THERMIQUE)
_sante_alertee = {"HEAT": False, "COOL": False}
_dernier_etat_ia = ""
_compteur_ia = {"total": 0, "alertes": 0}


def executer_analyse_ia() -> None:
    global _dernier_etat_ia
    with etat_lock:
        temp, sp, peltier, profil, fini = etat["temp"], etat["sp"], etat["peltier"], etat["profile"], etat["done"]
    res = analyseur_ia.analyser(temp, sp, peltier, profil)
    cible = float(sp) if sp is not None else CONSIGNES.get(profil, 22.0)
    ecart = None if temp is None else float(temp) - cible
    tol = analyseur_ia.tolerance
    if ecart is not None:
        thermique.observer(peltier, res["pente"], ecart, tol)
    qualite = suivi_fermentation.maj(temp, cible, profil, res["etat"], bool(fini), tol)
    eta_appris = thermique.eta_min(ecart, tol) if ecart is not None else None
    _compteur_ia["total"] += 1
    if res["etat"] in ("ANOMALIE", "DERIVE"):
        _compteur_ia["alertes"] += 1
    rapport = (f"[{datetime.now():%H:%M:%S}] {profil} T={temp} cible={sp} pente={res['pente']} C/min "
               f"prev10m={res['pred_10m']} IA={res['etat']} score={qualite['score']} "
               f"alertes={_compteur_ia['alertes']}/{_compteur_ia['total']} | {res['reco']}")
    with etat_lock:
        etat["ia_etat"] = res["etat"]
        etat["ia_pente"] = res["pente"]
        etat["ia_pred_10m"] = res["pred_10m"]
        etat["ia_eta_min"] = res["eta_min"]
        etat["ia_reco"] = res["reco"]
        etat["ia_rapport"] = rapport
        etat["ia_score"], etat["ia_grade"] = qualite["score"], qualite["grade"]
        etat["ia_progres"], etat["ia_restant_min"] = qualite["progres"], qualite["restant_min"]
        etat["ia_vit_chauffe"], etat["ia_vit_froid"] = thermique.v["HEAT"], thermique.v["COOL"]
        etat["ia_sante_chauffe"], etat["ia_sante_froid"] = thermique.sante("HEAT"), thermique.sante("COOL")
        etat["ia_eta_appris"] = eta_appris
        etat["ia_details"] = dict(analyseur_ia.details, **{
            k: qualite[k] for k in ("dans_plage_pct", "stabilite", "ecart_type")})
    for sens, nom in (("HEAT", "chauffe"), ("COOL", "refroidissement")):
        sante = thermique.sante(sens)
        if sante is not None and sante < 50 and not _sante_alertee[sens]:
            _sante_alertee[sens] = True
            journal.ajouter("ALERTE_IA", f"Peltier faible en {nom} : {sante} % de la vitesse de reference")
        elif sante is not None and sante >= 65:
            _sante_alertee[sens] = False
    if res["etat"] != _dernier_etat_ia:
        if res["etat"] in ("ANOMALIE", "DERIVE"):
            journal.ajouter("ALERTE_IA", f"{res['etat']} : {res['reco']}")
        _dernier_etat_ia = res["etat"]
        envoyer(f"IA;STATE={res['etat']}")


# =============================================================================
# USB ARDUINO
# =============================================================================
def _port_interdit(nom: str, desc: str = "") -> bool:
    texte = f"{nom} {desc}".lower()
    return any(x in texte for x in ("debug-console", "debugconsole", "bluetooth", "incoming", "wlan", "bthe"))


def trouver_port() -> str | None:
    force = os.environ.get("ARDUINO_PORT")
    if force and not _port_interdit(force):
        return force
    if Path("/dev").exists():
        for motif in ("ttyACM*", "ttyUSB*", "cu.usbmodem*", "cu.usbserial*", "cu.wchusbserial*"):
            for chemin in sorted(Path("/dev").glob(motif)):
                if not _port_interdit(str(chemin)):
                    return str(chemin)
    bons = []
    for port in list_ports.comports():
        nom, desc = port.device or "", port.description or ""
        if _port_interdit(nom, desc):
            continue
        texte = f"{nom} {desc}".lower()
        if any(x in texte for x in ("arduino", "ch340", "usbserial", "usbmodem", "cp210", "ttyacm", "ttyusb")):
            bons.append(nom)
        elif sys.platform == "win32" and nom.upper().startswith("COM"):
            bons.append(nom)
    return bons[0] if bons else None


def envoyer(commande: str) -> bool:
    with arduino_lock:
        if arduino is None:
            return False
        try:
            arduino.write((commande.strip() + "\n").encode("utf-8"))
            arduino.flush()
            return True
        except (serial.SerialException, OSError) as exc:
            log(f"Erreur envoi Arduino : {exc}")
            return False


def valeur_ou_nc(brut: str):
    t = brut.strip().lower()
    if t in ("nc", "--", ""):
        return None
    try:
        return float(t)
    except ValueError:
        return None


def ligne_etat() -> str:
    with etat_lock:
        t, sp = etat["temp"], etat["sp"]
        temp = f"{t:5.2f} C" if t is not None else "  --  C"
        cons = f"{sp:5.2f} C" if sp is not None else "  --  C"
        eau = "--" if etat["water"] is None else f"{'OK' if etat['wet'] else 'BASSE'} {etat['water']}"
        return (
            f"[{'Arduino' if etat['connected'] else 'SIMU'}] {'FERME ' if etat['lock'] else 'OUVERT'}"
            f"{' FINI' if etat['done'] else ''} | T={temp} | consigne={cons} | {etat['mode']:6} | "
            f"{etat['peltier']:4} | ventilo={'ON ' if etat['fan'] else 'OFF'} | pompe={'ON ' if etat['pump'] else 'OFF'} | air={etat['aq']} {etat['air'] or '--'} | "
            f"eau={eau} | {etat['profile']} | IA={etat['ia_etat']}"
        )


def detecter_evenements(avant: dict, apres: dict) -> None:
    """Compare deux etats successifs et note les changements importants dans le journal."""
    if not avant.get("connected"):
        return
    if apres["profile"] != avant["profile"]:
        journal.ajouter("PROFIL", f"{avant['profile']} -> {apres['profile']}")
    if apres["done"] and not avant["done"]:
        journal.ajouter("FIN", f"fermentation {apres['profile']} terminee")
    if not apres["wet"] and avant["wet"]:
        journal.ajouter("EAU_BASSE", f"bain-marie bas ({apres['water']}) : remplir a la main")
    if apres["wet"] and not avant["wet"]:
        journal.ajouter("EAU_OK", f"bain-marie rempli ({apres['water']})")
    if apres["ok"] == 0 and avant["ok"] == 1:
        journal.ajouter("SONDE_HS", "sonde DS18B20 deconnectee")


def parser_ligne(ligne: str) -> None:
    if not ligne.startswith("DATA;"):
        return
    corps, _, lcd = ligne.partition(";lcd=")
    parties = dict(re.findall(r"([a-z]+)=([^;]+)", corps.lower()))
    with etat_lock:
        avant = dict(etat)
        if "temp" in parties:
            etat["temp"] = valeur_ou_nc(parties["temp"])
        if "sp" in parties:
            etat["sp"] = valeur_ou_nc(parties["sp"])
        for cle in ("mode", "peltier", "aq", "profile"):
            if cle in parties:
                etat[cle] = parties[cle].upper()
        for cle in ("fan", "pump", "wet", "ok", "lock", "done", "buzz"):
            if cle in parties:
                v = valeur_ou_nc(parties[cle])
                etat[cle] = int(v) if v is not None else etat[cle]
        for cle in ("air", "water"):
            if cle in parties:
                v = valeur_ou_nc(parties[cle])
                etat[cle] = None if v is None else int(v)
        if lcd:
            etat["lcd"] = " ".join(lcd.split())
        etat["connected"] = True
        apres = dict(etat)
    detecter_evenements(avant, apres)
    journal.mesure(apres["temp"], apres["peltier"])
    executer_analyse_ia()

    global _t_affichage, _cle_etat
    with etat_lock:
        cle = "|".join(str(etat[k]) for k in (
            "profile", "mode", "peltier", "fan", "pump", "lock", "done", "aq", "wet", "ia_etat"))
    if cle != _cle_etat or time.time() - _t_affichage >= AFFICHE_TOUTES_LES_S:
        _t_affichage, _cle_etat = time.time(), cle
        log(ligne_etat())
        pousser_aliot()


def boucle_serie() -> None:
    global arduino, _dernier_etat_ia
    while not stop_event.is_set():
        port = trouver_port()
        if not port:
            with etat_lock:
                etat["connected"] = False
            time.sleep(2)
            continue
        try:
            ser = serial.Serial(port, 9600, timeout=1)
            time.sleep(2)                       # l'Uno redemarre quand on ouvre le port
            with arduino_lock:
                arduino = ser
            log(f"Arduino connecte sur {port}")
            _dernier_etat_ia = ""               # renvoyer l'etat IA a l'Uno
            if labo_voulu_ouvert:               # l'Uno redemarre verrouille : on re-ouvre
                envoyer("CMD;UNLOCK")
            while not stop_event.is_set():
                ligne = ser.readline().decode("utf-8", errors="ignore").strip()
                if ligne:
                    parser_ligne(ligne)
        except Exception as exc:
            log(f"Serie : {exc}")
            with arduino_lock:
                arduino = None
            with etat_lock:
                etat["connected"] = False
            time.sleep(2)


def appliquer_local(commande: str) -> None:
    """Sans Arduino : on imite sa reponse pour pouvoir faire la demo / tester l'interface."""
    with etat_lock:
        avant = dict(etat)
        if "PROFILE=" in commande:
            profil = commande.split("PROFILE=", 1)[1].split(";")[0].strip()
            etat.update(profile=profil, sp=CONSIGNES.get(profil, etat["sp"]), mode="AUTO", done=0)
        elif "PELTIER=" in commande:
            p = commande.split("PELTIER=", 1)[1].split(";")[0].strip()
            etat.update(peltier=p, mode="MANUAL", fan=0 if p == "OFF" else 1)
        elif "MODE=AUTO" in commande:
            etat["mode"] = "AUTO"
        elif "MODE=MANUAL" in commande:
            etat.update(mode="MANUAL", peltier="OFF")
        elif "UNLOCK" in commande:
            etat["lock"] = 0
        elif "LOCK" in commande:
            etat.update(lock=1, peltier="OFF", fan=0, pump=0)
        elif "DONE" in commande:
            etat.update(done=1, peltier="OFF")
        elif "FAN=" in commande:
            etat["fan"] = 0 if ("FAN=0" in commande or "AUTO" in commande) else 1
        elif "PUMP=" in commande:
            etat["pump"] = 1 if "PUMP=1" in commande else 0
        elif "BUZZER=" in commande:
            etat["buzz"] = 1 if "BUZZER=1" in commande else 0
        elif "SP=" in commande:
            etat["sp"] = float(commande.split("SP=", 1)[1])
        if etat["temp"] is None:
            etat["temp"] = 20.0
        apres = dict(etat)
    detecter_evenements(dict(avant, connected=True), apres)


def envoyer_ou_simuler(commande: str, afficher: bool = True) -> None:
    if envoyer(commande):
        if afficher:
            log(f"Envoye a l'Arduino : {commande}")
        return
    appliquer_local(commande)
    executer_analyse_ia()
    if afficher:
        log(f"Pas d'Arduino — simulation : {commande}")
        log(ligne_etat())
    pousser_aliot()


def envoyer_plusieurs(commandes: list[str]) -> None:
    for c in commandes:
        envoyer_ou_simuler(c)


def arreter_climat() -> None:
    envoyer_plusieurs(["CMD;MODE=MANUAL", "CMD;PELTIER=OFF", "CMD;FAN=0"])


# =============================================================================
# BADGE RFID RC-522 (fonctionnalite creative n°2) — branche sur le Raspberry Pi (SPI, 3,3 V)
# =============================================================================
_inscription_nom: str | None = None
_badges_lock = threading.Lock()


def charger_badges() -> dict[str, str]:
    badges = {}
    if FICHIER_BADGES.exists():
        for ligne in FICHIER_BADGES.read_text(encoding="utf-8").splitlines():
            ligne = ligne.split("#", 1)[0].strip()
            if ligne:
                uid, _, nom = ligne.partition(" ")
                badges[uid.strip()] = nom.strip() or "inconnu"
    return badges


def ajouter_badge(uid: str, nom: str) -> None:
    with _badges_lock:
        nouveau = not FICHIER_BADGES.exists()
        with FICHIER_BADGES.open("a", encoding="utf-8") as f:
            if nouveau:
                f.write("# UID nom   (une carte par ligne)\n")
            f.write(f"{uid} {nom}\n")


def ouvrir_labo(ouvrir: bool, qui: str) -> None:
    global labo_voulu_ouvert
    labo_voulu_ouvert = ouvrir
    envoyer_ou_simuler("CMD;UNLOCK" if ouvrir else "CMD;LOCK")
    journal.ajouter("OUVERTURE" if ouvrir else "FERMETURE", qui)


def traiter_badge(uid: str) -> None:
    global _inscription_nom
    heure = datetime.now().strftime("%H:%M")
    if _inscription_nom:
        nom, _inscription_nom = _inscription_nom, None
        ajouter_badge(uid, nom)
        envoyer("CMD;BIP=OK")
        journal.ajouter("BADGE_AJOUTE", f"{nom} ({uid})")
        return
    badges = charger_badges()
    if uid not in badges:
        envoyer("CMD;BIP=NON")
        journal.ajouter("BADGE_REFUSE", uid)
        with etat_lock:
            etat["dernier_acces"] = f"{heure} REFUSE {uid}"
        pousser_aliot()
        return
    nom = badges[uid]
    envoyer("CMD;BIP=OK")
    journal.ajouter("BADGE_OK", nom)
    with etat_lock:
        ferme = bool(etat["lock"])
        etat["dernier_acces"] = f"{heure} {nom} ({'ouvre' if ferme else 'ferme'})"
    ouvrir_labo(ferme, nom)                     # badge = bascule ouvert / ferme


def boucle_rfid() -> None:
    try:
        from mfrc522 import SimpleMFRC522       # pip install mfrc522 spidev (sur le Pi)
        lecteur = SimpleMFRC522()
    except Exception as exc:
        log(f"RFID indisponible ({exc}). Utilise : ouvrir / fermer / badge <uid>")
        return
    log("RFID RC-522 pret : approche une carte")
    dernier, t_dernier = None, 0.0
    try:
        while not stop_event.is_set():
            uid = lecteur.read_id_no_block()
            if uid:
                uid = str(uid)
                if uid != dernier or time.time() - t_dernier > RFID_ANTI_REBOND_S:
                    log(f"Badge lu : {uid}")
                    traiter_badge(uid)
                dernier, t_dernier = uid, time.time()
            time.sleep(0.2)
    finally:
        try:
            import RPi.GPIO as GPIO
            GPIO.cleanup()
        except Exception:
            pass


# =============================================================================
# ALIVEcode : update_doc (envoyer) + get_doc (lire / verifier)
# =============================================================================
def document_aliot() -> dict:
    jour = journal.resume(1)
    semaine = journal.resume(7)
    with etat_lock:
        doc = {
            "/doc/temperature": etat["temp"],
            "/doc/consigne": etat["sp"],
            "/doc/profil": etat["profile"],
            "/doc/mode": etat["mode"],
            "/doc/peltier": etat["peltier"],
            "/doc/ventilo": "ON" if etat["fan"] else "OFF",
            "/doc/pompe": "ON" if etat["pump"] else "OFF",
            "/doc/air": etat["aq"],
            "/doc/air_brut": etat["air"],
            "/doc/eau": etat["water"],
            "/doc/eau_ok": "OK" if etat["wet"] else "BASSE : REMPLIR",
            "/doc/ok": etat["ok"],
            "/doc/ouvert": 0 if etat["lock"] else 1,
            "/doc/fini": etat["done"],
            "/doc/arduino": 1 if etat["connected"] else 0,
            "/doc/buzzer": 2700 if etat["buzz"] else 0,
            "/doc/lcd_message": etat["lcd"] or f"{etat['profile']} {etat['mode']} {etat['peltier']}",
            "/doc/geste": etat["geste"],
            "/doc/geste_confirme": etat["geste_confirme"],
            "/doc/ia_etat": etat["ia_etat"],
            "/doc/ia_pente": etat["ia_pente"],
            "/doc/ia_pred_10m": etat["ia_pred_10m"],
            "/doc/ia_eta_min": etat["ia_eta_min"],
            "/doc/ia_reco": etat["ia_reco"],
            "/doc/ia_compte_rendu": etat["ia_rapport"],
            "/doc/dernier_acces": etat["dernier_acces"],
        }
    doc["/doc/journal"] = journal.derniers(8)
    for cle in ("temp_moy", "temp_min", "temp_max", "chauffe_min", "froid_min",
                "badges_ok", "badges_refuses", "ouvertures", "fermentations", "profils", "alertes_ia",
                "eau_basse"):
        doc[f"/doc/stats_jour_{cle}"] = jour[cle]
    for cle in ("temp_moy", "chauffe_min", "fermentations", "ouvertures", "badges_refuses", "alertes_ia"):
        doc[f"/doc/stats_semaine_{cle}"] = semaine[cle]
    doc["/doc/stats_total_fermentations"] = journal.total_fermentations()
    return doc


def pousser_aliot() -> None:
    with iot_lock:
        obj = iot
    if obj is None:
        return
    try:
        obj.update_doc(document_aliot())
    except Exception as exc:
        log(f"ALIVEcode update_doc : {exc}")


def lire_doc(cle: str):
    """get_doc() : accepte les deux formes vues dans le cours ("/doc/x" ou {"/doc/x": None})."""
    with iot_lock:
        obj = iot
    if obj is None:
        raise RuntimeError("ALIVEcode non connecte")
    fn = getattr(obj, "get_doc")
    derniere_erreur = None
    for essai in (lambda: fn(cle), lambda: fn({cle: None})):
        try:
            rep = essai()
        except Exception as exc:
            derniere_erreur = exc
            continue
        if isinstance(rep, dict):
            if cle in rep:
                return rep[cle]
            courte = cle.split("/")[-1]
            return rep.get(courte, rep)
        return rep
    raise RuntimeError(f"get_doc impossible : {derniere_erreur}")


def verifier_aliot() -> None:
    """Prouve que les modifications sont bien enregistrees : on ecrit, on relit, on compare."""
    pousser_aliot()
    time.sleep(1.5)
    attendu = document_aliot()
    log("Verification ALIVEcode (get_doc) :")
    for cle in ("/doc/temperature", "/doc/profil", "/doc/ouvert", "/doc/dernier_acces",
                "/doc/stats_jour_fermentations", "/doc/ia_etat"):
        try:
            lu = lire_doc(cle)
        except Exception as exc:
            log(f"  {cle:32} ERREUR {exc}")
            continue
        ok = str(lu) == str(attendu[cle])
        log(f"  {cle:32} envoye={attendu[cle]!r:24} relu={lu!r:24} {'OK' if ok else 'DIFFERENT'}")


def extraire_cmd_aliot(data) -> str:
    if data is None:
        return ""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8", errors="ignore")
    if isinstance(data, str):
        texte = data.strip()
        if texte[:1] in "{[":
            try:
                data = json.loads(texte)
            except json.JSONDecodeError:
                return texte.upper()
        else:
            return texte.upper()
    if isinstance(data, dict):
        for cle in ("cmd", "mode", "value", "data", "profil", "profile", "selection", "option"):
            if data.get(cle) not in (None, ""):
                return str(data[cle]).strip().upper()
        if len(data) == 1:
            return str(next(iter(data.values()))).strip().upper()
    return str(data).strip().upper()


def data_aliot(data=None, *args):
    return args[0] if data is None and args else data


def vers_01(data) -> int | None:
    if data is None:
        return None
    if isinstance(data, (bool, int, float)):
        return 1 if data else 0
    s = extraire_cmd_aliot(data)
    if s in ("1", "TRUE", "ON", "OUI"):
        return 1
    if s in ("0", "FALSE", "OFF", "NON"):
        return 0
    return None


def recevoir_cmd_mode(data=None, *args, **kwargs) -> None:
    valeur = extraire_cmd_aliot(data_aliot(data, *args))
    with etat_lock:
        actuel = etat["mode"] or "AUTO"
    if valeur in ("AUTO", "MODE=AUTO"):
        suivant = "AUTO"
    elif valeur in ("MANUAL", "MANUEL", "MODE=MANUAL"):
        suivant = "MANUAL"
    else:
        suivant = "MANUAL" if actuel != "MANUAL" else "AUTO"
    log(f"ALIVEcode mode : {actuel} -> {suivant}")
    envoyer_ou_simuler(f"CMD;MODE={suivant}")


def recevoir_cmd_profil(data=None, *args, **kwargs) -> None:
    valeur = extraire_cmd_aliot(data_aliot(data, *args))
    with etat_lock:
        actuel = etat["profile"]
    if valeur in PROFILS_CYCLE and valeur != actuel:
        log(f"ALIVEcode profil : {actuel} -> {valeur}")
        envoyer_ou_simuler(f"CMD;PROFILE={valeur}")


def recevoir_cmd_peltier(data=None, *args, **kwargs) -> None:
    valeur = extraire_cmd_aliot(data_aliot(data, *args))
    with etat_lock:
        actuel = etat["peltier"] or "OFF"
    suivant = {"CHAUFFER": "HEAT", "ON": "HEAT", "REFROIDIR": "COOL", "STOP": "OFF"}.get(valeur, valeur)
    if suivant not in PELTIER_CYCLE:
        suivant = PELTIER_CYCLE[(PELTIER_CYCLE.index(actuel) + 1) % 3] if actuel in PELTIER_CYCLE else "OFF"
    log(f"ALIVEcode peltier : {actuel} -> {suivant}")
    if suivant == "OFF":
        arreter_climat()
    else:
        envoyer_ou_simuler(f"CMD;PELTIER={suivant}")


def _recevoir_onoff(nom_etat: str, cmd: str, data, *args) -> None:
    voulu = vers_01(data_aliot(data, *args))
    with etat_lock:
        actuel = int(etat.get(nom_etat) or 0)
    suivant = (0 if actuel else 1) if voulu is None else voulu
    if suivant != actuel:
        log(f"ALIVEcode {nom_etat} : {actuel} -> {suivant}")
        envoyer_ou_simuler(f"CMD;{cmd}={suivant}")


def recevoir_cmd_ventilo(data=None, *args, **kwargs):
    _recevoir_onoff("fan", "FAN", data, *args)


def recevoir_cmd_pompe(data=None, *args, **kwargs):
    _recevoir_onoff("pump", "PUMP", data, *args)


def recevoir_cmd_buzzer(data=None, *args, **kwargs):
    _recevoir_onoff("buzz", "BUZZER", data, *args)


def recevoir_cmd_labo(data=None, *args, **kwargs):
    voulu = vers_01(data_aliot(data, *args))
    with etat_lock:
        ouvert = not etat["lock"]
    ouvrir_labo(not ouvert if voulu is None else bool(voulu), "tableau de bord")


def brancher_action(obj, action_id: str, callback) -> None:
    for nom in ("on_action_recv", "on_recv"):
        fn = getattr(obj, nom, None)
        if fn is None:
            continue
        for essai in (lambda: fn(action_id, callback),
                      lambda: fn(action_id=action_id, callback=callback),
                      lambda: fn(action_id)(callback)):
            try:
                essai()
                return
            except TypeError:
                continue


def brancher_doc(obj, chemin: str, callback) -> None:
    fn = getattr(obj, "listen_doc", None)
    if fn is None:
        return
    for essai in (lambda: fn(chemin, callback),
                  lambda: fn(path=chemin, callback=callback),
                  lambda: fn(chemin)(callback)):
        try:
            essai()
            return
        except TypeError:
            continue


def demarrer_aliot() -> None:
    try:
        from aliot.aliot_obj import AliotObj
    except Exception:
        log("aliot-py absent : terminal seulement.")
        return
    obj = AliotObj(ALIOT_OBJ)

    def start() -> None:
        global iot
        with iot_lock:
            iot = obj
        log(f"ALIVEcode : objet {ALIOT_OBJ} connecte")
        try:   # get_doc : on relit le compteur sauvegarde dans la base
            total = lire_doc("/doc/stats_total_fermentations")
            log(f"ALIVEcode : {total} fermentation(s) deja enregistree(s) dans la base")
        except Exception as exc:
            log(f"ALIVEcode get_doc au demarrage : {exc}")
        pousser_aliot()

    obj.on_start(callback=start)
    for action, cb in (
        ("cmd", recevoir_cmd_mode), ("change_button", recevoir_cmd_mode), ("mode", recevoir_cmd_mode),
        ("profil", recevoir_cmd_profil), ("change_selection", recevoir_cmd_profil),
        ("peltier", recevoir_cmd_peltier),
        ("chaud", lambda *a, **k: envoyer_ou_simuler("CMD;PELTIER=HEAT")),
        ("heat", lambda *a, **k: envoyer_ou_simuler("CMD;PELTIER=HEAT")),
        ("froid", lambda *a, **k: envoyer_ou_simuler("CMD;PELTIER=COOL")),
        ("cool", lambda *a, **k: envoyer_ou_simuler("CMD;PELTIER=COOL")),
        ("stop", lambda *a, **k: arreter_climat()),
        ("ventilo", recevoir_cmd_ventilo),
        ("ventilo_on", lambda *a, **k: envoyer_ou_simuler("CMD;FAN=1")),
        ("ventilo_off", lambda *a, **k: envoyer_ou_simuler("CMD;FAN=0")),
        ("pompe", recevoir_cmd_pompe),
        ("pompe_on", lambda *a, **k: envoyer_ou_simuler("CMD;PUMP=1")),
        ("pompe_off", lambda *a, **k: envoyer_ou_simuler("CMD;PUMP=0")),
        ("buzzer", recevoir_cmd_buzzer), ("labo", recevoir_cmd_labo),
    ):
        brancher_action(obj, action, cb)
    brancher_doc(obj, "/doc/profil", recevoir_cmd_profil)
    threading.Thread(target=obj.run, daemon=True, name="aliot").start()


# =============================================================================
# TERMINAL
# =============================================================================
def afficher_stats() -> None:
    for titre, n in (("Aujourd'hui", 1), ("7 derniers jours", 7)):
        s = journal.resume(n)
        log(f"{titre} : T moy={s['temp_moy']} min={s['temp_min']} max={s['temp_max']} | "
            f"chauffe={s['chauffe_min']} min froid={s['froid_min']} min | eau basse={s['eau_basse']} | "
            f"fermentations={s['fermentations']} profils={s['profils']} | "
            f"ouvertures={s['ouvertures']} badges refuses={s['badges_refuses']} | alertes IA={s['alertes_ia']}")
    log(f"Total fermentations : {journal.total_fermentations()}")


def executer(saisie: str) -> bool:
    global _inscription_nom
    brut = saisie.strip()
    cmd = brut.lower()
    if not cmd:
        return True
    if cmd in ("quit", "q", "exit"):
        return False
    if cmd in ("aide", "help", "?"):
        log(AIDE)
    elif cmd == "photo":
        prendre_photo()
    elif cmd in ("rapport", "ia"):
        executer_analyse_ia()
        with etat_lock:
            log(f"Compte rendu IA : {etat['ia_rapport']}")
    elif cmd in ("stop", "off"):
        arreter_climat()
    elif cmd == "ouvrir" or cmd == "open":
        ouvrir_labo(True, "terminal")
    elif cmd == "fermer" or cmd == "lock":
        ouvrir_labo(False, "terminal")
    elif cmd.startswith("badge "):
        traiter_badge(brut.split(maxsplit=1)[1])
    elif cmd.startswith("ajouter_badge"):
        nom = brut.split(maxsplit=1)[1] if " " in brut else "nouveau"
        _inscription_nom = nom
        log(f"Approche la carte de {nom} (ou tape : badge <uid>)")
    elif cmd == "badges":
        badges = charger_badges()
        log("\n".join(f"  {u}  {n}" for u, n in badges.items()) or "  aucun badge (badges.txt vide)")
    elif cmd == "journal":
        log("\n".join(journal.derniers(20)) or "journal vide")
    elif cmd == "stats":
        afficher_stats()
    elif cmd == "verifier":
        threading.Thread(target=verifier_aliot, daemon=True).start()
    elif cmd.startswith("sp "):
        try:
            envoyer_ou_simuler(f"CMD;SP={float(cmd.split()[1])}")
        except (IndexError, ValueError):
            log("Usage : sp 19")
    elif cmd in COMMANDES:
        envoyer_ou_simuler(COMMANDES[cmd])
    else:
        log("Commande inconnue. Tape : aide")
    return True


def boucle_terminal() -> None:
    while not stop_event.is_set():
        try:
            saisie = input("> ")
        except (EOFError, KeyboardInterrupt):
            stop_event.set()
            return
        if not executer(saisie):
            stop_event.set()
            return


# =============================================================================
# CAMERA
# =============================================================================
def ouvrir_camera():
    global camera_kind, camera
    try:
        from picamera2 import Picamera2
        cam = Picamera2()
        cam.configure(cam.create_preview_configuration(main={"size": (640, 480), "format": "RGB888"}))
        cam.start()
        time.sleep(0.4)
        camera_kind, camera = "pi", cam
        log("Camera Pi : OK")
        return
    except Exception as exc:
        log(f"Picamera2 indisponible ({exc})")
    index = int(os.environ.get("CAMERA", "0"))
    backends = {"win32": [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY],
                "darwin": [cv2.CAP_AVFOUNDATION, cv2.CAP_ANY]}.get(sys.platform, [cv2.CAP_ANY])
    for backend in backends:
        cap = cv2.VideoCapture(index, backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            camera_kind, camera = "cv", cap
            log(f"Camera OpenCV : OK (index {index})")
            return
        cap.release()
    camera_kind, camera = "sim", None
    log("Camera absente : photos simulees")


def frame_simulation() -> np.ndarray:
    img = np.zeros((480, 640, 3), dtype=np.uint8)
    img[:] = (22, 36, 28)
    cv2.putText(img, "Simulation camera", (40, 220), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (180, 220, 190), 2)
    return img


def capturer(legende: bool = True) -> np.ndarray:
    if camera_kind == "pi":
        with camera_lock:
            frame = camera.capture_array()          # RGB888 de picamera2 = ordre BGR pour OpenCV
        frame = np.ascontiguousarray(frame[:, :, :3])
    elif camera_kind == "cv":
        with camera_lock:
            ok, frame = camera.read()
        if not ok:
            frame = frame_simulation()
    else:
        frame = frame_simulation()
    if not legende:
        return frame
    with etat_lock:
        t, sp = etat["temp"], etat["sp"]
        ligne = f"{etat['profile']} {etat['mode']}"
        ligne += f"  T={t:.1f}C" if t is not None else "  T=--"
        ligne += f"  cible={sp:.0f}C" if sp is not None else ""
        ligne += f"  {etat['peltier']}  IA={etat['ia_etat']}"
    cv2.rectangle(frame, (0, 0), (frame.shape[1], 40), (0, 0, 0), -1)
    cv2.putText(frame, ligne, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 255, 230), 2)
    return frame


def prendre_photo() -> None:
    nom = CAPTURES / f"camera_{datetime.now():%Y%m%d_%H%M%S}.jpg"
    cv2.imwrite(str(nom), capturer())
    log(f"Photo enregistree : {nom}")


# =============================================================================
# GESTES (MediaPipe, iteration 3)
# =============================================================================
LIENS_MAIN = (
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12), (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20), (5, 9), (9, 13), (13, 17),
)
MODELE_MAINS = ROOT / "models" / "hand_landmarker.task"
URL_MODELE_MAINS = ("https://storage.googleapis.com/mediapipe-models/"
                    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task")


def leves_depuis_pts(pts, label: str = "Right") -> list[bool]:
    pouce = pts[4].x < pts[3].x if label == "Right" else pts[4].x > pts[3].x
    return [pouce, pts[8].y < pts[6].y, pts[12].y < pts[10].y, pts[16].y < pts[14].y, pts[20].y < pts[18].y]


def dessiner_squelette(frame_bgr: np.ndarray, pts) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    pixels = [(int(float(p.x) * w), int(float(p.y) * h)) for p in pts]
    for a, b in LIENS_MAIN:
        cv2.line(frame_bgr, pixels[a], pixels[b], (0, 255, 0), 2)
    for x, y in pixels:
        cv2.circle(frame_bgr, (x, y), 4, (0, 200, 255), -1)
    return frame_bgr


class DetecteurSolutions:
    """Ancienne API MediaPipe (mp.solutions.hands)."""

    def __init__(self):
        import mediapipe as mp
        if not hasattr(mp, "solutions"):
            raise AttributeError("pas de mediapipe.solutions dans cette version")
        self._mains = mp.solutions.hands.Hands(static_image_mode=False, max_num_hands=1,
                                               min_detection_confidence=0.5, min_tracking_confidence=0.5)

    def fermer(self):
        self._mains.close()

    def analyser(self, frame_bgr):
        res = self._mains.process(np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)))
        if not res.multi_hand_landmarks:
            return None, None
        label = res.multi_handedness[0].classification[0].label if res.multi_handedness else "Right"
        pts = res.multi_hand_landmarks[0].landmark
        return pts, leves_depuis_pts(pts, label)


class DetecteurTasks:
    """Nouvelle API MediaPipe (tasks + modele .task telecharge une fois)."""

    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python import vision
        if not (MODELE_MAINS.exists() and MODELE_MAINS.stat().st_size > 10_000):
            MODELE_MAINS.parent.mkdir(exist_ok=True)
            log("Telechargement du modele mains (une fois)...")
            import urllib.request
            urllib.request.urlretrieve(URL_MODELE_MAINS, MODELE_MAINS)
        options = vision.HandLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(MODELE_MAINS)),
                                               num_hands=1, min_hand_detection_confidence=0.5)
        self._mains = vision.HandLandmarker.create_from_options(options)
        self._mp = mp

    def fermer(self):
        try:
            self._mains.close()
        except Exception:
            pass

    def analyser(self, frame_bgr):
        rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        res = self._mains.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb))
        if not res.hand_landmarks:
            return None, None
        label = "Right"
        try:
            label = res.handedness[0][0].category_name
        except Exception:
            pass
        pts = res.hand_landmarks[0]
        return pts, leves_depuis_pts(pts, label)


def creer_detecteur():
    global erreur_mediapipe
    for classe in (DetecteurSolutions, DetecteurTasks):
        try:
            det = classe()
            log(f"MediaPipe : {classe.__name__}")
            return det
        except Exception as exc:
            erreur_mediapipe = str(exc)
            log(f"MediaPipe {classe.__name__} : {exc}")
    return None


def commande_depuis_leves(leves) -> str | None:
    pouce, index, majeur, annulaire, auriculaire = (bool(x) for x in leves)
    n = index + majeur + annulaire + auriculaire
    if n == 0 and pouce:
        return "BUZZER OFF"
    if n == 0:
        return "VENTILO OFF"
    if n == 1 and index:
        return "VENTILO ON"
    if n == 2 and index and majeur:
        return "PELTIER COOL"
    if n == 3:
        return "PELTIER HEAT"
    if n >= 4:
        return "STOP"
    return None


GESTES_COMMANDES = {
    "VENTILO ON": "CMD;FAN=1", "VENTILO OFF": "CMD;FAN=0",
    "PELTIER COOL": "CMD;PELTIER=COOL", "PELTIER HEAT": "CMD;PELTIER=HEAT",
    "BUZZER OFF": "CMD;BUZZER=0",
}


def commander_geste(geste: str) -> None:
    if geste == "STOP":
        arreter_climat()
    else:
        envoyer_ou_simuler(GESTES_COMMANDES[geste])
    log(f"Geste execute : {geste}")
    with etat_lock:
        etat["geste_confirme"] = geste
    pousser_aliot()


def boucle_gestes() -> None:
    if camera_kind == "sim":
        log("Camera absente : pas de gestes")
        return
    det = creer_detecteur()
    dernier, compteur, vides, deja = None, 0, 0, False
    try:
        while not stop_event.is_set():
            image = capturer(legende=False)
            geste, n = None, None
            if det is not None:
                try:
                    pts, leves = det.analyser(image)
                    if pts is not None:
                        dessiner_squelette(image, pts)
                        n = sum(leves)
                        geste = commande_depuis_leves(leves)
                except Exception as exc:
                    log(f"Detection main : {exc}")
            image = cv2.flip(image, 1)
            if geste is None:
                vides += 1
                if vides >= 5:
                    dernier, compteur, deja = None, 0, False
            else:
                vides = 0
                if geste == dernier:
                    compteur += 1
                else:
                    dernier, compteur, deja = geste, 1, False
                if not deja and compteur >= FRAMES_GESTE:
                    commander_geste(geste)
                    deja = True
            with etat_lock:
                etat["geste"] = geste or "AUCUN"
                lignes = [
                    f"FERMIA v0.2 - {'ARDUINO' if etat['connected'] else 'SIMULATION'} - "
                    f"{'FERME' if etat['lock'] else 'OUVERT'}",
                    f"Doigts: {n if n is not None else '-'} -> {geste or 'AUCUN'}",
                    f"Peltier: {etat['peltier']}  Ventilo: {'ON' if etat['fan'] else 'OFF'}  IA: {etat['ia_etat']}",
                    "poing/1=ventilo off/on  2=froid 3=chaud ouverte=stop",
                ]
            if det is None:
                lignes = ["MediaPipe absent", "pip install mediapipe", erreur_mediapipe[:60]]
            cv2.rectangle(image, (0, 0), (image.shape[1], 140), (25, 25, 25), -1)
            for i, ligne in enumerate(lignes):
                cv2.putText(image, ligne, (10, 28 + i * 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230, 255, 230), 2)
            if geste and not deja:
                cv2.putText(image, f"tiens... {compteur}/{FRAMES_GESTE}", (10, 175),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 255), 2)
            cv2.imshow("Fermia - mains", image)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                log("Fenetre camera fermee. Tape quit pour arreter.")
                break
    finally:
        if det is not None:
            det.fermer()
        cv2.destroyAllWindows()


# =============================================================================
# TABLEAU DE BORD TACTILE (dashboard.py + dashboard.html) — http://IP_DU_PI:8080
# =============================================================================
historique_temp: deque[tuple[float, float, float | None]] = deque(maxlen=2000)   # 1 point / 10 s (~5 h)
_t_demarrage = time.time()
COMMANDES_DASH = set(COMMANDES) | {"stop", "off", "ouvrir", "fermer", "rapport"}


def echantillonner_historique() -> None:
    while not stop_event.wait(10):
        with etat_lock:
            t, sp = etat["temp"], etat["sp"]
        if t is not None:
            historique_temp.append((time.time(), float(t), sp))


def donnees_dashboard() -> dict:
    with etat_lock:
        e = dict(etat)
    e.pop("lcd", None)
    badges = charger_badges()
    return {
        "etat": e,
        "serie": [[round(t), round(v, 2), sp] for t, v, sp in historique_temp],
        "journal": journal.derniers(14),
        "stats_jour": journal.resume(1),
        "stats_semaine": journal.resume(7),
        "total_fermentations": journal.total_fermentations(),
        "badges": len(badges),
        "ia": {
            "modele": "IsolationForest (150 arbres) + regression lineaire 10 min",
            "alertes": _compteur_ia["alertes"], "analyses": _compteur_ia["total"],
            "tolerance": analyseur_ia.tolerance,
            "duree_cible_h": DUREES_CIBLE_H.get(e["profile"]),
            "obs_chauffe": thermique.n["HEAT"], "obs_froid": thermique.n["COOL"],
        },
        "systeme": {"camera": camera_kind, "uptime_s": int(time.time() - _t_demarrage),
                    "arduino": e["connected"], "heure": datetime.now().strftime("%H:%M:%S")},
    }


def commande_dashboard(cmd: str, local: bool) -> tuple[bool, str]:
    """Commande venue de l'ecran tactile. Liste blanche ; ouvrir/fermer seulement depuis l'ecran du Pi."""
    c = cmd.strip().lower()
    if re.fullmatch(r"sp \d{1,2}(\.\d)?", c) and 4 <= float(c.split()[1]) <= 45:
        pass
    elif c not in COMMANDES_DASH:
        return False, "commande refusee"
    if c in ("ouvrir", "fermer") and not local:
        return False, "ouvrir/fermer : seulement depuis l'ecran du Pi (ou un badge)"
    log(f"[ECRAN] {c}")
    executer(c)
    return True, "ok"


def demarrer_dashboard() -> None:
    try:
        import dashboard
        dashboard.demarrer(DASH_HOTE, DASH_PORT, donnees_dashboard, commande_dashboard, ROOT / "dashboard.html")
        log(f"Tableau de bord : http://localhost:{DASH_PORT}  (ecran tactile : chromium --kiosk)")
    except Exception as exc:
        log(f"Tableau de bord indisponible : {exc}")
    threading.Thread(target=echantillonner_historique, daemon=True, name="historique").start()


# =============================================================================
# MAIN : threads
#   arduino (USB) | terminal (input) | aliot (ALIVEcode) | rfid (badges) | dashboard (web) | principal (camera)
# =============================================================================
def main() -> None:
    log("FERMIA LAB v0.2")
    log(AIDE)
    ouvrir_camera()
    demarrer_aliot()
    demarrer_dashboard()
    threading.Thread(target=boucle_serie, daemon=True, name="arduino").start()
    threading.Thread(target=boucle_terminal, daemon=True, name="terminal").start()
    threading.Thread(target=boucle_rfid, daemon=True, name="rfid").start()
    time.sleep(0.3)
    log("Pret. Le labo demarre FERME : badge (ou tape ouvrir).")
    try:
        boucle_gestes()
        while not stop_event.is_set():
            time.sleep(0.2)
    except KeyboardInterrupt:
        log("\nArret.")
    finally:
        stop_event.set()
        journal.sauvegarder()
        thermique.sauvegarder()
        log("Termine.")


if __name__ == "__main__":
    main()
