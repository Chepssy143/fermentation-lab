/*
 * FERMIA LAB v0.2 — projet.ino (Arduino Uno)
 *
 * Role de l'Uno : capteurs + actionneurs en temps reel.
 * Le Raspberry Pi (projet.py) envoie des "CMD;" / "IA;" et recoit des "DATA;" a 9600 bauds.
 *
 * Nouveau en v0.2 :
 *  - Pompe (relais D5) : circule pendant la chauffe, vide le bain a la fin ; jamais a sec
 *  - Le bain-marie se remplit a la main. Le capteur d'eau (dans le bain)
 *    declenche une ALARME quand le niveau est trop bas (LED rouge, bips, "REMPLIR LE BAIN")
 *  - Labo VERROUILLE au demarrage : il faut badger (RFID sur le Pi) -> CMD;UNLOCK
 *  - Bips de badge (CMD;BIP=OK / CMD;BIP=NON)
 *  - Etat de l'IA (IA;STATE=...) affiche sur LCD + LED
 *  - Corrections : LED verte quand tout va bien, pont en H commute seulement quand ca change,
 *    ventilo / buzzer manuels qui restent manuels
 */

#include <OneWire.h>
#include <DallasTemperature.h>
#include <LiquidCrystal.h>

LiquidCrystal lcd(8, 9, 10, 11, 12, 13);   // RS, E, D4, D5, D6, D7

// ---------------- REGLAGES ----------------
const bool LABO_FERME_AU_DEMARRAGE = false; // RFID pas encore branche (remettre true pour exiger le badge)
const bool POMPE_ACTIVE = true;             // pompe activee (false pour la desactiver)
const bool CAPTEUR_EAU_ACTIF = false;       // capteur d'eau desactive : aucune alarme "remplir"
const bool RELAIS_ACTIF_LOW = false;        // nos modules relais : ON = HIGH (true si ON = LOW)

// ---------------- BROCHES ----------------
const uint8_t PIN_DS18B20 = 2;      // sonde T (pull-up 4,7 kOhm)
const uint8_t PIN_BOUTON = 3;       // court = profil suivant, long = AUTO/MAN
const uint8_t PIN_LED_R = 4;        // DEL RVB cathode commune
const uint8_t PIN_POMPE = 5;        // relais pompe (pompe 5 V, PAS de 12 V)
const uint8_t PIN_PELTIER_IN1 = 6;  // L298N IN1 = CHAUD
const uint8_t PIN_VENTILO = 7;      // relais ventilos du bloc Peltier
const uint8_t PIN_MQ = A0;          // MQ-135 (air)
const uint8_t PIN_PELTIER_IN2 = A1; // L298N IN2 = FROID
const uint8_t PIN_LED_G = A2;
const uint8_t PIN_LED_B = A3;
const uint8_t PIN_BUZZER = A4;
const uint8_t PIN_EAU = A5;         // capteur de niveau DANS le bain-marie

// ---------------- SEUILS ----------------
const int SEUIL_AIR_BON = 250;
const int SEUIL_AIR_MAUV = 450;
const int EAU_BAS = 250;            // sous ce niveau : alarme "remplir" (A CALIBRER)
const float HYSTERESIS = 0.5;
const float TEMP_MAX_SECURITE = 45.0;
const float TEMP_MIN_SECURITE = 3.0;

const unsigned long INTERVALLE_SONDE_MS = 1000;
const unsigned long INTERVALLE_LCD_MS = 400;
const unsigned long INTERVALLE_SERIE_MS = 3000;
const unsigned long ANTIREBOND_MS = 40;
const unsigned long APPUI_LONG_MS = 800;
const unsigned long DUREE_YAOURT_MS = 6UL * 3600UL * 1000UL;
const unsigned long DUREE_PATE_MS = 75UL * 60UL * 1000UL;
const unsigned long DUREE_DEMO_MS = 20UL * 1000UL;
const unsigned long BIERE_CALME_MS = 3UL * 60UL * 1000UL;
const unsigned long BIERE_MIN_MS = 60UL * 1000UL;
const unsigned long VIDANGE_MAX_MS = 3UL * 60UL * 1000UL;  // duree max de la vidange
const unsigned long EAU_STABLE_MS = 3000;                  // eau presente 3 s avant de (re)pomper

