# Fermia — fermentation intelligente

Fermia, c’est un petit labo qui fermente tout seul (yaourt, bière, pâte, terre) : il tient la température, surveille l’eau et l’air, et ne s’ouvre qu’avec un badge ou la voix. On peut aussi le commander depuis un site, comme une maison connectée. L’Arduino s’occupe des capteurs et du chaud/froid ; le Raspberry Pi, de l’écran, de la caméra, du badge et de la voix.

L’IA (prédiction de fin + anomalies) vient **plus tard**.

Guide : **[FERMIA.md](FERMIA.md)** (présentation, câblage ventilos/Peltier, pins Uno pleines) · accès : **[raspberry/VOIX_RFID.md](raspberry/VOIX_RFID.md)** · écran Pi : **[raspberry/DASHBOARD.md](raspberry/DASHBOARD.md)**

- Arduino : `arduino/fermentation_lab/fermentation_lab.ino`
- Python : `raspberry/app.py`
