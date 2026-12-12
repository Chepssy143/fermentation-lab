# Changelog — Fermia Lab

## v0.2 (12 décembre 2026)

### Nouveau
- **Pompe retirée** : le bain-marie se remplit à la main. Le capteur d'eau, placé dans le bain, déclenche l'alarme `REMPLIR LE BAIN` (DEL rouge + double bip). La broche D5 est libre.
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
- Pompe : **retirée** (c'était une pompe 5 V branchée sur le 12 V). D5 libre.
- Capteur d'eau : **dans le bain-marie**, au niveau minimum.
- RC-522 : sur le **Pi** en 3,3 V.

## v0.1 (itérations 1 à 4)
Voir `Desktop\fermentation-lab` (FERMIA.md, app.py, fermentation_lab.ino) et `Desktop\Objets-aliot` (Fermia.py, fermia.ino de l'itération 4).
