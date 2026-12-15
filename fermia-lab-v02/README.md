# Fermia Lab v0.2

Mini-laboratoire de fermentation : un bac fixe, des cassettes interchangeables (yaourt, bière, pâte, terre), une température régulée par un Peltier, et un Raspberry Pi qui ajoute l'IA, les gestes, le badge et le tableau de bord ALIVEcode. Le bain-marie se remplit **à la main** : le capteur d'eau prévient quand il faut en remettre. Une pompe fait circuler l'eau pendant la chauffe et vide le bain à la fin.

La version 0.1 reste intacte dans `Desktop\fermentation-lab` et `Desktop\Objets-aliot`. Cette version est **séparée**.

| Fichier | Rôle |
|---|---|
| `arduino/projet/projet.ino` | Code Arduino final (à téléverser) |
| `raspberry/projet.py` | Code Python final (à lancer sur le Pi) |
| `raspberry/test_fermia.py` | Auto-test de l'Arduino |
| `raspberry/requirements.txt` | Librairies Python |
| `raspberry/config.ini.example` | Modèle de configuration ALIVEcode |
| `raspberry/badges.txt` | Cartes autorisées |
| `FONCTIONNALITES_CREATIVES.md` | Les 2 fonctionnalités créatives (quoi, pourquoi, comment) |
| `CHANGELOG.md` | Ce qui a changé depuis la v0.1 |

---

## 1. Architecture

```
                 Raspberry Pi  (projet.py)
  caméra CSI ──► MediaPipe (gestes) + photos
  RC-522 (SPI, 3,3 V) ──► badge
  IA scikit-learn ──► état IA
  ALIVEcode ◄──► update_doc / get_doc
                       │ USB 9600 bauds
                       │  ▲ DATA;temp=..;sp=..;...   (toutes les 3 s)
                       ▼  │ CMD;...  IA;STATE=...
                 Arduino Uno  (projet.ino)
  DS18B20, MQ-135, capteur d'eau, bouton
  LCD, DEL RVB, buzzer, relais ventilos, L298N + Peltier
```

L'Arduino garde **toute la régulation temps réel et la sécurité**. Le Pi commande, analyse et enregistre. Si le Pi s'arrête, la température reste régulée.

---

## 2. Câblage

### Arduino Uno

| Broche | Composant | Remarque |
|---|---|---|
| D2 | DS18B20 DATA | + 4,7 kΩ vers 5 V |
| D3 | Bouton → GND | court = profil suivant, long = AUTO/MAN |
| D4 / A2 / A3 | DEL RVB rouge / vert / bleu | 220 Ω chacune, cathode commune au GND |
| D5 | Relais pompe IN | pompe **5 V** : alimentation 5 V séparée (−au GND commun), **jamais 12 V** |
| D6 | L298N IN1 | chauffe |
| D7 | Relais ventilos IN | COM = +12 V, NO = rouges des 2 ventilos |
| D8–D13 | LCD 1602 (RS, E, D4–D7) | pot 10 kΩ sur V0 (contraste) |
| A0 | MQ-135 AO | 5 V, attendre 2–3 min de chauffe |
| A1 | L298N IN2 | froid |
| A4 | Buzzer + | − au GND |
| A5 | Capteur d'eau (signal) | **dans le bain-marie**, au niveau minimum : alarme « REMPLIR LE BAIN » |

**Masse commune obligatoire** : −12 V et GND Arduino reliés.
**Jumper ENA** du L298N : mis. **Jumper 5V** du L298N : mis.

> ⚠️ **Peltier et L298N** : un L298N fournit ~2 A (et perd ~2 V). Un Peltier TEC1-12706 tire 5–6 A. Si la température bouge à peine, l'IA l'annonce (« le Peltier agit trop lentement »). Test : Peltier directement sur 12 V pendant 10 s, ventilos en marche. S'il chauffe bien en direct mais pas via le L298N, remplacer par un BTS7960 (≈ 40 A).

### RC-522 sur le Raspberry Pi (pas sur l'Arduino : le LCD occupe déjà D10–D13)

| RC-522 | Broche physique du Pi | GPIO |
|---|---|---|
| 3.3V | **1** (3,3 V — jamais 5 V) | — |
| GND | 6 | — |
| SDA | 24 | GPIO8 (CE0) |
| SCK | 23 | GPIO11 |
| MOSI | 19 | GPIO10 |
| MISO | 21 | GPIO9 |
| RST | 22 | GPIO25 |
| IRQ | rien | — |