enum Profile { PROF_YAOURT, PROF_BIERE, PROF_PATE, PROF_TERRE, PROF_DEMO };
const uint8_t NB_PROFILS = 5;
enum Peltier { PELT_OFF, PELT_HEAT, PELT_COOL };
enum Raison {
  R_FERME, R_FINI, R_SONDE, R_EAU, R_AIR, R_IA, R_CLIM, R_OK
};

OneWire oneWire(PIN_DS18B20);
DallasTemperature sonde(&oneWire);

// ---------------- ETAT ----------------
Profile profil = PROF_YAOURT;
bool modeAuto = true;
Peltier peltier = PELT_OFF;          // etat reel du pont en H
Peltier peltierManuel = PELT_OFF;    // ce qu'on veut en mode MANUEL
bool sondeOk = false;
bool labOuvert = true;
bool fermentationFinie = false;
bool airAEteActif = false;

bool ventiloOn = false;
bool ventiloManuel = false;
bool ventiloManuelOn = false;

bool pompeOn = false;
bool pompeManuel = false;
bool pompeManuelOn = false;
bool vidangeEnCours = false;
unsigned long tVidange = 0, tEauAbsente = 0;

bool buzzerManuel = false;
bool buzzerManuelOn = false;
bool bipFait = false;
int phaseBip = 0;
int bipsCmd = 0;                     // bips demandes par le Pi (badge)
unsigned long tBip = 0;
unsigned long tBipCmd = 0;

char etatIA[16] = "NORMAL";
bool iaAlerte = false;

int airBrut = 0;
int airTest = -1;                    // CMD;AIR=600 : faux air pour tester (-1 = capteur)
int eauBrut = 0;
float tempReelle = 20.0;
float tempSimu = 20.0;
float consigne = 42.0;

unsigned long tSonde = 0, tLcd = 0, tSerie = 0, tSimu = 0;
unsigned long tDebutProfil = 0, tAirCalme = 0;

bool boutonPrec = HIGH;
unsigned long tFrontBas = 0;
bool appuiLongFait = false;

String rx = "";

// ---------------- OUTILS ----------------
float consigneDuProfil(Profile p) {
  switch (p) {
    case PROF_YAOURT: return 42.0;
    case PROF_BIERE:  return 19.0;
    case PROF_PATE:   return 27.0;
    case PROF_TERRE:  return 25.0;
    case PROF_DEMO:   return 18.0;
  }
  return 42.0;
}

const char* nomProfil(Profile p) {
  switch (p) {
    case PROF_YAOURT: return "YAOURT";
    case PROF_BIERE:  return "BIERE";
    case PROF_PATE:   return "PATE";
    case PROF_TERRE:  return "TERRE";
    case PROF_DEMO:   return "DEMO";
  }
  return "YAOURT";
}

const char* nomPeltier(Peltier p) {
  if (p == PELT_HEAT) return "HEAT";
  if (p == PELT_COOL) return "COOL";
  return "OFF";
}

const char* etiquetteAir() {
  if (airBrut < SEUIL_AIR_BON) return "BON";
  if (airBrut < SEUIL_AIR_MAUV) return "MOY";
  return "MAUV";
}

bool profilBainMarie() {
  return profil == PROF_YAOURT || profil == PROF_BIERE || profil == PROF_DEMO;
}

bool eauOk() {
  if (!CAPTEUR_EAU_ACTIF || !profilBainMarie()) return true;
  return eauBrut >= EAU_BAS;
}

float temperatureUtile() {
  return (profil == PROF_DEMO) ? tempSimu : tempReelle;
}

void rgb(bool r, bool g, bool b) {
  digitalWrite(PIN_LED_R, r ? HIGH : LOW);
  digitalWrite(PIN_LED_G, g ? HIGH : LOW);
  digitalWrite(PIN_LED_B, b ? HIGH : LOW);
}

void ecrireRelais(uint8_t pin, bool on) {
  if (RELAIS_ACTIF_LOW) digitalWrite(pin, on ? LOW : HIGH);
  else digitalWrite(pin, on ? HIGH : LOW);
}

