# Fermia Lab v0.2 — Deux fonctionnalités créatives

Pour chaque fonctionnalité : ce qu'elle fait, pourquoi on l'a choisie, comment on l'a réalisée (étapes, matériel, code).

---

## Fonctionnalité 1 — Accès au labo par badge RFID

### Ce qu'elle fait
Fermia démarre **verrouillé** : le LCD affiche `FERMIA FERME / BADGEZ CARTE`, la DEL bleue clignote, le Peltier et les ventilateurs sont coupés et le bouton ne change pas le profil. On approche une carte du lecteur RC-522 :
- carte **autorisée** → 1 bip, le labo s'ouvre (et se referme au badge suivant) ;
- carte **inconnue** → 3 bips, accès refusé.

Le dernier accès (« 13:02 Imane (ouvre) ») s'affiche sur le tableau de bord ALIVEcode. On peut aussi ouvrir / fermer depuis le tableau de bord ou le terminal.

### Pourquoi
- Le labo contient de la **nourriture** (yaourt, bière, pâte) et un **appareil qui chauffe** : seules les personnes autorisées doivent pouvoir le démarrer ou changer la recette.
- Une fermentation dure des heures : on évite qu'un passant appuie sur le bouton et change la consigne (ex. yaourt à 42 °C → bière à 19 °C).
- Sécurité : labo fermé = Peltier coupé.

### Comment
**Matériel** : lecteur RFID RC-522 + cartes, branché sur le **Raspberry Pi** en SPI, alimenté en **3,3 V** (broche 1 — le 5 V le grille). Il ne peut pas aller sur l'Arduino : le LCD occupe déjà D10–D13, les broches SPI de l'Uno.

**Étapes**
1. Câblage SPI : SDA → 24, SCK → 23, MOSI → 19, MISO → 21, RST → 22, 3,3 V → 1, GND → 6.
2. `sudo raspi-config` → SPI → Enable ; `pip install mfrc522 spidev`.
3. Un **thread** dédié lit les cartes toutes les 0,2 s sans bloquer le reste (`read_id_no_block`), avec un anti-rebond de 3 s pour ne pas lire deux fois la même carte.
4. Liste des cartes autorisées dans `badges.txt`. Inscription : taper `ajouter_badge Imane`, puis badger.
5. Le Pi envoie à l'Arduino `CMD;BIP=OK` + `CMD;UNLOCK` (ou `CMD;BIP=NON`). L'Arduino gère les bips, le LCD, la DEL, et coupe tout quand c'est fermé.
6. Piège réglé : l'Uno **redémarre** quand on ouvre le port USB. Le Pi se souvient que le labo était ouvert et renvoie `CMD;UNLOCK`.

**Code clé (`projet.py`, `traiter_badge`)**
```python
badges = charger_badges()
if uid not in badges:
    envoyer("CMD;BIP=NON")
    journal.ajouter("BADGE_REFUSE", uid)
    return
envoyer("CMD;BIP=OK")
journal.ajouter("BADGE_OK", badges[uid])
ouvrir_labo(labo_ferme, badges[uid])     # le badge ouvre ou ferme
```

**Code clé (`projet.ino`, labo fermé)**
```cpp
if (ligne.indexOf("UNLOCK") >= 0) { labOuvert = true; resetCycle(); return; }
if (ligne.indexOf("LOCK") >= 0)   { labOuvert = false; appliquerPeltier(PELT_OFF); return; }
if (!labOuvert) return;           // labo ferme : toutes les autres commandes sont ignorees
```

---

## Fonctionnalité 2 — Journal des événements et statistiques

### Ce qu'elle fait
Fermia **note tout ce qui se passe, avec l'heure** : badges acceptés et refusés, ouvertures et fermetures, changements de profil, fermentations terminées, bain-marie trop bas puis rempli, sonde débranchée, alertes de l'IA.

À partir des mesures (toutes les 3 s), il calcule des **statistiques du jour et des 7 derniers jours** :
- température moyenne, minimum, maximum ;
- minutes de chauffe et de froid ;
- nombre de fermentations, de changements de profil, d'ouvertures, de badges refusés, d'alertes IA, de fois où le bain a manqué d'eau.

Tout est sauvegardé sur le Pi (ça survit à un redémarrage) et envoyé sur ALIVEcode (`/doc/journal`, `/doc/stats_jour_*`, `/doc/stats_semaine_*`). La commande `verifier` **relit** la base avec `get_doc` et compare avec ce qui a été envoyé.

### Pourquoi
- Si une fermentation rate, on peut **retrouver la cause** : le labo a-t-il été fermé au milieu ? le bain a-t-il manqué d'eau à 3 h du matin ? l'IA a-t-elle signalé une anomalie ?
- Les statistiques montrent l'**utilisation réelle** : combien de yaourts par semaine, combien de temps le Peltier chauffe (donc l'énergie), si la température reste stable.
- Ça complète l'itération 2 : la base de données ne contient plus seulement l'état « maintenant », mais aussi un **historique**.

### Comment
**Matériel** : aucun en plus — tout est logiciel, sur le Raspberry Pi.

**Étapes**
1. Classe `Journal` dans `projet.py`.
2. Chaque événement est ajouté à la fin de `donnees/journal.jsonl` (une ligne JSON par événement).
3. Les événements sont **détectés automatiquement** en comparant deux lignes `DATA;` successives (ex. `done` passe de 0 à 1 → `FIN`; `wet` passe de 1 à 0 → `EAU_BASSE`).
4. À chaque mesure, on cumule par jour la somme / le min / le max de la température et le temps passé en chauffe ou en froid, dans `donnees/stats_jours.json`.
5. Le résumé (1 jour, 7 jours) est envoyé à ALIVEcode avec `update_doc`.
6. `get_doc` : au démarrage on relit le total des fermentations ; la commande `verifier` écrit, relit et compare 6 champs.
7. Terminal : `journal`, `stats`, `verifier`.

**Code clé (`projet.py`, détection d'événements)**
```python
if apres["done"] and not avant["done"]:
    journal.ajouter("FIN", f"fermentation {apres['profile']} terminee")
if not apres["wet"] and avant["wet"]:
    journal.ajouter("EAU_BASSE", f"bain-marie bas ({apres['water']}) : remplir a la main")
```

---

## Améliorations v0.2 (hors fonctionnalités créatives)
- **Alarme de niveau d'eau** : le capteur est dans le bain-marie. Trop bas → DEL rouge, double bip, LCD `REMPLIR LE BAIN`. On remplit à la main (la pompe a été retirée).
- **IA améliorée (itération 4)** : l'IsolationForest apprend l'écart à la consigne, la pente et le sens du Peltier (plus la température brute). Elle détecte « le Peltier chauffe mais la température ne monte pas » et donne le temps restant avant la consigne.

## Si on avait plus de temps
- Remplissage **automatique** du bain avec une mini-pompe 5 V commandée par le capteur d'eau.
- Driver BTS7960 à la place du L298N pour donner toute sa puissance au Peltier.
- Un badge RFID **par cassette** pour choisir le profil automatiquement.
- Réentraîner l'IA avec nos propres mesures enregistrées dans `donnees/`.