Pi **éteint** pendant le câblage. Puis `sudo raspi-config` → Interface Options → **SPI** → Enable → reboot.

### Caméra

Nappe CSI dans le port CAMERA du Pi (Pi éteint), contacts argentés vers les HDMI. Test : `libcamera-hello`.

---

## 3. Installation

### Arduino
1. Arduino IDE → Gérer les bibliothèques → **OneWire** et **DallasTemperature**.
2. Ouvrir `arduino/projet/projet.ino`, carte **Arduino Uno**, bon port.
3. Si besoin, en haut du fichier : `LABO_FERME_AU_DEMARRAGE = false` (sans badge).
4. Téléverser. LCD : `FERMIA LAB v0.2` puis `FERMIA FERME / BADGEZ CARTE`.
5. **Fermer le Moniteur série** avant de lancer Python (un seul programme à la fois sur le port).

### Calibrer le capteur d'eau (2 min, à faire une fois)
1. Moniteur série à 9600 bauds, lire `water=` avec le capteur **sec** (ex. ~120).
2. Mettre de l'eau jusqu'au **niveau minimum** acceptable → noter `water=` → c'est `EAU_BAS`.
3. Mettre cette valeur dans `projet.ino`, téléverser. Sous ce niveau : alarme « REMPLIR LE BAIN ».

### Raspberry Pi
```bash
cd ~/fermia-lab-v02/raspberry
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.ini.example config.ini      # puis coller obj_id et auth_token de l'objet Fermia
python projet.py
```
Port forcé si besoin : `export ARDUINO_PORT=/dev/ttyACM0`.

### Tester l'Arduino seul
```bash
python test_fermia.py            # lecture seule
python test_fermia.py --actifs   # teste chaque commande (fait bouger les actionneurs)
```

---

## 4. Utilisation

### Profils
| Profil | Consigne | Fin automatique | Bain-marie |
|---|---|---|---|
| YAOURT | 42 °C | 6 h | oui (rempli à la main) |
| BIERE | 19 °C | air actif puis calme 3 min | oui |
| PATE | 27 °C | 75 min | non |
| TERRE | 25 °C | — | non |
| DEMO | 18 °C simulé | 20 s | oui |

Régulation (mode AUTO) : sous consigne − 0,5 °C → **chauffe** ; au-dessus de consigne + 0,5 °C → **froid** ; entre les deux → arrêt. Sécurités : > 45 °C → froid forcé, < 3 °C → chauffe forcée, sonde HS → tout coupé, ventilos toujours ON quand le Peltier tourne.

### DEL RVB
| Couleur | Sens |
|---|---|
| Bleu clignote | Labo fermé — badgez |
| Orange | Chauffe ou froid en cours |
| **Vert** | Tout va bien (à la consigne) |
| Rouge | Problème : eau basse (remplir), air MAUV, alerte IA |
| Rouge rapide | Sonde HS |
| Vert clignote + bips | Fermentation finie |

### Commandes du terminal (`projet.py`)
| Commande | Effet |
|---|---|
| `yaourt` `biere` `pate` `terre` `demo` | profil |
| `chauffer` `refroidir` `stop` `auto` | climat (stop = Peltier + ventilo off) |
| `sp 30` | consigne personnalisée (4–45 °C) |
| `von` `voff` `vauto` | ventilo |
| `pon` `poff` `pauto` | pompe (ne tourne jamais sans eau) |
| `silence` `buzzer_auto` | buzzer |
| `ouvrir` `fermer` | labo (comme un badge) |
| `badge 123456` | simuler un badge |
| `ajouter_badge Imane` | le prochain badge lu est autorisé |
| `badges` `journal` `stats` | listes et statistiques |
| `verifier` | relit ALIVEcode avec `get_doc` et compare |
| `rapport` | compte rendu de l'IA |
| `photo` `fini` `aide` `quit` | |

Mêmes commandes au **Moniteur série** de l'Arduino : `CMD;PELTIER=HEAT`, `CMD;FAN=1`, `CMD;UNLOCK`, etc.

### Gestes (MediaPipe, tenir ~0,3 s)
| Geste | Action |
|---|---|
| Poing | ventilo OFF |
| 1 doigt (index) | ventilo ON |
| Pouce seul | buzzer silence |
| 2 doigts | froid |
| 3 doigts | chaud |
| Main ouverte | stop climat |