// ---------------- PELTIER (pont en H L298N) ----------------
// On ne touche au pont QUE si l'etat change (v0.1 le coupait 5 ms a chaque tour de loop).
void appliquerPeltier(Peltier p) {
  if (p == peltier) return;
  digitalWrite(PIN_PELTIER_IN1, LOW);
  digitalWrite(PIN_PELTIER_IN2, LOW);
  delay(5);                                   // temps mort avant d'inverser le courant
  if (p == PELT_HEAT) digitalWrite(PIN_PELTIER_IN1, HIGH);
  else if (p == PELT_COOL) digitalWrite(PIN_PELTIER_IN2, HIGH);
  peltier = p;
}

void reguler() {
  if (!labOuvert || fermentationFinie) { appliquerPeltier(PELT_OFF); return; }
  float t = temperatureUtile();
  if (!sondeOk && profil != PROF_DEMO) { appliquerPeltier(PELT_OFF); return; }
  if (t >= TEMP_MAX_SECURITE) { appliquerPeltier(PELT_COOL); return; }
  if (t <= TEMP_MIN_SECURITE) { appliquerPeltier(PELT_HEAT); return; }
  if (!modeAuto) { appliquerPeltier(peltierManuel); return; }

  if (t < consigne - HYSTERESIS) appliquerPeltier(PELT_HEAT);
  else if (t > consigne + HYSTERESIS) appliquerPeltier(PELT_COOL);
  else appliquerPeltier(PELT_OFF);
}

// Les 2 ventilos tournent des que le Peltier est ON (sinon il grille) ou si l'air est MAUV.
void gererVentilo() {
  bool voulu;
  if (ventiloManuel) voulu = ventiloManuelOn;
  else voulu = (peltier != PELT_OFF) ||
               (labOuvert && !fermentationFinie && airBrut >= SEUIL_AIR_MAUV);
  if (peltier != PELT_OFF) voulu = true;      // securite Peltier : jamais sans ventilo
  ventiloOn = voulu;
  ecrireRelais(PIN_VENTILO, ventiloOn);
}

// ---------------- POMPE ----------------
// Jamais sans eau (meme en manuel). Auto : circule pendant la chauffe des profils bain-marie.
void gererPompe() {
  unsigned long m = millis();
  bool eau = eauBrut >= EAU_BAS;
  if (!eau) tEauAbsente = m;
  if (vidangeEnCours && (!eau || m - tVidange >= VIDANGE_MAX_MS)) vidangeEnCours = false;

  bool voulu;
  if (vidangeEnCours) voulu = true;
  else if (pompeManuel) voulu = pompeManuelOn;
  else voulu = (peltier == PELT_HEAT) && profilBainMarie();

  pompeOn = POMPE_ACTIVE && labOuvert && voulu && eau && (vidangeEnCours || m - tEauAbsente >= EAU_STABLE_MS);
  ecrireRelais(PIN_POMPE, pompeOn);
}

// ---------------- CYCLE / PROFILS ----------------
void resetCycle() {
  fermentationFinie = false;
  airAEteActif = false;
  bipFait = false;
  phaseBip = 0;
  tDebutProfil = millis();
  tAirCalme = 0;
  ventiloManuel = false;
  buzzerManuel = false;
  pompeManuel = false;
  vidangeEnCours = false;
}

void demarrerVidange() {
  pompeManuel = false;
  if (POMPE_ACTIVE && profilBainMarie() && eauBrut >= EAU_BAS) { vidangeEnCours = true; tVidange = millis(); }
}

void changerProfil(Profile p) {
  profil = p;
  consigne = consigneDuProfil(p);
  modeAuto = true;
  if (p == PROF_DEMO) tempSimu = 20.0;
  resetCycle();
}

