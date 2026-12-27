#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gravel-Kalender Österreich, Italien & Slowenien.

Ruft die Quellen ab und erzeugt index.html (Startseite mit Karte) und
kalender.html (Liste, Monat, Woche) aus den beiden Vorlagen.
Braucht nur Python 3.9 oder neuer, keine Zusatzpakete.

Grundsätze
- Es werden keine Termine erfunden. Das Datum wird bei jedem Lauf frisch von der
  Seite des Veranstalters (veranstalter.json) oder des Verbands gelesen.
  Unbestätigtes ist gekennzeichnet.
- Fällt eine Quelle aus, bleiben ihre alten Daten erhalten, und die Seite zeigt
  einen Hinweis.
- Vor jedem Abruf wird die robots.txt der Seite beachtet. Sammelkalender, die eine
  Übernahme untersagen, und Facebook werden nur verlinkt.
- Übernommen werden nur Eckdaten, keine fremden Texte und keine Kontaktdaten.
- Die Karte (index.html) braucht Koordinaten: Bei Veranstaltern stehen sie in
  veranstalter.json, alle anderen Orte werden einmal bei Wikipedia nachgeschlagen und
  in orte.json gemerkt.
"""

import hashlib
import html
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode, urljoin, urlsplit

ORDNER = os.path.dirname(os.path.abspath(__file__))
VORLAGE = os.path.join(ORDNER, "vorlage.html")
AUSGABE = os.path.join(ORDNER, "kalender.html")
KARTE_VORLAGE = os.path.join(ORDNER, "karte-vorlage.html")
KARTE = os.path.join(ORDNER, "index.html")
DATEN = os.path.join(ORDNER, "daten.json")
VERANSTALTER = os.path.join(ORDNER, "veranstalter.json")
MANUELL = os.path.join(ORDNER, "manuell.json")
BETREIBER = os.path.join(ORDNER, "betreiber.txt")
ORTE = os.path.join(ORDNER, "orte.json")

HEUTE = date.today()
AB = (HEUTE.replace(day=1) - timedelta(days=1)).replace(day=1)  # ab Vormonat
BIS = HEUTE + timedelta(days=500)
NEU_TAGE = 3            # so lange gilt ein Termin als neu hinzugekommen
GEAENDERT_TAGE = 14     # so lange wird ein verschobenes Datum erwähnt
VERALTET_TAGE = 14      # so lange gelten alte Daten einer nicht lesbaren Quelle als gesichert
DETAIL_TAGE = 10        # so lange werden Detailseiten der ARI nicht neu geladen
KACHELN = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"     # Kartenbilder, Regeln: operations.osmfoundation.org/policies/tiles
KENNUNG = "Mozilla/5.0 (compatible; GravelKalender/1.0)"
ROBOTER = "GravelKalender"

ARTEN = ("Rennen", "Marathon", "Bikepacking", "Brevet", "Ausfahrt", "Festival")
LAENDER = {"AT": "Österreich", "IT": "Italien", "SI": "Slowenien"}


# ---------------------------------------------------------------- Hilfsmittel

ANTWORT = threading.local()              # letzte Antwort je Abruf, nur für Fehlermeldungen
ROBOTS, ROBOTS_SPERRE = {}, threading.Lock()


def laden(url):
    anfrage = urllib.request.Request(url, headers={
        "User-Agent": KENNUNG, "Accept-Language": "de-AT,de;q=0.9,en;q=0.8,it;q=0.7,sl;q=0.6"})
    with urllib.request.urlopen(anfrage, timeout=25) as antwort:
        roh = antwort.read()
    try:
        return roh.decode("utf-8")
    except UnicodeDecodeError:
        return roh.decode("iso-8859-15", "replace")


def erlaubt(url):
    """Prüft die robots.txt der Seite, je Lauf und Seite einmal."""
    teile = urlsplit(url)
    basis = "%s://%s" % (teile.scheme, teile.netloc)
    with ROBOTS_SPERRE:
        sperre = ROBOTS.setdefault(basis, [threading.Lock(), None])
    with sperre[0]:
        if sperre[1] is None:
            regeln = urllib.robotparser.RobotFileParser()
            try:
                regeln.parse(laden(basis + "/robots.txt").splitlines())
            except urllib.error.HTTPError as fehler:
                if fehler.code >= 500:
                    raise
                regeln.parse(["User-agent: *", "Disallow: /"] if fehler.code in (401, 403) else [])
            sperre[1] = regeln
        return sperre[1].can_fetch(ROBOTER, url)


def hole(url, versuche=2):
    """Lädt eine Seite und gibt Text zurück. Wirft bei Fehlern eine Ausnahme."""
    for nr in range(versuche):
        try:
            if not erlaubt(url):
                raise PermissionError("Die Seite möchte nicht automatisch gelesen werden (robots.txt)")
            ANTWORT.text = laden(url)
            return ANTWORT.text
        except PermissionError:
            raise
        except Exception:
            if nr == versuche - 1:
                raise
            time.sleep(3)


def ohne_treffer():
    """Unterscheidet eine umgebaute Seite von einer Schutz- oder Wartungsseite."""
    text = als_text(getattr(ANTWORT, "text", ""))
    if len(text) < 500:
        return "Statt der Seite kam nur eine kurze Antwort, vermutlich ein Schutz oder eine Wartung"
    return "Seite erreichbar, aber kein Termin erkannt (vermutlich umgebaut)"


def als_text(quelltext):
    """HTML zu Text, Blockelemente werden zu Zeilenumbrüchen."""
    t = re.sub(r"(?is)<(script|style|svg|noscript)\b.*?</\1>", " ", quelltext)
    t = re.sub(r"(?s)<!--.*?-->", "", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr|td|th|section|article)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t\r\xa0\u2000-\u200d\u2060\ufeff]+", " ", t)
    return re.sub(r"\s*\n\s*", "\n", t).strip()


def einzeilig(t):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t or ""))).strip()


def ohne_akzente(t):
    return "".join(c for c in unicodedata.normalize("NFKD", t.lower())
                   if not unicodedata.combining(c))


def termin(titel, art, start, ende=None, **rest):
    t = {"titel": titel, "art": art, "start": start, "ende": ende if ende and ende != start else None,
         "land": "", "auch": [], "region": "", "ort": "", "strecken": [], "asphalt": False, "lage": [], "ungefaehr": False,
         "status": "laut_quelle", "hinweise": [], "url": ""}
    t.update(rest)
    return t


def de_datum(s):
    return "%d.%d.%s" % (int(s[8:10]), int(s[5:7]), s[:4])


def zahl(t):
    """'1.460' oder '1,460' Höhenmeter als Zahl."""
    return int(re.sub(r"\D", "", t))


# ----------------------------------------------------------- Datum erkennen

MONATE = {}
for _nr, _namen in enumerate([
        "januar jaenner janner jan january gennaio gen januarja januar",
        "februar feber feb february febbraio februarja",
        "marz maerz mar march marzo marca marec",
        "april apr aprile aprila",
        "mai may maggio mag maja maj",
        "juni jun june giugno giu junija junij",
        "juli jul july luglio lug julija julij",
        "august aug agosto ago avgusta avgust avg",
        "september sep sept settembre set septembra",
        "oktober okt october oct ottobre ott oktobra",
        "november nov novembre novembra",
        "dezember dez december dec dicembre dic decembra"], 1):
    for _n in _namen.split():
        MONATE[_n] = _nr

WOCHENTAG = re.compile(
    r"\b(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|lunedi|martedi|mercoledi|giovedi|venerdi|sabato|domenica|ponedeljek|torek|sreda|cetrtek|"
    r"petek|sobota|nedelja)\b[,.]?")
ZEICHEN = re.compile(
    r"(?P<jahr>\b20\d\d\b)|(?P<zahl>(?<![\d.,:/])\d{1,2}(?![\d:])(?!,\d)(?:(?:st|nd|rd|th)\b|[°º]|\.(?!\d))?(?!\s*(?:km|hm|%|€|h\b)))"
    r"|(?P<monat>\b(?:" + "|".join(sorted(MONATE, key=len, reverse=True)) + r")\b\.?)"
    r"|(?P<bis>[-–—+&/]|\b(?:bis|und|to|and|until|al|e|do|in)\b)|(?P<fuell>\b(?:of|di)\b|,)|(?P<luecke>\s+)|(?P<rest>.)", re.S)
# dd.mm.yyyy, auch 'dd.-dd.mm.yyyy' und 'dd.mm. - dd.mm.yyyy'
ZIFFERN = re.compile(
    r"(?<![\d.,:/])(?:(\d{1,2})[./](?:(\d{1,2})[./]?(20\d\d)?)?\s*(?:[-–—]|bis|al|to|do)\s*)?"
    r"(\d{1,2})[./](\d{1,2})(?:[./](20\d\d))?(?![\d,:])")


def glatt(text):
    """Text für die Datumssuche: klein, ohne Akzente, ohne Wochentage."""
    t = ohne_akzente(text).replace("’", "'")
    return re.sub(r"[ \t]+", " ", WOCHENTAG.sub(" ", t))


def _tag(jahr, monat, tag):
    try:
        return date(jahr, monat, tag)
    except ValueError:
        return None


def _spanne(a, b):
    """(start, ende) als Datum oder None, wenn das keine sinnvolle Spanne ist."""
    if not a or not b or not timedelta(0) <= b - a <= timedelta(days=31):
        return None
    return a, b


def daten_finden(text, jahr=None):
    """Alle Datumsangaben im geglätteten Text als (Stelle, Beginn, Ende).

    Ohne Jahreszahl zählt ein Datum nur, wenn jahr vorgegeben ist.
    """
    z = [(m.lastgroup, m.group(), m.start()) for m in ZEICHEN.finditer(text)]
    funde, i = [], 0

    def weiter(i, *arten):
        """Überspringt Zwischenräume und Füllwörter, dann muss eine der Arten folgen."""
        while i < len(z) and z[i][0] in ("luecke", "fuell"):
            i += 1
        return i if i < len(z) and z[i][0] in arten else None

    def nummer(i):
        n = int(re.match(r"\d+", z[i][1])[0])
        return n if 1 <= n <= 31 else None

    def monat(i):
        return MONATE[z[i][1].rstrip(".")]

    while i < len(z):
        art, wert, stelle = z[i]
        tage, m1, m2, j1, j2, ende_tag, k = [], None, None, None, None, None, i
        if art == "zahl" and nummer(i):                       # 18[-19] Monat [Jahr] [- 3 Monat [Jahr]]
            while True:
                tage.append((nummer(k), z[k][2]))
                n = weiter(k + 1, "zahl", "bis", "monat")
                verbunden = n and z[n][0] == "bis"
                if verbunden:
                    n = weiter(n + 1, "zahl")
                if n and z[n][0] == "zahl" and nummer(n) and nummer(n) > tage[-1][0] and (
                        verbunden or "\n" not in text[z[k][2]:z[n][2]]):
                    k = n
                    continue
                break
            n = weiter(k + 1, "monat")
            if n:
                m1, k = monat(n), n
                n = weiter(k + 1, "jahr")
                if n:
                    j1, k = int(z[n][1]), n
                n = weiter(k + 1, "bis")
                n = n and weiter(n + 1, "zahl")
                mm = n and nummer(n) and weiter(n + 1, "monat")
                if mm:
                    ende_tag, m2, k = nummer(n), monat(mm), mm
                    n = weiter(k + 1, "jahr")
                    if n:
                        j2, k = int(z[n][1]), n
        elif art == "monat":                                  # Monat 18[-19] [- [Monat] 3 [Monat]] Jahr
            n = weiter(i + 1, "zahl")
            if n and nummer(n):
                m1, k = monat(i), n
                tage.append((nummer(n), stelle))
                while True:
                    n = weiter(k + 1, "bis")
                    n = n and weiter(n + 1, "zahl", "monat")
                    if not n:
                        break
                    if z[n][0] == "monat":
                        mm, n = monat(n), weiter(n + 1, "zahl")
                        if n and nummer(n):
                            ende_tag, m2, k = nummer(n), mm, n
                        break
                    if not nummer(n):
                        break
                    mm = weiter(n + 1, "monat")
                    if mm:
                        ende_tag, m2, k = nummer(n), monat(mm), mm
                        break
                    if nummer(n) <= tage[-1][0]:
                        break
                    tage.append((nummer(n), z[n][2]))
                    k = n
                n = weiter(k + 1, "jahr")
                if n:
                    j2, k = int(z[n][1]), n
        if m1:
            j = j2 or j1 or jahr
            while len(tage) > 1 and tage[-1][0] - tage[0][0] > 14:   # '1 / 18 April': keine Spanne
                tage.pop(0)
            if j:
                a = _tag(j1 or j, m1, tage[0][0])
                if a and m2 and not j1 and m2 < m1:                  # über den Jahreswechsel
                    a = _tag(j - 1, m1, tage[0][0])
                s = _spanne(a, _tag(j, m2, ende_tag) if m2 else _tag(j, m1, tage[-1][0]))
                if s:
                    funde.append((tage[0][1],) + s)
            i = k + 1
        else:
            i += 1

    for m in ZIFFERN.finditer(text):
        t1, mo1, ja1, t2, mo2, ja2 = (int(x) if x else None for x in m.groups())
        j = ja2 or jahr
        if not j or not 1 <= mo2 <= 12:
            continue
        b = _tag(j, mo2, t2)
        a = _tag(ja1 or j, mo1 or mo2, t1) if t1 and (mo1 or mo2) <= 12 else b
        s = _spanne(a, b) or (_spanne(b, b) if b else None)
        if s:
            funde.append((m.start() if s[0] != s[1] else m.start(4),) + s)
    return sorted(funde)


# ------------------------------------------------ Seiten der Veranstalter lesen

ABSAGE = re.compile(r"\babgesagt|\bentfallt\b|\bannullat[oa]\b|\bcancell?ed\b|\bodpovedan|\brimandat[oa]\b|\bpostponed\b|\bverschoben\b")
FENSTER = 160                            # so viele Zeichen nach der Ankerstelle wird das Datum gesucht


def veranstalter_lesen(v, quelltext):
    """Liest das Datum einer Veranstaltung. v: Eintrag aus veranstalter.json."""
    text = glatt(als_text(quelltext))
    jahr = None
    if v.get("jahr_aus"):                # die Seite nennt das Jahr nur in der Überschrift
        jahre = [int(x) for x in re.findall(v["jahr_aus"], text)]
        jahr = max(jahre) if jahre else None
    anker = [(m.start(), m.start() + (m.end() - m.start()) + v.get("fenster", FENSTER))
             for m in re.finditer(v["nach"], text)] if v.get("nach") else [(0, len(text))]
    kandidaten = []
    for a, b in anker:
        kandidaten += [(s, e, stelle + a) for stelle, s, e in daten_finden(text[a:b], jahr)]
    erwartet = v.get("monate", [])
    passend = [k for k in kandidaten if not erwartet or k[0].month in erwartet]
    if not passend and v.get("nach"):    # ohne Ankerstelle wäre ein anderer Monat nur geraten
        passend = kandidaten
    if v.get("jahr_aus") and not jahr:
        passend = []
    if not passend:
        return []
    kommend = [k for k in passend if k[1] >= HEUTE]
    start, ende, stelle = kommend[0] if kommend else max(passend)
    # Nennt die Seite denselben Beginn ein zweites Mal mit Ende, zählt die vollständigere Angabe.
    ende = max(e for s, e, _ in passend if s == start)
    t = termin(v["titel"], v["art"], start.isoformat(), ende.isoformat(), land=v["land"], auch=v.get("auch", []),
               region=v.get("region", ""), ort=v.get("ort", ""), asphalt=v.get("asphalt", False), lage=v.get("lage", []),
               ungefaehr=v.get("lage_ungefaehr", False), url=v.get("link") or v["url"],
               hinweise=[v["hinweis"]] if v.get("hinweis") else [])
    if v.get("tage"):                    # die Seite nennt nur den Start
        t["ende"] = (start + timedelta(days=v["tage"] - 1)).isoformat()
    if v.get("jahr") == start.year:
        t["strecken"] = [{"km": s[0], "hm": s[1] if len(s) > 1 else None} for s in v.get("strecken", [])]
    if erwartet and start.month not in erwartet:
        t["status"] = "unbestaetigt"
        t["hinweise"].append("Ungewöhnliches Datum für diese Veranstaltung, bitte beim Veranstalter prüfen.")
    if ABSAGE.search(text[max(0, stelle - 120):stelle + 160]):
        t["status"] = "unbestaetigt"
        t["hinweise"].append("In der Nähe des Datums steht etwas von Absage oder Verschiebung, bitte beim Veranstalter prüfen.")
    return [t]


def q_veranstalter(v):
    def lesen():
        termine = veranstalter_lesen(v, hole(v["url"]))
        return termine, len(termine)
    return lesen


# ------------------------------------------------------- Verbände und Serien

PROVINZEN = {code: region for region, codes in {
    "Piemont": "TO CN AT AL BI NO VB VC", "Aostatal": "AO", "Ligurien": "GE IM SP SV",
    "Lombardei": "MI BG BS CO CR LC LO MN MB PV SO VA", "Trentino-Südtirol": "TN BZ",
    "Venetien": "VE VR VI PD TV BL RO", "Friaul-Julisch Venetien": "TS UD GO PN",
    "Emilia-Romagna": "BO MO RE PR PC FE RA FC RN", "Toskana": "FI AR GR LI LU MS PI PT PO SI",
    "Umbrien": "PG TR", "Marken": "AN AP FM MC PU", "Latium": "RM VT RI LT FR", "Abruzzen": "AQ CH PE TE",
    "Molise": "CB IS", "Kampanien": "NA AV BN CE SA", "Apulien": "BA BR BT FG LE TA", "Basilikata": "PZ MT",
    "Kalabrien": "CZ CS KR RC VV", "Sizilien": "PA AG CL CT EN ME RG SR TP",
    "Sardinien": "CA NU OR SS SU OT OG CI VS OL GA"}.items() for code in codes.split()}

UCI = "https://ucigravelworldseries.com/en/calendar/"


def uci_lesen(seite):
    termine, anzahl = [], 0
    for block in re.split(r'<div class="glz-event\b', seite)[1:]:
        anzahl += 1
        land = {"AUT": "AT", "ITA": "IT", "SLO": "SI"}.get((re.search(r">\s*([A-Z]{3})\s*</span>", block) or [0, ""])[1])
        datum = re.search(r'class="event-date"[^>]*>(.*?)</div>', block, re.S)
        titel = re.search(r"<h5[^>]*>(.*?)</h5>", block, re.S)
        if not (land and datum and titel):
            continue
        funde = daten_finden(glatt(einzeilig(datum[1])))
        if not funde:
            continue
        ort = re.search(r'class="event-city"[^>]*>(.*?)</span>', block, re.S)
        link = re.search(r'<a[^>]+href="([^"]+)"', block)
        termine.append(termin(einzeilig(titel[1]), "Rennen", funde[0][1].isoformat(), funde[0][2].isoformat(), land=land,
                              ort=einzeilig(ort[1]) if ort else "", url=urljoin(UCI, html.unescape(link[1])) if link else UCI,
                              hinweise=["Teil der UCI Gravel World Series."]))
    return termine, anzahl


def q_uci():
    return uci_lesen(hole(UCI))


ARI = "https://www.audaxitalia.it/index.php?pg=brevetti_offroad"


def schoen(titel):
    """Titel in GROSSBUCHSTABEN lesbar machen."""
    titel = einzeilig(titel).strip(" -–_")
    if len(re.findall(r"[A-Z]", titel)) <= 2 * len(re.findall(r"[a-z]", titel)):
        return titel
    klein = "di del dei della delle dello degli da dal dalla e ed la le il lo i gli in a al alla ai con per tra".split()
    behalten = "ARI BRM BMR MTB UCI ASD II III IV VI VII VIII IX XI XII".split()
    aus = []
    for nr, w in enumerate(titel.split(" ")):
        aus.append(w if w in behalten else w.lower() if nr and w.lower() in klein
                   else re.sub(r"[^\W\d_]+", lambda m: m[0][0].upper() + m[0][1:].lower(), w))
    return " ".join(aus)


def ortsname(ort):
    """'Sammichele Di Bari (BA)' zu 'Sammichele di Bari'."""
    ort = schoen(re.sub(r"\s*\([A-Z]{2}\)", "", ort))
    return re.sub(r"(?<= )(?:Di|Del|Dei|Della|Delle|Al|Alla|In|Sul|Sulla|Sopra|E)(?= )", lambda m: m[0].lower(), ort)


def ari_lesen(seite):
    """Rohe Einträge der italienischen Randonneure: (Datum, Titel, km, Ort, Verein, Link)."""
    aus = []
    for block in re.split(r'(?=<div class="testo_gen)', seite)[1:]:
        link = re.search(r"go_url\('([^']+)'\)", block)
        tag = re.search(r'class="br_data1[^"]*">\s*(\d{1,2})\s+([a-z]+)\s+(\d\d)\b', block, re.I)
        km = re.search(r'class="br_km1">\s*(.*?)</div>', block, re.S)
        ort = re.search(r'class="br_comune">\s*(.*?)</div>', block, re.S)
        verein = re.search(r'class="br_org">\s*(.*?)</div>', block, re.S)
        titel = re.search(r'class="br_data1.*?</div>\s*<div[^>]*>(.*?)</div>', block, re.S)
        if not (link and tag and km and titel):
            continue
        tagdatum = _tag(2000 + int(tag[3]), MONATE.get(tag[2].lower(), 0), int(tag[1]))
        if tagdatum:
            aus.append((tagdatum, einzeilig(titel[1]), einzeilig(km[1]), einzeilig(ort[1]) if ort else "",
                        einzeilig(verein[1]) if verein else "", urljoin(ARI, html.unescape(link[1]))))
    return aus


DETAILS = {}                             # Detailseiten der ARI: Adresse -> {"km", "hm", "stand"}, bleibt in daten.json


def ari_detail_lesen(seite):
    """Genaue Distanz und Höhenmeter einer Strecke."""
    text = als_text(seite)
    km = re.search(r"Distanza\n[^\n]*?(\d+(?:[.,]\d+)?)\s*km", text, re.I)
    hm = re.search(r"Dislivello\n\s*(\d[\d.]*)\s*metri", text, re.I)
    return {"km": float(km[1].replace(",", ".")) if km else None, "hm": zahl(hm[1]) or None if hm else None}


def ari_details(links):
    """Lädt nur Detailseiten, die noch fehlen oder älter sind. Fehlt eine, fehlen bloß die Höhenmeter."""
    alt_ab = (HEUTE - timedelta(days=DETAIL_TAGE)).isoformat()

    def eine(url):
        try:
            DETAILS[url] = dict(ari_detail_lesen(hole(url, 1)), stand=HEUTE.isoformat())
        except Exception as fehler:
            print("Detailseite nicht lesbar:", url, type(fehler).__name__)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(eine, [x for x in links if DETAILS.get(x, {}).get("stand", "") < alt_ab]))


def ari_strecke(eintrag):
    km = int((re.search(r"(\d+)\s*KM", eintrag[2], re.I) or [0, 0])[1])
    d = DETAILS.get(eintrag[5], {})
    if d.get("km") and km and abs(d["km"] - km) <= .15 * km:      # die Liste nennt nur die gerundete Klasse
        km = int(d["km"]) if d["km"] == int(d["km"]) else d["km"]
    return {"km": km, "hm": d.get("hm")}


def ari_gruppieren(eintraege):
    """Mehrere Distanzen eines Veranstalters am selben Tag und Ort werden ein Termin."""
    gruppen = {}
    for e in eintraege:
        if "GRAVEL" in e[2].upper():
            gruppen.setdefault((e[0], e[3], e[4]), []).append(e)
    termine = []
    for (tag, ort, verein), teile in gruppen.items():
        titel = [e[1] for e in teile]
        gemeinsam = os.path.commonprefix([t + " " for t in titel]).strip()
        if len(set(titel)) > 1 and len(gemeinsam) >= 6:
            name = re.sub(r"\s+\S*$", "", gemeinsam) if gemeinsam and not all(
                t == gemeinsam or t[len(gemeinsam)] == " " for t in titel) else gemeinsam
        else:
            name = min(titel, key=len)
        name = re.sub(r"(?i)[\s\-–(]*\b(?:km\.?\s*)?\d{2,4}(?:\s*km)?\b[\s)]*$", "", name).strip(" -–") or titel[0]
        strecken = list({x["km"]: x for x in map(ari_strecke, teile) if x["km"]}.values())
        code = re.search(r"\(([A-Z]{2})\)", ort)
        termine.append(termin(schoen(name), "Brevet", tag.isoformat(), land="IT", ort=ortsname(ort),
                              region=PROVINZEN.get(code[1], "") if code else "", strecken=strecken,
                              url=teile[0][5], hinweise=["Randonnée im Kalender der Audax Randonneur Italia (ARI), ohne Rennwertung."]))
    return termine


def q_ari():
    alle = {}
    for ab in range(0, 270, 27):
        seite = ari_lesen(hole(ARI + ("&lim_brevetto=%d" % ab if ab else "")))
        neu = [e for e in seite if e[5] not in alle]
        alle.update({e[5]: e for e in neu})
        if not neu:
            break
    ari_details([e[5] for e in alle.values() if "GRAVEL" in e[2].upper() and e[0] >= HEUTE])
    return ari_gruppieren(alle.values()), len(alle)


CA = "https://www.cyclingaustria.at/kalender/events?view=events"
BUNDESLAENDER = ("Burgenland", "Kärnten", "Niederösterreich", "Oberösterreich", "Salzburg", "Steiermark", "Tirol", "Vorarlberg", "Wien")


def ca_lesen(seite):
    termine, anzahl = [], 0
    for m in re.finditer(r'<div[^>]*data-disziplin="([^"]*)"[^>]*data-date="(\d{4}-\d\d-\d\d)"[^>]*class="([^"]*)"(.*?)(?=<div[^>]*data-disziplin=|\Z)',
                         seite, re.S):
        anzahl += 1
        if "gravel" not in (m[1] + m[3]).lower():
            continue
        titel, link = re.search(r"<h3[^>]*>(.*?)</h3>", m[4], re.S), re.search(r'href="([^"]*view=event[^"]*)"', m[4])
        if titel:
            termine.append(termin(einzeilig(titel[1]), "Rennen", m[2], land="AT",
                                  region=next((b for b in BUNDESLAENDER if b in html.unescape(m[3])), ""),
                                  url=urljoin(CA, html.unescape(link[1])) if link else CA))
    return termine, anzahl


def q_ca():
    return ca_lesen(hole(CA))


PRIJAVIM = "https://prijavim.se/calendar/ics_feed"


def prijavim_lesen(text):
    text = re.sub(r"\r?\n[ \t]", "", text)
    termine, anzahl = [], 0
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        anzahl += 1
        feld = {m[1]: m[2].strip() for m in re.finditer(r"(?m)^([A-Z]+)(?:;[^:\n]*)?:(.*)$", block)}
        titel = re.sub(r"\\(.)", r"\1", feld.get("SUMMARY", ""))
        if not re.search(r"gravel|bikepack|makadam", titel, re.I) or not re.match(r"\d{8}", feld.get("DTSTART", "")):
            continue
        a, b = (datetime.strptime(feld[k][:8], "%Y%m%d").date() if re.match(r"\d{8}", feld.get(k, "")) else None
                for k in ("DTSTART", "DTEND"))
        if b and len(feld["DTEND"]) == 8:
            b -= timedelta(days=1)       # bei ganztägigen Terminen ist das Ende der Folgetag
        art = "Bikepacking" if re.search("bikepack", titel, re.I) else "Marathon" if re.search("mara[tr]", titel, re.I) else "Rennen"
        termine.append(termin(einzeilig(titel), art, a.isoformat(), b.isoformat() if b and b >= a else None, land="SI",
                              ort=einzeilig(re.sub(r"\\(.)", r"\1", feld.get("LOCATION", ""))).split(",")[0],
                              url=feld.get("URL") if feld.get("URL", "").startswith("http") else "https://prijavim.se/calendar/",
                              hinweise=["Aus der slowenischen Anmeldeplattform prijavim.se, Art und Strecke bitte dort nachsehen."]))
    return termine, anzahl


def q_prijavim():
    return prijavim_lesen(hole(PRIJAVIM))


SAMMEL = [
    ("uci", "UCI Gravel World Series", UCI, q_uci),
    ("cyclingaustria", "Cycling Austria, Rennkalender", CA, q_ca),
    ("prijavim", "prijavim.se, Anmeldeplattform Slowenien (iCal)", "https://prijavim.se/calendar/", q_prijavim),
    ("ari", "Audax Randonneur Italia, Gravel-Randonnées", ARI, q_ari),
]
HAND = "Von Hand eingetragen"

# Diese Übersichten untersagen das automatische Übernehmen oder schützen sich davor. Sie werden nur verlinkt.
WEITERE = [
    ("Österreich und Italien", "radmarathon.at", "https://www.radmarathon.at/termine/"),
    ("Italien", "Gravellisti", "https://gravellisti.com/eventi"),
    ("Italien", "velUnite", "https://www.velunite.it/it/calendario-2027"),
    ("Slowenien", "Cycling in Slovenia", "https://www.cyclinginslovenia.com/sl/events/gravel"),
    ("Slowenien", "Kolesarska zveza Slovenije", "https://kolesarska-zveza.si/dogodki/"),
    ("Alle Länder", "The Gravel Radar", "https://thegravelradar.com/events"),
    ("Alle Länder", "bikepacking.com", "https://bikepacking.com/events/"),
    ("Alle Länder", "DotWatcher", "https://dotwatcher.cc/calendar"),
    ("Italien", "Gravel del Sale, Cervia", "https://www.fantiniclub.com/gravel-del-sale/"),
]


# ------------------------------------------------------------ Zusammenführen

FUELLWOERTER = set("gravel bike trail tour race marathon bikepacking ultra unsupported festival granfondo gf randonnee rando "
                   "cycling and the of der die das in im di del dei della delle la le il lo e ed de by a da al an und am "
                   "edition edizione uci world series italia italy austria slovenia trophy classic brevetto brevet".split())


def woerter(titel):
    w = {x for x in re.findall(r"\w+", ohne_akzente(titel)) if not re.fullmatch(r"\d+(?:th|st|nd|rd|km)?|[ivx]+", x)}
    return (w - FUELLWOERTER) or w


def ist_gleich(a, b):
    """Meinen zwei Einträge aus verschiedenen Quellen dieselbe Veranstaltung?"""
    if a["land"] != b["land"] or (a["region"] and b["region"] and a["region"] != b["region"]):
        return False
    wa, wb = woerter(a["titel"]), woerter(b["titel"])
    a1, a2, b1, b2 = (date.fromisoformat(x) for x in (a["start"], a["ende"] or a["start"], b["start"], b["ende"] or b["start"]))
    if a1 <= b2 and b1 <= a2:
        gleicher_ort = a["ort"] and b["ort"] and bool(woerter(a["ort"]) & woerter(b["ort"]))
        return bool(wa & wb) and (wa <= wb or wb <= wa or gleicher_ort or len(wa & wb) > 1)
    return abs(a1 - b1) <= timedelta(days=7) and wa == wb


def zusammenfuehren(gruppen):
    """gruppen: Liste (Quellenname, Termine) nach Vorrang geordnet."""
    ergebnis = []
    for name, termine in gruppen:
        for t in termine:
            t = dict(t, hinweise=list(t["hinweise"]), quellen=[{"name": name, "url": t["url"]}])
            treffer = next((x for x in ergebnis if x["quellen"][0]["name"] != name and ist_gleich(x, t)), None)
            if not treffer:
                ergebnis.append(t)
                continue
            if t["start"] != treffer["start"] and not (treffer["start"] <= t["start"] <= (treffer["ende"] or treffer["start"])):
                treffer["hinweise"].append("Abweichende Angabe bei %s: %s." % (name, de_datum(t["start"])))
            for feld in ("ort", "region", "strecken", "lage"):
                treffer[feld] = treffer[feld] or t[feld]
            if treffer["status"] == "unbestaetigt" and t["status"] == "laut_quelle" and t["start"] == treffer["start"]:
                treffer["status"] = "laut_quelle"
            treffer["hinweise"] += t["hinweise"]
            if name not in [q["name"] for q in treffer["quellen"]]:
                treffer["quellen"].append({"name": name, "url": t["url"]})
    for t in ergebnis:
        t.pop("url", None)
        t["strecken"] = sorted(t["strecken"], key=lambda s: -(s["km"] or 0))
        t["hinweise"] = [ohne_kontakt(h) for h in dict.fromkeys(t["hinweise"])]
        for feld in ("titel", "ort"):
            t[feld] = ohne_kontakt(t[feld])
        # Bleibt gleich, wenn ein Veranstalter verschiebt: So erkennt der eigene Kalender denselben Termin wieder.
        t["kennung"] = t.get("kennung") or "%s|%s|%s" % (t["start"], t["titel"], t["ort"])
        t["id"] = hashlib.md5(t["kennung"].encode()).hexdigest()[:10]
    return sorted(ergebnis, key=lambda t: (t["start"], t["titel"]))


# Sprachversion je Land und grober Rahmen (Süd, Nord, West, Ost), damit kein gleichnamiger Ort anderswo durchrutscht
WIKIPEDIA = {"AT": ("de", 46.3, 49.1, 9.5, 17.2), "IT": ("it", 35.4, 47.1, 6.6, 18.6), "SI": ("sl", 45.4, 46.9, 13.3, 16.7)}


def wikipedia_orte(land, orte):
    """Koordinaten von bis zu 50 Orten. Nutzt die offizielle Schnittstelle, die für Programme gedacht ist."""
    sprache, sued, nord, west, ost = WIKIPEDIA[land]
    antwort = json.loads(laden("https://%s.wikipedia.org/w/api.php?%s" % (sprache, urlencode({
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1, "prop": "coordinates|description",
        "colimit": "max", "titles": "|".join(orte[:50])}))))["query"]
    weiter = {x["from"]: x["to"] for art in ("normalized", "redirects") for x in antwort.get(art, [])}
    gefunden = {}
    for seite in antwort.get("pages", []):
        for k in seite.get("coordinates", [])[:1]:
            ortschaft = land != "IT" or re.search(r"comune|frazione|capitale", seite.get("description", ""))
            if ortschaft and sued <= k["lat"] <= nord and west <= k["lon"] <= ost:
                gefunden[seite["title"]] = [round(k["lat"], 4), round(k["lon"], 4)]
    ergebnis = {}
    for ort in orte[:50]:
        titel = ort
        for _ in range(3):
            titel = weiter.get(titel, titel)
        if titel in gefunden:
            ergebnis[ort] = gefunden[titel]
    return ergebnis


def orte_ergaenzen(termine, meldungen):
    """Setzt t["lage"]. Unbekannte Orte werden nachgeschlagen; was nicht gefunden wird, fehlt nur auf der Karte."""
    bekannt = liste_lesen(ORTE, "orte", meldungen) or {}
    vorher = len(bekannt)
    offen = {}
    for t in termine:
        if not t["lage"] and t["ort"] and "%s|%s" % (t["land"], t["ort"]) not in bekannt:
            offen.setdefault(t["land"], set()).add(t["ort"])
    for land, orte in offen.items():
        for zusatz in ("", " (Italia)") if land == "IT" else ("",):       # it.wikipedia trennt so gleichnamige Orte
            fehlt = sorted(o for o in orte if "%s|%s" % (land, o) not in bekannt)
            try:
                for ort, lage in (wikipedia_orte(land, [o + zusatz for o in fehlt]) if fehlt else {}).items():
                    bekannt["%s|%s" % (land, ort[:len(ort) - len(zusatz)])] = lage
            except Exception as fehler:
                print("Orte nicht nachgeschlagen:", type(fehler).__name__, fehler)
    for t in termine:
        lage = bekannt.get("%s|%s" % (t["land"], t["ort"]))
        if not t["lage"] and lage:
            t["lage"] = [lage]
    if len(bekannt) != vorher:
        schreibe(ORTE, json.dumps({"_hinweis": "Koordinaten für die Karte, laut Wikipedia. Falsches darf hier ausgebessert werden.",
                                   "orte": dict(sorted(bekannt.items()))}, ensure_ascii=False, indent=1))


def ohne_kontakt(x):
    return re.sub(r"\S+@\S+|(?:\+|\b00)\d[\d /-]{6,}\d", "", x).strip(" ,;")


def neues_merken(termine, stand, jetzt):
    """Merkt sich, wann ein Termin zum ersten Mal da war (t["neu"]) und ob er verschoben wurde (t["bisher"]).

    Kommt ein ganzer Sammelkalender dazu oder wird er zum ersten Mal lesbar, gilt sein Bestand nicht als neu.
    """
    quellen_alt = stand.get("quellen", {})
    gelesen = {name for k, name, _, _ in SAMMEL if quellen_alt.get(k, {}).get("stand")} | {HAND}
    sammel = {name for _, name, _, _ in SAMMEL}
    ungelesen = {q["name"] for q in quellen_alt.values() if not q.get("stand") and q.get("name")}
    erster_lauf = stand.get("gesehen") is None
    bisher_bis = stand.get("gesehen_bis", BIS.isoformat())

    def grenze(tage):
        return (datetime.fromisoformat(jetzt) - timedelta(days=tage)).strftime("%Y-%m-%dT%H:%M")

    alt = {b["kennung"]: b for b in stand.get("gesehen") or []}
    merken, vergeben = {}, {t["kennung"] for t in termine}
    for t in termine:
        k, quelle = t["kennung"], t["quellen"][0]["name"]
        treffer = alt.get(k) or next((b for b in alt.values() if b["kennung"] not in vergeben and ist_gleich(b, t)), None)
        bisher = None
        if treffer:
            neu, bisher = treffer.get("neu"), treffer.get("bisher")
            if treffer["start"] != t["start"]:
                bisher = {"start": treffer["start"], "seit": jetzt}
        else:
            bekannt = quelle in gelesen if quelle in sammel | {HAND} else quelle not in ungelesen
            neu = jetzt if not erster_lauf and bekannt and t["start"] <= bisher_bis else None
        t["neu"] = neu if neu and neu > grenze(NEU_TAGE) else None
        bisher = bisher if bisher and bisher["seit"] > grenze(GEAENDERT_TAGE) and bisher["start"] != t["start"] else None
        t["bisher"] = bisher["start"] if bisher else None
        merken[k] = dict({f: t[f] for f in ("start", "ende", "titel", "land", "region", "ort")}, kennung=k, neu=t["neu"], bisher=bisher)
    # Verschwundene Termine eine Weile behalten: Tauchen sie wieder auf, sind sie nicht neu.
    alt_ab = (HEUTE - timedelta(days=60)).isoformat()
    for k, b in alt.items():
        if k not in merken and b["start"] >= alt_ab:
            merken[k] = b
    return {"gesehen": list(merken.values()), "gesehen_bis": max(BIS.isoformat(), bisher_bis)}


def pruefen(t):
    """Prüft einen handgeschriebenen Eintrag. Wirft bei Fehlern eine Ausnahme."""
    if t["art"] not in ARTEN:
        raise ValueError("unbekannte Art " + str(t["art"]))
    if t["land"] not in LAENDER or any(a not in LAENDER for a in t.get("auch", [])):
        raise ValueError("Land muss AT, IT oder SI sein")
    if not t["titel"]:
        raise ValueError("Titel fehlt")


def liste_lesen(pfad, feld, meldungen):
    try:
        with open(pfad, encoding="utf-8") as f:
            return json.load(f).get(feld, [])
    except FileNotFoundError:
        return []
    except (ValueError, AttributeError) as fehler:
        meldungen.append("%s ist fehlerhaft und wurde übersprungen: %s" % (os.path.basename(pfad), fehler))
        return []


def manuell_lesen(meldungen):
    gut = []
    for nr, e in enumerate(liste_lesen(MANUELL, "termine", meldungen), 1):
        try:
            for feld in ("start", "ende"):
                if e.get(feld):
                    date.fromisoformat(e[feld])
            t = termin(e["titel"], e["art"], e["start"])
            t.update({k: v for k, v in e.items() if k in t and v is not None})
            pruefen(t)
            if t["status"] not in ("laut_quelle", "unbestaetigt", "abgesagt"):
                raise ValueError("unbekannter Status " + str(t["status"]))
            t["strecken"] = [{"km": s[0], "hm": s[1] if len(s) > 1 else None} for s in t["strecken"]]
            t["hinweise"] = list(t["hinweise"])
            gut.append(t)
        except (KeyError, TypeError, ValueError) as fehler:
            meldungen.append("manuell.json, Eintrag %d wurde übersprungen: %s" % (nr, fehler))
    return gut


def veranstalter_liste(meldungen):
    quellen = []
    for nr, v in enumerate(liste_lesen(VERANSTALTER, "veranstalter", meldungen), 1):
        try:
            pruefen(v)
            for muster in ("nach", "jahr_aus"):
                re.compile(v.get(muster, ""))
            if v["schluessel"] in [q[0] for q in quellen + SAMMEL]:
                raise ValueError("schluessel doppelt")
            quellen.append((v["schluessel"], v["titel"], v["url"], q_veranstalter(v)))
        except (KeyError, TypeError, ValueError, re.error) as fehler:
            meldungen.append("veranstalter.json, Eintrag %d wurde übersprungen: %s" % (nr, fehler))
    return quellen


# ----------------------------------------------------------------- Hauptteil

def schreibe(pfad, text):
    """Erst vollständig schreiben, dann ersetzen: So bleibt nie eine halbe Datei zurück."""
    tmp = pfad + ".neu"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, pfad)


def abrufen(quelle):
    schluessel, _, _, funktion = quelle
    ANTWORT.text = ""
    try:
        termine, anzahl = funktion()
        if not anzahl:
            raise ValueError(ohne_treffer())
        return schluessel, termine, None
    except Exception as fehler:
        return schluessel, None, "%s: %s" % (type(fehler).__name__, fehler)


def beobachten(eintrag, alt):
    name, url = eintrag
    neu = dict(alt or {}, name=name, url=url)
    try:
        text = als_text(hole(url))
        if len(text) < 300:                 # Schutz- oder Wartungsseite, keine echte Änderung
            raise ValueError(ohne_treffer())
        # Ziffern von Countdowns und Zählern sollen keine Änderung melden, ganze Datumsangaben schon.
        kern = sorted({(s.isoformat(), e.isoformat()) for _, s, e in daten_finden(glatt(text))})
        summe = hashlib.sha256(json.dumps(kern).encode()).hexdigest()
        if neu.get("summe") and neu["summe"] != summe:
            neu["geaendert"] = HEUTE.isoformat()
        neu.update(summe=summe, fehler=None)
    except Exception as fehler:
        neu["fehler"] = "%s: %s" % (type(fehler).__name__, fehler)
    return neu


def strecken_text(strecken):
    def z(n):
        return ("%g" % n).replace(".", ",")
    return ", ".join("%s km%s" % (z(s["km"]), " / %s Hm" % format(s["hm"], ",d").replace(",", ".") if s["hm"] else "") for s in strecken)


def ics_datei(t, erstellt):
    """Ein Termin als iCalendar-Datei, ganztägig."""
    def frei(x):
        return re.sub(r"([\\;,])", r"\\\1", x).replace("\n", "\\n")

    def tag(s, plus=0):
        return ";VALUE=DATE:" + (date.fromisoformat(s) + timedelta(days=plus)).strftime("%Y%m%d")
    text = ["Unbestätigt, bitte beim Veranstalter nachfragen."] if t["status"] == "unbestaetigt" else []
    text += [{"Bikepacking": "Unsupported/Bikepacking"}.get(t["art"], t["art"])]
    if t["asphalt"]:
        text.append("Überwiegend Asphalt.")
    if t["strecken"]:
        text.append("Strecken: " + strecken_text(t["strecken"]))
    if t.get("bisher"):
        text.append("Datum geändert, bisher %s." % de_datum(t["bisher"]))
    text += t["hinweise"] + ["Quelle: " + q["url"] for q in t["quellen"] if q["url"]] + ["Angaben ohne Gewähr."]
    ort = ", ".join(x for x in (t["ort"], t["region"], LAENDER[t["land"]]) if x)
    zeilen = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Gravel-Kalender//DE", "METHOD:PUBLISH", "BEGIN:VEVENT",
              "UID:%s@gravel-kalender" % t["id"], "DTSTAMP:" + erstellt.strftime("%Y%m%dT%H%M%SZ"),
              "DTSTART" + tag(t["start"]), "DTEND" + tag(t["ende"] or t["start"], 1),
              "SUMMARY:" + frei({"unbestaetigt": "Unbestätigt: ", "abgesagt": "Abgesagt: "}.get(t["status"], "") + t["titel"]),
              "LOCATION:" + frei(ort), "DESCRIPTION:" + frei("\n".join(x for x in text if x))]
    if t["quellen"][0]["url"]:
        zeilen.append("URL:" + t["quellen"][0]["url"])
    zeilen += ["STATUS:" + {"unbestaetigt": "TENTATIVE", "abgesagt": "CANCELLED"}.get(t["status"], "CONFIRMED"),
               "TRANSP:TRANSPARENT", "END:VEVENT", "END:VCALENDAR"]
    aus = []
    for z in zeilen:                     # höchstens 75 Byte je Zeile
        while len(z.encode()) > 74:
            n = 74
            while len(z[:n].encode()) > 74:
                n -= 1
            aus.append(z[:n])
            z = " " + z[n:]
        aus.append(z)
    return "\r\n".join(aus) + "\r\n"


def main():
    jetzt = datetime.now().strftime("%Y-%m-%dT%H:%M")
    meldungen = []
    try:
        with open(DATEN, encoding="utf-8") as f:
            stand = json.load(f)
    except FileNotFoundError:
        stand = {}
    except ValueError:
        meldungen.append("daten.json war beschädigt, ältere Daten fehlen.")
        stand = {}
    alt = stand.get("quellen", {})
    DETAILS.update(stand.get("ari_details", {}))

    direkt = veranstalter_liste(meldungen)
    manuell = manuell_lesen(meldungen)
    beobachtet_liste = [(b["name"], b["url"]) for b in liste_lesen(VERANSTALTER, "beobachtet", meldungen)]
    aktiv = direkt + SAMMEL
    with ThreadPoolExecutor(10) as pool:
        ergebnisse = list(pool.map(abrufen, aktiv))
        beobachtet = list(pool.map(lambda b: beobachten(b, stand.get("beobachtet", {}).get(b[1])), beobachtet_liste))

    quellen, gruppen, anzeige = {}, [], []
    for (schluessel, name, url, _funktion), (_schluessel, termine, fehler) in zip(aktiv, ergebnisse):
        eintrag = dict(alt.get(schluessel, {}), name=name)
        if fehler is None:
            eintrag.update(termine=termine, stand=jetzt)
        eintrag["fehler"] = fehler
        quellen[schluessel] = eintrag
        einzeln = schluessel in {q[0] for q in direkt}
        bereich = []
        for t in eintrag.get("termine", []):
            if (t["ende"] or t["start"]) < AB.isoformat() or t["start"] > BIS.isoformat():
                continue
            t = dict(t, hinweise=list(t["hinweise"]))
            if einzeln:
                t["kennung"] = "%s|%s" % (schluessel, t["start"][:4])
            if fehler:
                t["hinweise"].append("Die Quelle war zuletzt nicht lesbar, Stand der Angaben: %s." % de_datum(eintrag["stand"]))
                if datetime.fromisoformat(jetzt) - datetime.fromisoformat(eintrag["stand"]) > timedelta(days=VERALTET_TAGE):
                    t["status"] = "unbestaetigt"
            bereich.append(t)
        gruppen.append((name, bereich))
        kommend = sum((t["ende"] or t["start"]) >= HEUTE.isoformat() for t in bereich)
        anzeige.append({"name": name, "url": url, "stand": eintrag.get("stand"), "fehler": fehler, "kommend": kommend,
                        "sammel": not einzeln})
        print("%-48s %3d kommende Termine  %s" % (name[:48], kommend, "FEHLER " + fehler if fehler else "ok"))
    # Von Hand Eingetragenes geht vor, außer es ist nur unbestätigt: Dann zählt, was der Veranstalter schreibt.
    gruppen.insert(0, (HAND, [t for t in manuell if t["status"] != "unbestaetigt"]))
    gruppen.append((HAND, [t for t in manuell if t["status"] == "unbestaetigt"]))

    termine = zusammenfuehren(gruppen)
    orte_ergaenzen(termine, meldungen)
    gemerkt = neues_merken(termine, stand, jetzt)
    schreibe(DATEN, json.dumps(dict(gemerkt, quellen=quellen, beobachtet={b["url"]: b for b in beobachtet},
                                    ari_details={k: v for k, v in DETAILS.items() if v["stand"] >= (HEUTE - timedelta(days=60)).isoformat()}),
                               ensure_ascii=False, indent=1))

    if os.environ.get("GRAVEL_ICS"):      # online: je Termin eine Datei für den Button "In Kalender übernehmen"
        os.makedirs(os.environ["GRAVEL_ICS"], exist_ok=True)
        for t in termine:
            with open(os.path.join(os.environ["GRAVEL_ICS"], t["id"] + ".ics"), "w", encoding="utf-8", newline="") as f:
                f.write(ics_datei(t, datetime.now(timezone.utc)))

    seite = {"erstellt": jetzt, "neu_tage": NEU_TAGE, "zeiten": os.environ.get("GRAVEL_ZEITEN", ""),
             "termine": [{k: v for k, v in t.items() if k != "kennung"} for t in termine],
             "quellen": anzeige, "meldungen": meldungen,
             "beobachtet": [{k: b.get(k) for k in ("name", "url", "geaendert", "fehler")} for b in beobachtet],
             "weitere": [{"land": s, "name": n, "url": u} for s, n, u in WEITERE]}
    try:
        with open(BETREIBER, encoding="utf-8") as f:
            seite["betreiber"] = " ".join(z.strip() for z in f if z.strip() and not z.startswith("#"))
    except FileNotFoundError:
        pass
    with open(VORLAGE, encoding="utf-8") as f:
        vorlage = f.read()
    if "/*DATEN*/null" not in vorlage:
        raise SystemExit("vorlage.html enthält die Stelle /*DATEN*/null nicht mehr.")
    def einsetzen(text, daten):
        return text.replace("/*DATEN*/null", json.dumps(daten, ensure_ascii=False).replace("<", "\\u003c"), 1)
    schreibe(AUSGABE, einsetzen(vorlage, seite))

    # Die Karte übernimmt Aussehen, Hilfsfunktionen und Fußzeile aus vorlage.html.
    with open(KARTE_VORLAGE, encoding="utf-8") as f:
        karte = f.read()
    stil = vorlage[vorlage.index("<style>") + 7:vorlage.index("</style>")]
    gemeinsam = vorlage[vorlage.index("/*GEMEINSAM*/"):vorlage.index("/*ENDE GEMEINSAM*/")]
    fuss = vorlage[vorlage.index("<footer"):vorlage.index("</footer>") + 9]
    karte = karte.replace("/*STIL*/", stil, 1).replace("/*FUNKTIONEN*/", gemeinsam, 1).replace("<!--FUSS-->", fuss, 1)
    kurz = {k: w for k, w in seite.items() if k != "weitere"}
    schreibe(KARTE, einsetzen(karte, dict(kurz, kacheln=KACHELN)))
    for m in meldungen:
        print("Hinweis:", m)
    print("%s: %d Termine, %d Quellen mit Fehler" % (
        jetzt, len(termine), sum(bool(q["fehler"]) for q in anzeige)))


if __name__ == "__main__":
    sys.exit(main())
