"""
Fermia Lab v0.2 - auto-test de l'Arduino (lecture seule par defaut).

  python test_fermia.py              -> ecoute 20 s, verifie les DATA;
  python test_fermia.py --actifs     -> teste aussi les commandes (bouge les relais / Peltier)

Avant : fermer le Moniteur serie de l'IDE et arreter projet.py.
Port force : $env:ARDUINO_PORT="COM3"
"""
import os
import re
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial manquant : python -m pip install pyserial")

CHAMPS_ATTENDUS = ["temp", "sp", "mode", "peltier", "fan", "pump", "air", "aq", "water", "wet",
                   "profile", "ok", "lock", "done", "buzz", "ai"]
CHAMPS_OPTION = {"lcd": "texte LCD"}


def ok(msg):
    print(f"  [OK]   {msg}")


def ko(msg):
    print(f"  [PROB] {msg}")


def info(msg):
    print(f"  [info] {msg}")


def trouver_port():
    force = os.environ.get("ARDUINO_PORT")
    ports = list(list_ports.comports())
    print("Ports vus :")
    for p in ports:
        print(f"   {p.device:8} {p.description}")
    if force:
        return force
    for p in ports:
        t = f"{p.device} {p.description}".lower()
        if any(x in t for x in ("arduino", "ch340", "usb-serial", "usb serial", "usbmodem", "ttyacm", "ttyusb", "cp210")):
            return p.device
    return ports[0].device if len(ports) == 1 else None


def lire_data(ser, duree):
    lignes = []
    fin = time.time() + duree
    while time.time() < fin:
        brut = ser.readline().decode("utf-8", errors="ignore").strip()
        if brut:
            print(f"     << {brut}")
            if brut.startswith("DATA;"):
                lignes.append(brut)
    return lignes


def parser(ligne):
    d = dict(re.findall(r"([a-z]+)=([^;]+)", ligne.split(";lcd=")[0].lower()))
    m = re.search(r";lcd=(.*)$", ligne, re.I)
    if m:
        d["lcd"] = m.group(1)
    return d


def dernier_etat(ser, attente=12):
    lignes = lire_data(ser, attente)
    return parser(lignes[-1]) if lignes else None


def envoyer(ser, cmd):
    print(f"     >> {cmd}")
    ser.write((cmd + "\n").encode())
    ser.flush()


def verifier_data(d):
    print("\n2) Contenu des DATA;")
    manquants = [c for c in CHAMPS_ATTENDUS if c not in d]
    if manquants:
        ko(f"champs manquants : {manquants}")
    else:
        ok("tous les champs de base sont presents")
    for c, nom in CHAMPS_OPTION.items():
        (ok if c in d else info)(f"{nom} ({c}) : {'present' if c in d else 'absent de ce sketch'}")

    try:
        t = float(d.get("temp", "nan"))
        if d.get("ok") == "1" and -10 < t < 60:
            ok(f"sonde DS18B20 : {t:.2f} C")
        else:
            ko(f"sonde DS18B20 : temp={d.get('temp')} ok={d.get('ok')} -> verifier D2 + 4,7 kOhm")
    except ValueError:
        ko("temperature illisible")

    try:
        a = int(float(d.get("air", "-1")))
        if a <= 0:
            ko("MQ-135 lit 0 -> AO pas sur A0 ?")
        elif a >= 1020:
            ko("MQ-135 lit 1023 -> sature (5 V ? chauffe 2-3 min ?)")
        else:
            ok(f"MQ-135 : {a} ({d.get('aq', '?').upper()})")
    except ValueError:
        ko("valeur air illisible")

    if "water" in d:
        (ok if d.get("wet") == "1" else ko)(f"eau du bain : {d['water']} ({'OK' if d.get('wet') == '1' else 'BASSE -> remplir a la main'})")
    info(f"profil={d.get('profile','?').upper()} mode={d.get('mode','?').upper()} "
         f"peltier={d.get('peltier','?').upper()} ventilo={d.get('fan')} "
         f"labo={'ferme' if d.get('lock') == '1' else 'ouvert'} fini={d.get('done')}")


def tester(ser, nom, cmd, attendu):
    envoyer(ser, cmd)
    d = dernier_etat(ser, 12)
    if d is None:
        ko(f"{nom} : plus de DATA recu")
        return
    rate = {k: (d.get(k), v) for k, v in attendu.items() if (d.get(k) or "").lower() != v.lower()}
    if rate:
        ko(f"{nom} : ignore ou different -> {rate}  (recu, attendu)")
    else:
        ok(f"{nom} : l'Arduino a bien applique {cmd}")


def tests_actifs(ser):
    print("\n3) Commandes (12 V allume = Peltier / ventilos vont bouger)")
    if input("   Continuer ? (o/n) ").strip().lower() != "o":
        return
    tester(ser, "Fermer le labo", "CMD;LOCK", {"lock": "1"})
    tester(ser, "Badge OK + ouvrir", "CMD;BIP=OK;UNLOCK", {"lock": "0"})
    tester(ser, "Profil DEMO", "CMD;PROFILE=DEMO", {"profile": "demo", "sp": "18.00"})
    tester(ser, "Chauffe manuelle", "CMD;PELTIER=HEAT", {"peltier": "heat", "mode": "manual", "fan": "1"})
    tester(ser, "Froid manuel", "CMD;PELTIER=COOL", {"peltier": "cool", "fan": "1"})
    tester(ser, "Stop Peltier", "CMD;PELTIER=OFF", {"peltier": "off"})
    tester(ser, "Ventilo ON (von)", "CMD;FAN=1", {"fan": "1"})
    tester(ser, "Ventilo OFF (voff)", "CMD;FAN=0", {"fan": "0"})
    tester(ser, "IA anomalie -> LED rouge", "IA;STATE=ANOMALIE", {"ai": "anomalie"})
    tester(ser, "IA normal", "IA;STATE=NORMAL", {"ai": "normal"})
    tester(ser, "Retour YAOURT AUTO", "CMD;PROFILE=YAOURT", {"profile": "yaourt", "mode": "auto"})
    print("   Regarde aussi : LED (orange chauffe/froid, rouge probleme, vert OK),")
    print("   LCD, relais qui claquent, petit radiateur chaud puis froid, bips du badge.")


def main():
    print("1) Connexion")
    port = trouver_port()
    if not port:
        sys.exit("  Aucun port Arduino trouve. Cable USB de donnees ? Essaie : $env:ARDUINO_PORT=\"COM3\"")
    try:
        ser = serial.Serial(port, 9600, timeout=1)
    except serial.SerialException as exc:
        sys.exit(f"  Impossible d'ouvrir {port} : {exc}\n  -> fermer le Moniteur serie / Fermia.py")
    ok(f"port {port} ouvert (l'Uno redemarre, attente 3 s)")
    time.sleep(3)

    lignes = lire_data(ser, 20)
    if not lignes:
        ko("aucune ligne DATA; en 20 s -> mauvais sketch, mauvais port ou 9600 bauds ?")
        return
    ok(f"{len(lignes)} lignes DATA; recues")
    verifier_data(parser(lignes[-1]))

    if "--actifs" in sys.argv:
        tests_actifs(ser)
    else:
        print("\nPour tester les commandes : python test_fermia.py --actifs")
    ser.close()


if __name__ == "__main__":
    main()