void gererBouton() {
  bool etat = digitalRead(PIN_BOUTON);
  unsigned long m = millis();

  if (boutonPrec == HIGH && etat == LOW && (m - tFrontBas) > ANTIREBOND_MS) {
    tFrontBas = m;
    appuiLongFait = false;
  }
  if (etat == LOW && !appuiLongFait && (m - tFrontBas) >= APPUI_LONG_MS) {
    appuiLongFait = true;
    modeAuto = !modeAuto;
    if (!modeAuto) peltierManuel = PELT_OFF;
  }
  if (boutonPrec == LOW && etat == HIGH) {
    unsigned long duree = m - tFrontBas;
    if (!appuiLongFait && duree >= ANTIREBOND_MS && duree < APPUI_LONG_MS && labOuvert) {
      changerProfil((Profile)((profil + 1) % NB_PROFILS));
    }
  }
  boutonPrec = etat;
}

void verifierFin() {
  if (!labOuvert || fermentationFinie) return;
  unsigned long m = millis();
  unsigned long age = m - tDebutProfil;

  if (profil == PROF_YAOURT && age >= DUREE_YAOURT_MS) fermentationFinie = true;
  if (profil == PROF_PATE && age >= DUREE_PATE_MS) fermentationFinie = true;
  if (profil == PROF_DEMO && age >= DUREE_DEMO_MS) fermentationFinie = true;

  if (profil == PROF_BIERE && age >= BIERE_MIN_MS) {
    if (airBrut >= SEUIL_AIR_BON) {
      airAEteActif = true;
      tAirCalme = 0;
    } else if (airAEteActif) {
      if (tAirCalme == 0) tAirCalme = m;
      if (m - tAirCalme >= BIERE_CALME_MS) fermentationFinie = true;
    }
  }
  if (fermentationFinie) {
    appliquerPeltier(PELT_OFF);
    demarrerVidange();
    phaseBip = 0;
    bipFait = false;
  }
}

// ---------------- LED / BUZZER ----------------
Raison raison() {
  if (!labOuvert) return R_FERME;
  if (fermentationFinie) return R_FINI;
  if (!sondeOk && profil != PROF_DEMO) return R_SONDE;
  if (profilBainMarie() && !eauOk()) return R_EAU;
  if (airBrut >= SEUIL_AIR_MAUV) return R_AIR;
  if (iaAlerte) return R_IA;
  if (peltier != PELT_OFF) return R_CLIM;
  return R_OK;
}

void gererLed() {
  unsigned long m = millis();
  bool clignote = (m / 400) % 2;
  switch (raison()) {
    case R_FERME:       rgb(false, false, clignote); break;      // bleu clignote : badgez
    case R_FINI:        rgb(false, clignote, false); break;      // vert clignote : fini
    case R_SONDE:       rgb((m / 120) % 2, false, false); break; // rouge rapide : sonde HS
    case R_CLIM:        rgb(true, true, false); break;           // orange : chauffe / froid
    case R_OK:          rgb(false, true, false); break;          // vert : tout va bien
    default:            rgb(true, false, false); break;          // rouge : probleme
  }
}

void buzzerOff() { noTone(PIN_BUZZER); digitalWrite(PIN_BUZZER, LOW); }
void buzzerOn(int hz) { tone(PIN_BUZZER, hz); }

void gererBuzzer() {
  unsigned long m = millis();

  if (buzzerManuel) {                       // CMD;BUZZER=0/1 : priorite absolue (silence)
    if (buzzerManuelOn) buzzerOn(2700); else buzzerOff();
    return;
  }
  if (bipsCmd > 0) {                        // bips de badge : ON 120 ms / OFF 120 ms
    unsigned long c = (m - tBipCmd) % 240UL;
    if (c < 120) buzzerOn(3000); else buzzerOff();
    if (m - tBipCmd >= 240UL * bipsCmd) { bipsCmd = 0; buzzerOff(); }
    return;
  }
  if (!labOuvert) { buzzerOff(); return; }  // labo ferme : silence
  if (fermentationFinie) {                  // 6 bips de fin (apres la vidange)
    if (vidangeEnCours) { buzzerOff(); return; }
    if (bipFait) { buzzerOff(); return; }
    if (phaseBip == 0) { buzzerOn(2700); tBip = m; phaseBip = 1; return; }
    unsigned long duree = (phaseBip % 2 == 1) ? 450 : 120;
    if (m - tBip >= duree) {
      tBip = m;
      phaseBip++;
      if (phaseBip % 2 == 1) buzzerOn(2700); else buzzerOff();
    }
    if (phaseBip > 11) { buzzerOff(); bipFait = true; }
    return;
  }
  Raison r = raison();
  bool probleme = (r == R_SONDE || r == R_EAU || r == R_AIR);
  if (!probleme) { buzzerOff(); return; }
  unsigned long c = m % 2500UL;             // alarme : double bip toutes les 2,5 s
  if (c < 220 || (c >= 340 && c < 560)) buzzerOn(3200); else buzzerOff();
}

