# Changelog — Fermia Lab

## v0.2 (12 décembre 2026)

### Nouveau
- **Tableau de bord tactile** (`raspberry/dashboard.py` + `dashboard.html`, aucune dépendance) : 4 pages (Accueil, IA, Climat, Journal), gros boutons pour écran 7", graphique de température, commandes. Port 8080.
- **IA n°1 — Score de qualité + progrès** : note 0–100 (temps dans la plage, stabilité 30 min, anomalies) et temps restant ; le chrono ne tourne que si la température est bonne.
- **IA n°2 — Apprentissage thermique** : apprend la vitesse de chauffe / refroidissement du labo (sauvée dans `donnees/thermique.json`), donne une heure d'arrivée dès la 1re seconde et alerte si le Peltier tombe sous 50 % de sa vitesse de référence.
- **Pompe (D5)** : circule pendant la chauffe, vide le bain à la fin (3 min max), ne tourne jamais sans eau. Commandes `CMD;PUMP=1/0/AUTO`. Le bain se remplit à la main ; le capteur d'eau déclenche `REMPLIR LE BAIN`.
- **Badge RFID RC-522** sur le Raspberry Pi : labo verrouillé au démarrage, bips accepté / refusé, inscription d'une carte avec `ajouter_badge`.
- **Journal + statistiques** (jour et 7 jours) enregistrés sur le Pi et envoyés à ALIVEcode.
- **`get_doc`** : commande `verifier` (écrit, relit, compare) et lecture du total des fermentations au démarrage.
- **IA améliorée** : apprend l'écart à la consigne au lieu de la température brute ; détecte « Peltier actif sans effet » et « Peltier trop lent » ; donne le temps restant avant la consigne. États : APPRENTISSAGE, EN_ROUTE, NORMAL, DERIVE, ANOMALIE.
- Commandes `CMD;FAN=AUTO` et `CMD;BUZZER=AUTO` pour rendre la main à l'automatique.
- Gestes : poing / 1 doigt = ventilo OFF / ON (avant : pompe), 3 doigts = chaud, pouce = silence.

### Corrigé
- Les commandes `CMD;FAN=` et `CMD;BUZZER=` étaient ignorées par le sketch de l'itération 4 : les gestes ventilo et le silence ne faisaient rien sur le vrai matériel.
- (sketch du 11 novembre) La DEL n'était jamais verte : à la consigne elle restait rouge avec `ROUGE: PELT OFF`.
- Le pont en H coupait le Peltier 5 ms à **chaque** tour de `loop()` : il ne commute plus que lorsque l'état change.
- La lecture de la sonde bloquait la boucle ~750 ms par seconde (`setWaitForConversion(false)`).
- IsolationForest entraîné sur 8 points inventés : il voyait une anomalie dès que la température s'éloignait de 42 / 19 / 27 / 25 °C (ex. un yaourt qui chauffe à 30 °C).
- Prévision à 10 min calculée sur ~75 s de mesures : fenêtre portée à 10 min.
- `requirements.txt` : `opencv-python-headless` ne pouvait pas ouvrir la fenêtre caméra ; `scikit-learn`, `mediapipe`, `aliot-py`, `mfrc522` manquaient.
- Fonctions `envoyer_plusieurs` / `arreter_climat` définies deux fois.
- Le buzzer de fin continuait après la fermeture du labo.

### Matériel
- Pompe : relais sur D5. Pompe **5 V** : ne plus la brancher sur le 12 V.
- Capteur d'eau : **dans le bain-marie**, au niveau minimum.
- RC-522 : sur le **Pi** en 3,3 V.

## v0.1 (itérations 1 à 4)
Voir `Desktop\fermentation-lab` (FERMIA.md, app.py, fermentation_lab.ino) et `Desktop\Objets-aliot` (Fermia.py, fermia.ino de l'itération 4).