---

## 4b. Tableau de bord tactile

`python projet.py` démarre aussi un serveur web sur le port 8080. Sur l'écran du Pi :

```
chromium-browser --kiosk --noerrdialogs --app=http://localhost:8080
```

Depuis un autre appareil du même Wi-Fi : `http://IP_DU_PI:8080` (l'ouverture du labo reste réservée à l'écran du Pi et aux badges). Variables : `FERMIA_DASH_PORT`, `FERMIA_DASH_HOST=127.0.0.1` pour le garder local.

- **IA n°1, score de qualité** : 65 % temps dans ±1,5 °C, 25 % stabilité, 10 % sans anomalie ; progrès = temps dans la plage / durée cible du profil (`DUREES_CIBLE_H` dans `projet.py`).
- **IA n°2, apprentissage thermique** : vitesse de chauffe et de froid apprise ; « santé » = vitesse actuelle / référence (20 premières mesures). Efface `donnees/thermique.json` pour réapprendre après un changement de matériel.

## 5. ALIVEcode — champs du document (`/doc/...`)

| Groupe | Champs |
|---|---|
| Climat | `temperature` `consigne` `profil` `mode` `peltier` `ventilo` `pompe` `air` `air_brut` |
| Eau | `eau` (valeur du capteur) `eau_ok` (OK / BASSE : REMPLIR) |
| Labo | `ouvert` `fini` `ok` `arduino` `buzzer` `lcd_message` `dernier_acces` |
| Gestes | `geste` `geste_confirme` |
| IA | `ia_etat` `ia_pente` `ia_pred_10m` `ia_eta_min` `ia_reco` `ia_compte_rendu` |
| Journal | `journal` (8 derniers événements) |
| Stats du jour | `stats_jour_temp_moy` `_temp_min` `_temp_max` `_chauffe_min` `_froid_min` `_badges_ok` `_badges_refuses` `_ouvertures` `_fermentations` `_profils` `_alertes_ia` `_eau_basse` |
| Stats 7 jours | `stats_semaine_temp_moy` `_chauffe_min` `_fermentations` `_ouvertures` `_badges_refuses` `_alertes_ia` |
| Total | `stats_total_fermentations` |

Actions (boutons) écoutées : `profil`, `mode`, `peltier`, `chaud`, `froid`, `stop`, `ventilo`, `pompe`, `buzzer`, `labo`.

Les données restent aussi sur le Pi : `raspberry/donnees/journal.jsonl` et `raspberry/donnees/stats_jours.json`.

---

## 6. Ordre des tests
1. USB seul, 12 V OFF : LCD `FERMIA FERME`, DEL bleue qui clignote.
2. `python test_fermia.py` : toutes les lignes `[OK]`.
3. `python projet.py`, badger (ou `ouvrir`) : LCD `T:..C YAOURT`.
4. Capteur d'eau sec : DEL rouge, double bip, `REMPLIR LE BAIN`. Capteur dans l'eau : alarme arrêtée.
5. 12 V ON, `chauffer` : radiateur intérieur tiède en 30 s. `refroidir` : froid.
6. Gestes devant la caméra, puis `verifier` pour la base ALIVEcode.

## 7. Dépannage
| Problème | Piste |
|---|---|
| `FERMIA FERME` en permanence | badger, ou taper `ouvrir`. Sans lecteur : `LABO_FERME_AU_DEMARRAGE = false` |
| RFID indisponible | SPI activé ? `pip install mfrc522 spidev` ? 3,3 V broche 1 ? |
| Badge refusé | UID pas dans `badges.txt` → `ajouter_badge Nom` puis badger |
| `REMPLIR LE BAIN` alors qu'il y a de l'eau | capteur pas assez enfoncé, ou `EAU_BAS` pas calibré |
| Bips sans arrêt | taper `silence` (ou geste pouce) ; `buzzer_auto` pour remettre l'alarme |
| IA « Peltier chauffe mais la T ne monte pas » | 12 V, masse commune, jumper ENA, OUT1/OUT2, L298N trop faible |
| Port COM refusé | fermer le Moniteur série |
| `SONDE HS` | 4,7 kΩ DATA–5 V, fil jaune sur D2 |
| LCD vide | tourner le pot 10 kΩ |