// ---------------- LCD ----------------
String pad16(String s) {
  while (s.length() < 16) s += ' ';
  if (s.length() > 16) s = s.substring(0, 16);
  return s;
}

void texteLcd(String& l1, String& l2) {
  if (!labOuvert) { l1 = pad16("FERMIA FERME"); l2 = pad16("BADGEZ CARTE"); return; }
  if (fermentationFinie) {
    l1 = pad16("FERMENT. FINIE");
    l2 = vidangeEnCours ? pad16("VIDANGE POMPE") : pad16(String(nomProfil(profil)) + "  BIP!");
    return;
  }
  float t = temperatureUtile();
  String haut = "T:";
  if (t < 10) haut += ' ';
  haut += String(t, 1);
  haut += "C ";
  haut += nomProfil(profil);
  l1 = pad16(haut);

  switch (raison()) {
    case R_SONDE:       l2 = pad16("ROUGE: SONDE HS"); return;
    case R_EAU:         l2 = pad16("REMPLIR LE BAIN"); return;
    case R_AIR:         l2 = pad16("ROUGE: AIR MAUV"); return;
    case R_IA:          l2 = pad16(String("IA:") + etatIA); return;
    default: break;
  }
  unsigned long cycle = (millis() / 2000) % 3;    // alterne : climat / air / IA
  if (cycle == 1) {
    l2 = pad16(String("AIR ") + etiquetteAir() + " " + String(airBrut));
  } else if (cycle == 2) {
    l2 = pad16(String("IA:") + etatIA);
  } else {
    String bas = modeAuto ? "AUTO " : "MAN  ";
    if (peltier == PELT_HEAT) bas += "CHAUFFE ";
    else if (peltier == PELT_COOL) bas += "FROID ";
    else bas += "OK ";
    bas += String((int)consigne);
    bas += "C";
    l2 = pad16(bas);
  }
}

// Les parasites (relais, pompe, Peltier) peuvent desynchroniser le LCD : on le reinitialise
// apres chaque commutation et toutes les 30 s.
void surveillerLcd() {
  static uint8_t avant = 0;
  static unsigned long tChange = 0, tInit = 0;
  static bool aRefaire = false;
  unsigned long m = millis();
  uint8_t maintenant = (uint8_t)peltier | (ventiloOn << 2) | (pompeOn << 3);
  if (maintenant != avant) { avant = maintenant; tChange = m; aRefaire = true; }
  if ((aRefaire && m - tChange >= 300) || m - tInit >= 30000UL) {
    aRefaire = false;
    tInit = m;
    lcd.begin(16, 2);
    tLcd = m - INTERVALLE_LCD_MS;             // reecrire le texte tout de suite
  }
}

void actualiserLcd() {
  String l1, l2;
  texteLcd(l1, l2);
  lcd.setCursor(0, 0); lcd.print(l1);
  lcd.setCursor(0, 1); lcd.print(l2);
}

// ---------------- SERIE : DATA ----------------
void envoyerData() {
  Serial.print(F("DATA;temp="));   Serial.print(temperatureUtile(), 2);
  Serial.print(F(";sp="));         Serial.print(consigne, 2);
  Serial.print(F(";mode="));       Serial.print(modeAuto ? F("AUTO") : F("MANUAL"));
  Serial.print(F(";peltier="));    Serial.print(nomPeltier(peltier));
  Serial.print(F(";fan="));        Serial.print(ventiloOn ? 1 : 0);
  Serial.print(F(";pump="));       Serial.print(pompeOn ? 1 : 0);
  Serial.print(F(";air="));        Serial.print(airBrut);
  Serial.print(F(";aq="));         Serial.print(etiquetteAir());
  Serial.print(F(";water="));      Serial.print(eauBrut);
  Serial.print(F(";wet="));        Serial.print(eauOk() ? 1 : 0);
  Serial.print(F(";profile="));    Serial.print(nomProfil(profil));
  Serial.print(F(";ok="));         Serial.print((sondeOk || profil == PROF_DEMO) ? 1 : 0);
  Serial.print(F(";lock="));       Serial.print(labOuvert ? 0 : 1);
  Serial.print(F(";done="));       Serial.print(fermentationFinie ? 1 : 0);
  Serial.print(F(";buzz="));       Serial.print((buzzerManuel && buzzerManuelOn) ? 1 : 0);
  Serial.print(F(";ai="));         Serial.print(etatIA);
  String l1, l2;
  texteLcd(l1, l2);
  l1.replace(';', ' ');
  l2.replace(';', ' ');
  Serial.print(F(";lcd="));        Serial.print(l1); Serial.print(F(" | ")); Serial.println(l2);
}

// ---------------- SERIE : COMMANDES ----------------
String champ(const String& ligne, const char* cle) {
  int pos = ligne.indexOf(cle);
  if (pos < 0) return "";
  String v = ligne.substring(pos + strlen(cle));
  int sep = v.indexOf(';');
  if (sep >= 0) v = v.substring(0, sep);
  v.trim();
  return v;
}

Profile profilDepuisNom(const String& n) {
  if (n == "BIERE" || n == "BIERRE" || n == "BEER") return PROF_BIERE;
  if (n == "PATE") return PROF_PATE;
  if (n == "TERRE") return PROF_TERRE;
  if (n == "DEMO") return PROF_DEMO;
  return PROF_YAOURT;
}

void traiterIA(const String& ligne) {
  String etat = champ(ligne, "STATE=");
  if (etat.length() == 0) return;
  etat.toCharArray(etatIA, sizeof(etatIA));
  iaAlerte = etat.indexOf("ANOMALIE") >= 0 || etat.indexOf("DERIVE") >= 0;
}

void traiterCommande(String ligne) {
  ligne.trim();
  ligne.toUpperCase();
  if (ligne.startsWith("IA;")) { traiterIA(ligne); return; }
  if (!ligne.startsWith("CMD;")) return;

  String bip = champ(ligne, "BIP=");                 // bips de badge (marche meme labo ferme)
  if (bip == "OK") { bipsCmd = 1; tBipCmd = millis(); }
  else if (bip == "NON") { bipsCmd = 3; tBipCmd = millis(); }

  if (ligne.indexOf("UNLOCK") >= 0) { labOuvert = true; resetCycle(); return; }
  if (ligne.indexOf("LOCK") >= 0) { labOuvert = false; appliquerPeltier(PELT_OFF); vidangeEnCours = false; pompeManuel = false; return; }
  if (!labOuvert) return;                             // labo ferme : on ignore le reste

  if (ligne.indexOf("DONE") >= 0) {
    fermentationFinie = true;
    appliquerPeltier(PELT_OFF);
    demarrerVidange();
    phaseBip = 0;
    bipFait = false;
    return;
  }

  String p = champ(ligne, "PROFILE=");
  if (p.length() > 0) changerProfil(profilDepuisNom(p));

  String sp = champ(ligne, "SP=");
  if (sp.length() > 0) consigne = constrain(sp.toFloat(), 4.0, 45.0);

  String mode = champ(ligne, "MODE=");
  if (mode == "AUTO") {
    modeAuto = true;
    ventiloManuel = false; buzzerManuel = false; pompeManuel = false;
  } else if (mode == "MANUAL") {
    modeAuto = false;
    peltierManuel = PELT_OFF;
  }

  String pe = champ(ligne, "PELTIER=");
  if (pe.length() > 0) pompeManuel = false;          // la pompe suit a nouveau le climat
  if (pe == "OFF") vidangeEnCours = false;           // "stop" arrete aussi la vidange
  if (pe == "HEAT")      { modeAuto = false; peltierManuel = PELT_HEAT; }
  else if (pe == "COOL") { modeAuto = false; peltierManuel = PELT_COOL; }
  else if (pe == "OFF")  { modeAuto = false; peltierManuel = PELT_OFF; }

  String fa = champ(ligne, "FAN=");
  if (fa == "AUTO") ventiloManuel = false;
  else if (fa.length() > 0) { ventiloManuel = true; ventiloManuelOn = (fa != "0" && fa != "OFF"); }

  String po = champ(ligne, "PUMP=");
  if (po == "AUTO") pompeManuel = false;
  else if (po.length() > 0) {
    pompeManuel = true; pompeManuelOn = (po != "0" && po != "OFF");
    vidangeEnCours = false;
  }

  String ai = champ(ligne, "AIR=");
  if (ai == "AUTO") airTest = -1;
  else if (ai.length() > 0) { airTest = constrain(ai.toInt(), 0, 1023); airBrut = airTest; }

  String bz = champ(ligne, "BUZZER=");
  if (bz == "AUTO") buzzerManuel = false;
  else if (bz.length() > 0) { buzzerManuel = true; buzzerManuelOn = (bz != "0" && bz != "OFF"); }
}

void lireSerie() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n') { traiterCommande(rx); rx = ""; }
    else if (c != '\r' && rx.length() < 100) rx += c;
  }
}

// ---------------- SETUP / LOOP ----------------
void setup() {
  pinMode(PIN_BOUTON, INPUT_PULLUP);
  pinMode(PIN_LED_R, OUTPUT);
  pinMode(PIN_LED_G, OUTPUT);
  pinMode(PIN_LED_B, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_VENTILO, OUTPUT);
  pinMode(PIN_POMPE, OUTPUT);
  pinMode(PIN_PELTIER_IN1, OUTPUT);
  pinMode(PIN_PELTIER_IN2, OUTPUT);
  pinMode(PIN_MQ, INPUT);
  pinMode(PIN_EAU, INPUT);

  digitalWrite(PIN_PELTIER_IN1, LOW);
  digitalWrite(PIN_PELTIER_IN2, LOW);
  ecrireRelais(PIN_VENTILO, false);
  ecrireRelais(PIN_POMPE, false);
  rgb(false, false, false);
  buzzerOff();

  Serial.begin(9600);
  sonde.begin();
  sonde.setResolution(12);
  sonde.setWaitForConversion(false);   // ne bloque pas la loop 750 ms
  sonde.requestTemperatures();

  lcd.begin(16, 2);
  lcd.clear();
  lcd.setCursor(0, 0); lcd.print(F("FERMIA LAB v0.2"));
  lcd.setCursor(0, 1); lcd.print(F("5 profils + IA"));
  delay(1500);

  changerProfil(PROF_YAOURT);
  labOuvert = !LABO_FERME_AU_DEMARRAGE;
  modeAuto = false;                    // Peltier ARRETE au demarrage (CMD;MODE=AUTO pour reguler)
  peltierManuel = PELT_OFF;
  lcd.clear();
}

void loop() {
  unsigned long m = millis();

  gererBouton();
  lireSerie();

  if (m - tSonde >= INTERVALLE_SONDE_MS) {
    tSonde = m;
    float lu = sonde.getTempCByIndex(0);     // resultat de la conversion lancee il y a 1 s
    sondeOk = (lu > -50 && lu < 80 && lu != DEVICE_DISCONNECTED_C);
    if (sondeOk) tempReelle = lu;
    sonde.requestTemperatures();             // prochaine mesure
    airBrut = (airTest >= 0) ? airTest : analogRead(PIN_MQ);
    eauBrut = analogRead(PIN_EAU);
  }

  if (profil == PROF_DEMO && m - tSimu >= 300) {   // DEMO : temperature simulee
    tSimu = m;
    if (peltier == PELT_HEAT) tempSimu += 0.25;
    else if (peltier == PELT_COOL) tempSimu -= 0.25;
    tempSimu = constrain(tempSimu, 2.0, 50.0);
  }

  verifierFin();
  reguler();
  gererVentilo();
  gererPompe();
  gererLed();
  gererBuzzer();

  surveillerLcd();
  m = millis();
  if (m - tLcd >= INTERVALLE_LCD_MS) { tLcd = m; actualiserLcd(); }
  if (m - tSerie >= INTERVALLE_SERIE_MS) { tSerie = m; envoyerData(); }
}
