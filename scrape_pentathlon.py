#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Agente Pentathlon risultati (UIPM -> Notion) - versione 0.2.1 (03/12/2026)
==========================================================================

Progetto LA28 di Gualtiero - scheda 67.

Cosa fa:
1. legge l'elenco delle gare passate di Pentathlon sul sito UIPM
   (https://www.uipmworld.org/past-events, filtro Subsport = Pentathlon, dal DATA_INIZIO);
2. tiene solo le gare SENIOR individuali dei livelli scelti (Mondiali, Coppa del Mondo,
   Finale di Coppa del Mondo, Campionati continentali, Giochi multisport/olimpici);
3. per ogni gara apre la pagina dell'evento e legge le tabelle dei risultati
   (una tabella per genere e fase: Qualifications A/B/C/D, Semi-final A/B, Final);
4. cerca il codice atleta UIPM (es. M078861) nell'export XML del portale UIPM
   (uipm.gem-technology.com) e, se manca, nella pagina del profilo dell'atleta;
5. scrive un CSV di controllo (una riga per atleta e per fase) e un rapporto;
6. NOVITÀ 0.2: con DRY_RUN=false scrive in Notion, nel database «🤸 Agente Pentathlon»,
   SOLO le righe nuove (nessuna modifica, nessuna cancellazione: regola 10 del README).

NOVITÀ 0.2.1 (dopo la prova su GitHub del 03/12/2026): il NOC è quello della BANDIERA mostrata
dal sito in quella gara (neutrali = AIN), non quello dell'XML, che per i neutrali cambia da gara a gara
(BLR, RUS, ANA, ANB). Nel rapporto c'è l'elenco degli atleti neutrali o con bandiera UIPM.

Decisioni D1-D8 della scheda 67 §7 (accettate da Gualtiero il 03/12/2026):
una riga per atleta e fase; 6 livelli senior; tutte e tre le fasi; niente staffette
e squadre; tutte le colonne per disciplina; Data = ultimo giorno della gara.

Variabili d'ambiente (dal workflow):
- NOTION_TOKEN, NOTION_DATABASE_ID   Secrets del repository
- DRY_RUN          "true" (predefinito) = solo prova, nessuna scrittura; "false" = scrive
- DATA_INIZIO      data minima delle gare, formato AAAA-MM-GG (predefinito 2025-01-01)
- SOLO_GARA        testo da cercare nello slug o nel nome della gara (vuoto = tutte)
- ID_DA_PROFILO    "true" = apre la pagina del profilo per gli atleti senza codice nell'XML
- MAX_PROFILI      numero massimo di profili da aprire in un lancio (predefinito 200)
- SALVA_PAGINE     "true" = salva le pagine scaricate nella cartella pagine/ (diagnosi)
- TEMPO_MAX_MINUTI minuti dopo i quali smette di scrivere (predefinito 330): riprende al lancio dopo
"""

import csv
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime

import requests
from bs4 import BeautifulSoup

VERSIONE = "0.2.1"
AVVIO = time.time()

# ---------------------------------------------------------------------------
# 1. IMPOSTAZIONI
# ---------------------------------------------------------------------------
SITO = "https://www.uipmworld.org"
PORTALE = "https://uipm.gem-technology.com/uipm-portal/public"

# robots.txt di uipmworld.org chiede 10 secondi tra una richiesta e l'altra:
# lo rispettiamo. Per il portale dei file XML (altro server) bastano 2 secondi.
PAUSA_SITO = 10.0
PAUSA_PORTALE = 2.0

INTESTAZIONI = {
    "User-Agent": "LA28-agente-pentathlon/0.2.1 (progetto personale; github.com/vier80)",
    "Accept-Language": "en",
}


def leggi_variabile(nome, predefinito=""):
    """Legge una variabile d'ambiente e toglie gli errori di battitura più comuni:
    'solo_gara = cairo', 'SOLO_GARA: cairo' o "cairo" tra virgolette -> 'cairo'
    (lezione del taekwondo, scheda 61 §3.6)."""
    v = (os.environ.get(nome) or "").strip()
    v = re.sub(r"^\s*" + nome + r"\s*[:=]\s*", "", v, flags=re.I)
    v = v.strip().strip("'\"").strip()
    return v if v else predefinito


DATA_INIZIO = datetime.strptime(leggi_variabile("DATA_INIZIO", "2025-01-01"), "%Y-%m-%d").date()
SOLO_GARA = leggi_variabile("SOLO_GARA").lower()
ID_DA_PROFILO = leggi_variabile("ID_DA_PROFILO", "true").lower() == "true"
MAX_PROFILI = int(leggi_variabile("MAX_PROFILI", "200"))
SALVA_PAGINE = leggi_variabile("SALVA_PAGINE", "false").lower() == "true"

DRY_RUN = leggi_variabile("DRY_RUN", "true").lower() != "false"
TEMPO_MAX_MINUTI = float(leggi_variabile("TEMPO_MAX_MINUTI", "330"))

# Notion: il token e l'ID del database arrivano dai Secrets del repository.
NOTION_TOKEN = (os.environ.get("NOTION_TOKEN") or "").strip()
_id = re.search(r"[0-9a-fA-F]{32}", (os.environ.get("NOTION_DATABASE_ID") or "").replace("-", ""))
DATABASE_ID = _id.group(0) if _id else ""
NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",   # stessa versione degli agenti taekwondo e shooting
    "Content-Type": "application/json",
}
PAUSA_NOTION = 0.35        # secondi tra una scrittura e l'altra
LIMITE_NOTION = 10000      # una ricerca dell'API restituisce al massimo 10.000 righe (regola 11 del README)

# Nomi ESATTI delle colonne del db «🤸 Agente Pentathlon» (creato da Claude il 03/12/2026, scheda 67 §6)
COLONNE = ["Riga", "Player", "NOC", "ID UIPM", "Gender", "Fase", "Gruppo", "Posizione", "Totale",
           "Scherma punti", "Scherma pos", "Scherma vittorie", "Ostacoli punti", "Ostacoli tempo",
           "Nuoto punti", "Nuoto tempo", "Laser Run punti", "Laser Run tempo", "Handicap", "PWR PTS",
           "Torneo", "Livello", "Data", "Fonte", "ID univoco"]
# Tipo di ogni colonna in Notion (serve per costruire la riga da scrivere)
TIPI = {"Riga": "title", "Gender": "select", "Fase": "select", "Torneo": "select", "Livello": "select",
        "Data": "date", "Fonte": "url",
        "Posizione": "number", "Totale": "number", "Scherma punti": "number", "Scherma pos": "number",
        "Scherma vittorie": "number", "Ostacoli punti": "number", "Nuoto punti": "number",
        "Laser Run punti": "number", "Handicap": "number", "PWR PTS": "number"}
# tutte le altre colonne sono testo (rich_text)

FILE_CSV = "prova_pentathlon.csv"
FILE_RAPPORTO = "rapporto_pentathlon.txt"

# ---------------------------------------------------------------------------
# 2. REGOLE SULLE GARE
# ---------------------------------------------------------------------------
# Gare escluse per nome (giovanili, para, staffette, militari, universitarie...).
ESCLUSE = re.compile(
    r"\bU\s?1[0-9]\b|\bU\s?2[0-9]\b|under\s?\d+|junior|youth|olympic hopes|para\b|"
    r"relay|tetrathlon|masters?\b|cism|military|fisu|"
    r"universit|national open|open championships|memorial|central asian cup|baltic cup|"
    r"european cup|penta cup",
    re.I,
)

# Livello della gara: la PRIMA regola che corrisponde vince.
LIVELLI = [
    ("Giochi Olimpici", re.compile(r"olympic games", re.I)),
    ("Finale di Coppa del Mondo", re.compile(r"world cup final", re.I)),
    ("Coppa del Mondo", re.compile(r"world cup", re.I)),
    ("Campionati del Mondo", re.compile(r"world championships", re.I)),
    ("Giochi multisport", re.compile(
        r"asian games|odesur|central american and caribbean games|bolivarian games|"
        r"pan american games|mediterranean games|african games|games", re.I)),
    ("Campionati continentali", re.compile(
        r"(european|asian|african|oceania|pan american|south american|norceca|"
        r"southeast asian).*championships", re.I)),
]

# Nomi delle fasi come compaiono sul sito -> nome in italiano.
FASI = {
    "qualifications": "Qualificazione",
    "qualification": "Qualificazione",
    "semi-final": "Semifinale",
    "semi-finals": "Semifinale",
    "final": "Finale",
}

GENERI = {"men": "Men", "women": "Women"}

# Bandiera del sito (codice ISO a 2 lettere) -> codice NOC a 3 lettere.
# Il sito mostra il nome del Paese e la bandiera, non il codice NOC: questa tabella
# fa da ripiego; lo script la corregge da solo con i codici dell'XML (vedi impara_noc).
ISO2_NOC = {
    "af": "AFG", "ae": "UAE", "ar": "ARG", "at": "AUT", "au": "AUS", "bd": "BAN",
    "be": "BEL", "bf": "BUR", "bg": "BUL", "bo": "BOL", "br": "BRA", "by": "BLR",
    "ca": "CAN", "ch": "SUI", "cl": "CHI", "cn": "CHN", "co": "COL", "cu": "CUB",
    "cz": "CZE", "de": "GER", "do": "DOM", "ec": "ECU", "ee": "EST", "eg": "EGY",
    "es": "ESP", "fi": "FIN", "fr": "FRA", "gb": "GBR", "ge": "GEO", "gr": "GRE",
    "gt": "GUA", "hk": "HKG", "hu": "HUN", "id": "INA", "ie": "IRL", "in": "IND",
    "ir": "IRI", "it": "ITA", "jp": "JPN", "kg": "KGZ", "kr": "KOR", "kw": "KUW",
    "kz": "KAZ", "lb": "LBN", "lk": "SRI", "lt": "LTU", "md": "MDA", "mn": "MGL",
    "mx": "MEX", "my": "MAS", "np": "NEP", "nz": "NZL", "pa": "PAN", "pe": "PER",
    "ph": "PHI", "pl": "POL", "ps": "PLE", "pt": "POR", "ru": "RUS", "sa": "KSA",
    "se": "SWE", "sg": "SGP", "sk": "SVK", "th": "THA", "tr": "TUR", "tw": "TPE",
    "ua": "UKR", "us": "USA", "uy": "URU", "uz": "UZB", "ve": "VEN", "za": "RSA",
    "xa": "AIN",   # Individual Neutral Athlete
    "ui": "UIPM",  # atleti iscritti sotto la bandiera UIPM [DA VERIFICARE]
}

# ---------------------------------------------------------------------------
# 3. FUNZIONI DI SERVIZIO
# ---------------------------------------------------------------------------
sessione = requests.Session()
sessione.headers.update(INTESTAZIONI)
conta = {"richieste_sito": 0, "richieste_portale": 0, "tagliate": 0, "errori": 0}
_ultima = {"sito": 0.0, "portale": 0.0}


def scarica(url, server="sito", deve_finire_con=None, tentativi=3):
    """Scarica una pagina rispettando la pausa del server.
    Se 'deve_finire_con' è indicato (es. '</html>'), controlla che la pagina non sia
    arrivata tagliata a metà; in quel caso la riscarica (lezione del taekwondo)."""
    pausa = PAUSA_SITO if server == "sito" else PAUSA_PORTALE
    for prova in range(1, tentativi + 1):
        attesa = pausa - (time.time() - _ultima[server])
        if attesa > 0:
            time.sleep(attesa)
        _ultima[server] = time.time()
        conta["richieste_" + server] += 1
        try:
            r = sessione.get(url, timeout=90)
        except requests.RequestException as e:
            print(f"  ! errore di rete ({prova}/{tentativi}) {url}: {e}")
            continue
        if r.status_code != 200:
            print(f"  ! risposta {r.status_code} ({prova}/{tentativi}) {url}")
            if r.status_code in (403, 404):
                break
            continue
        r.encoding = "utf-8"
        testo = r.text
        if deve_finire_con and not testo.rstrip().endswith(deve_finire_con):
            conta["tagliate"] += 1
            print(f"  ! pagina tagliata ({len(testo)} caratteri), la riscarico: {url}")
            continue
        return testo
    conta["errori"] += 1
    return None


def salva_pagina(nome, testo):
    """Con SALVA_PAGINE=true salva una copia della pagina per la diagnosi."""
    if not SALVA_PAGINE or testo is None:
        return
    os.makedirs("pagine", exist_ok=True)
    with open(os.path.join("pagine", nome), "w", encoding="utf-8") as f:
        f.write(testo)


def normalizza_nome(s):
    """'CLERGEAU Étienne' -> 'CLERGEAUETIENNE': serve per confrontare i nomi
    dell'HTML (COGNOME Nome) con quelli dell'XML (Name + GName)."""
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^A-Z]", "", s.upper())


def numero(s):
    """'1603' -> 1603 ; '' o '-' -> None."""
    s = (s or "").strip().replace(",", "")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return None


def leggi_data(s):
    """'14 Nov 2026' -> date(2026, 11, 14)."""
    s = re.sub(r"\s+", " ", (s or "").strip())
    for formato in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, formato).date()
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------------------
# 4. ELENCO DELLE GARE
# ---------------------------------------------------------------------------
def elenco_gare():
    """Legge tutte le pagine di past-events filtrate (Pentathlon, dal DATA_INIZIO)."""
    gare, viste = [], set()
    data_txt = DATA_INIZIO.strftime("%d %b %Y")
    for pagina in range(0, 40):  # 40 pagine = 400 gare: ben oltre il necessario
        url = (f"{SITO}/past-events?field_subsport=Pentathlon"
               f"&field_start_end_date_value%5Bdate%5D={requests.utils.quote(data_txt)}"
               f"&page={pagina}")
        html = scarica(url, "sito", deve_finire_con="</html>")
        if html is None:
            print(f"  ! elenco: pagina {pagina} non letta, mi fermo")
            break
        if pagina == 0:
            salva_pagina("elenco_0.html", html)
        soup = BeautifulSoup(html, "html.parser")
        articoli = soup.select("article.uipm-event-list")
        nuove = 0
        for a in articoli:
            link = a.select_one(".field--name-title-field a")
            if not link:
                continue
            slug = link.get("href", "").split("/event/")[-1].strip("/")
            if not slug or slug in viste:
                continue
            viste.add(slug)
            nuove += 1
            date_ = [t.get("datetime") for t in a.select("time")]
            citta = a.select_one(".field--name-field-city .field__item")
            paese = a.select_one(".flag-icon-suffix")
            gare.append({
                "slug": slug,
                "titolo": re.sub(r"\s+", " ", link.get_text(" ", strip=True)),
                "inizio": leggi_data(date_[0]) if date_ else None,
                "fine": leggi_data(date_[-1]) if date_ else None,
                "citta": citta.get_text(strip=True) if citta else "",
                "paese": paese.get_text(strip=True) if paese else "",
                "ha_risultati": a.select_one(".results-link") is not None,
                "uipm": a.select_one(".is-uipm-event") is not None,
            })
        if not articoli or nuove == 0:
            break
    return gare


def livello_gara(titolo):
    """Restituisce il livello della gara oppure None se la gara è esclusa."""
    if ESCLUSE.search(titolo):
        return None
    for nome, regola in LIVELLI:
        if regola.search(titolo):
            return nome
    return None


def nome_torneo(g):
    """Nome leggibile e UNICO: molte gare si chiamano uguali
    ('UIPM 2026 Pentathlon World Cup' tre volte), quindi si aggiungono città e anno.
    Le virgole si tolgono perché Notion non le accetta nei select."""
    nome = g["titolo"]
    if g["citta"] and g["citta"].lower().split(",")[0] not in nome.lower():
        nome += " " + g["citta"].split(",")[0]
    anno = str(g["fine"].year) if g["fine"] else ""
    if anno and anno not in nome:
        nome += " " + anno
    return re.sub(r"\s+", " ", nome.replace(",", " ")).strip()


# ---------------------------------------------------------------------------
# 5. PAGINA DI UNA GARA: TABELLE DEI RISULTATI
# ---------------------------------------------------------------------------
def leggi_fase(data_id):
    """'Men|Qualifications A' -> ('Men', 'Qualificazione', 'A').
    Restituisce None per staffette, squadre e categorie giovanili."""
    parti = [p.strip() for p in data_id.split("|")]
    if any(re.search(r"relay|team", p, re.I) for p in parti):
        return None
    if len(parti) == 3:  # es. 'Seniors|Men|Final' (alcune gare con più categorie)
        if not re.match(r"senior", parti[0], re.I):
            return None
        parti = parti[1:]
    if len(parti) != 2:
        return None
    genere = GENERI.get(parti[0].lower())
    m = re.match(r"(qualifications?|semi-finals?|final)\s*([A-Z])?$", parti[1], re.I)
    if not genere or not m:
        return None
    return genere, FASI[m.group(1).lower()], (m.group(2) or "").upper()


def leggi_tabelle(html):
    """Legge tutte le tabelle individuali di una pagina gara.
    Colonne del sito (19 celle per riga):
      0 Pos · 1 Nome · 2 Nazione · 3 Totale ·
      4-6 Scherma (punti, posizione, vittorie) · 7-9 Ostacoli (punti, pos, tempo) ·
      10-12 Nuoto (punti, pos, tempo) · 13-16 Laser Run (punti, pos, tempo, SR) ·
      17 HCP (handicap di partenza) · 18 PWR PTS (punti del ranking mondiale)."""
    soup = BeautifulSoup(html, "html.parser")
    righe, controlli = [], []
    gem = re.search(r"export-competition-results-(?:xml|xls)/(\d+)", html)
    for blocco in soup.select(".table-wrapper[data-id]"):
        fase = leggi_fase(blocco.get("data-id", ""))
        if fase is None:
            continue
        genere, nome_fase, gruppo = fase
        attese, lette = 0, 0
        for tr in blocco.select("tbody tr"):
            celle = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(celle) < 19 or not celle[1]:
                continue  # la prima riga di ogni tabella è la sotto-intestazione
            attese += 1
            link = tr.select_one('a[href*="/athlete/"]')
            bandiera = tr.select_one('[class*="flag-iso2-"]')
            iso2 = ""
            if bandiera:
                m = re.search(r"flag-iso2-h\d+-([a-z]{2})", " ".join(bandiera.get("class", [])))
                iso2 = m.group(1) if m else ""
            righe.append({
                "genere": genere, "fase": nome_fase, "gruppo": gruppo,
                "pos": numero(celle[0]), "pos_testo": celle[0],
                "nome": celle[1],
                "profilo": link.get("href", "").split("/athlete/")[-1] if link else "",
                "paese": celle[2], "iso2": iso2,
                "totale": numero(celle[3]),
                "sch_punti": numero(celle[4]), "sch_pos": numero(celle[5]), "sch_vitt": numero(celle[6]),
                "ost_punti": numero(celle[7]), "ost_pos": numero(celle[8]), "ost_tempo": celle[9],
                "nuo_punti": numero(celle[10]), "nuo_pos": numero(celle[11]), "nuo_tempo": celle[12],
                "lr_punti": numero(celle[13]), "lr_pos": numero(celle[14]), "lr_tempo": celle[15],
                "lr_sr": celle[16], "hcp": numero(celle[17]), "pwr": numero(celle[18]),
            })
            lette += 1
        controlli.append((blocco.get("data-id"), attese, lette))
    return righe, controlli, (gem.group(1) if gem else None)


# ---------------------------------------------------------------------------
# 6. CODICI ATLETA UIPM (XML del portale e pagine profilo)
# ---------------------------------------------------------------------------
codici = {}       # nome normalizzato -> (ID UIPM, NOC)
iso_imparati = {}  # iso2 -> NOC, imparati confrontando HTML e XML


def leggi_xml(gem_id):
    """Scarica l'export XML della gara e aggiunge i codici UIPM al dizionario.
    Alcune gare hanno l'XML VUOTO (0 caratteri): restituisce 0 e si va avanti."""
    testo = scarica(f"{PORTALE}/export-competition-results-xml/{gem_id}", "portale")
    if not testo or not testo.strip():
        return 0
    salva_pagina(f"xml_{gem_id}.xml", testo)
    try:
        radice = ET.fromstring(testo.encode("utf-8"))
    except ET.ParseError as e:
        print(f"  ! XML {gem_id} non leggibile: {e}")
        return 0
    n = 0
    for r in radice.iter("row"):
        if r.get("Name2"):  # staffette e squadre: più atleti nella stessa riga
            continue
        if r.get("Id") and r.get("Name"):
            codici[normalizza_nome(r.get("Name", "") + r.get("GName", ""))] = (r.get("Id"), r.get("Nation", ""))
            n += 1
    return n


def impara_noc(righe):
    """Confronta bandiera dell'HTML e NOC dell'XML per correggere la tabella ISO2_NOC."""
    for r in righe:
        c = codici.get(normalizza_nome(r["nome"]))
        if c and r["iso2"] and c[1]:
            iso_imparati.setdefault(r["iso2"], {}).setdefault(c[1], 0)
            iso_imparati[r["iso2"]][c[1]] += 1


def noc_di(iso2, noc_xml=""):
    """NOVITÀ 0.2.1 · NOC come lo MOSTRA IL SITO in quella gara (bandiera della tabella), senza
    conversioni: è la regola di taekwondo, scherma e squash (scheda 61, anomalia A6).
    Per i neutrali l'XML dà codici diversi da gara a gara (BLR, RUS, ANA, ANB, AIN), mentre la
    bandiera della pagina è sempre «Individual Neutral Athlete» -> AIN. L'ELO riunirà lo stesso
    atleta con l'ID UIPM.
    Solo se la bandiera non è nella tabella ISO2_NOC si usa il NOC dell'XML, poi quello imparato."""
    if iso2 in ISO2_NOC:
        return ISO2_NOC[iso2]
    if noc_xml:
        return noc_xml
    if iso2 in iso_imparati:
        return max(iso_imparati[iso2], key=iso_imparati[iso2].get)
    return ""


profili_letti = {}


def codice_da_profilo(slug):
    """Apre /athlete/<slug> e cerca il codice UIPM (M o W + 6 cifre)."""
    if slug in profili_letti:
        return profili_letti[slug]
    html = scarica(f"{SITO}/athlete/{slug}", "sito", deve_finire_con="</html>")
    trovati = sorted(set(re.findall(r"\b[MW]0\d{5}\b", html or "")))
    profili_letti[slug] = trovati[0] if len(trovati) == 1 else ""
    if len(trovati) > 1:
        print(f"  ! profilo {slug}: più codici {trovati}, lasciato vuoto")
    return profili_letti[slug]


# ---------------------------------------------------------------------------
# 7. NOTION (NOVITÀ 0.2)
# ---------------------------------------------------------------------------
def notion(metodo, percorso, **kwargs):
    """Chiamata all'API di Notion; riprova se Notion è occupato (429) o in errore (5xx)."""
    r = None
    for tentativo in range(5):
        r = requests.request(metodo, "https://api.notion.com/v1" + percorso,
                             headers=NOTION_HEADERS, timeout=60, **kwargs)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", 2)) + tentativo)
            continue
        break
    if r.status_code == 404:
        raise RuntimeError("Notion non trova il database: aprilo, ••• → Connessioni, "
                           "aggiungi la connessione «Agente Squash».")
    if not r.ok:
        raise RuntimeError(f"Notion ha risposto {r.status_code}: {r.text[:400]}")
    return r.json()


def controlla_colonne():
    """Si ferma se nel database manca una colonna con il nome esatto della scheda 67 §6."""
    props = notion("GET", f"/databases/{DATABASE_ID}")["properties"]
    mancanti = [c for c in COLONNE if c not in props]
    if mancanti:
        sys.exit("ERRORE: nel database non trovo le colonne: " + ", ".join(mancanti)
                 + ". Colonne presenti: " + ", ".join(props))


def _testo_prop(pagina, nome):
    """Legge una proprietà di testo, titolo o select come testo semplice."""
    p = pagina["properties"].get(nome) or {}
    if p.get("type") == "select":
        return (p.get("select") or {}).get("name", "") or ""
    parti = p.get("rich_text") or p.get("title") or []
    return "".join(x.get("plain_text", "") for x in parti)


def righe_notion():
    """Tutte le righe già in Notion: ID univoco, impronta e codice UIPM.

    Per il limite delle 10.000 righe a ricerca, la lettura è divisa per Livello e Gender
    (12 ricerche). Se una arrivasse al limite lo script si ferma invece di creare doppioni.
    """
    righe = []
    livelli = [nome for nome, _ in LIVELLI]
    for livello in livelli:
        for genere in ("Men", "Women"):
            n, cursore = 0, None
            while True:
                corpo = {"page_size": 100, "filter": {"and": [
                    {"property": "Livello", "select": {"equals": livello}},
                    {"property": "Gender", "select": {"equals": genere}}]}}
                if cursore:
                    corpo["start_cursor"] = cursore
                dati = notion("POST", f"/databases/{DATABASE_ID}/query", json=corpo)
                for pagina in dati["results"]:
                    uid = _testo_prop(pagina, "ID univoco")
                    if uid:
                        righe.append({"uid": uid, "id_uipm": _testo_prop(pagina, "ID UIPM"),
                                      "chiave": impronta_da_uid(uid, _testo_prop(pagina, "Player"))})
                    n += 1
                if not dati.get("has_more"):
                    break
                cursore = dati["next_cursor"]
            if n >= LIMITE_NOTION:
                sys.exit(f"ERRORE: {livello} {genere}: {n} righe, è il limite di Notion. "
                         f"Va divisa ancora la lettura.")
    return righe


def impronta_da_uid(uid, nome):
    """'Impronta' di una riga che non dipende dall'indirizzo del profilo dell'atleta:
    gara + genere + fase e gruppo + nome normalizzato. Se il sito cambiasse lo slug del profilo
    (es. 'omar-amer' -> 'omar-amer-0'), la riga non verrebbe scritta una seconda volta
    (lezione del taekwondo 0.5, dove il sito aveva cambiato i codici degli incontri)."""
    parti = uid.split("|")
    return "|".join(parti[:3] + [normalizza_nome(nome)])


def valore_notion(colonna, v):
    """Trasforma un valore Python nel formato che l'API di Notion vuole per quella colonna."""
    tipo = TIPI.get(colonna, "text")
    if tipo == "title":
        return {"title": [{"text": {"content": str(v)[:2000]}}]}
    if tipo == "select":
        return {"select": {"name": str(v).replace(",", " ")[:100]} if v else None}
    if tipo == "number":
        return {"number": v if isinstance(v, (int, float)) else None}
    if tipo == "date":
        return {"date": {"start": str(v)} if v else None}
    if tipo == "url":
        return {"url": v or None}
    return {"rich_text": [{"text": {"content": str(v)[:2000]}}] if v not in (None, "") else []}


def crea_riga(valori):
    """Scrive UNA riga nuova (non modifica e non cancella mai righe esistenti)."""
    props = {c: valore_notion(c, valori.get(c)) for c in COLONNE}
    notion("POST", "/pages", json={"parent": {"database_id": DATABASE_ID}, "properties": props})


def valori_riga(r):
    """Una riga letta dal sito -> dizionario con i nomi ESATTI delle colonne Notion."""
    g = r["gara"]
    fase = r["fase"] + (" " + r["gruppo"] if r["gruppo"] else "")
    return {
        "Riga": f"{r['nome']} · {fase}", "Player": r["nome"], "NOC": r["noc"], "ID UIPM": r["id_uipm"],
        "Gender": r["genere"], "Fase": r["fase"], "Gruppo": r["gruppo"],
        "Posizione": r["pos"], "Totale": r["totale"],
        "Scherma punti": r["sch_punti"], "Scherma pos": r["sch_pos"], "Scherma vittorie": r["sch_vitt"],
        "Ostacoli punti": r["ost_punti"], "Ostacoli tempo": r["ost_tempo"],
        "Nuoto punti": r["nuo_punti"], "Nuoto tempo": r["nuo_tempo"],
        "Laser Run punti": r["lr_punti"], "Laser Run tempo": r["lr_tempo"],
        "Handicap": r["hcp"], "PWR PTS": r["pwr"],
        "Torneo": g["torneo"], "Livello": g["livello"], "Data": g["fine"].isoformat() if g["fine"] else "",
        "Fonte": f"{SITO}/event/{g['slug']}", "ID univoco": r["id_univoco"],
    }


def minuti():
    return (time.time() - AVVIO) / 60


# ---------------------------------------------------------------------------
# 8. PROGRAMMA PRINCIPALE
# ---------------------------------------------------------------------------
def main():
    inizio = time.time()
    oggi = date.today()
    modo = "SOLO PROVA (nessuna scrittura in Notion)" if DRY_RUN else "SCRITTURA in Notion"
    print(f"Agente Pentathlon {VERSIONE} - {modo}")
    print(f"Gare dal {DATA_INIZIO} · filtro SOLO_GARA: {SOLO_GARA!r} · ID da profilo: {ID_DA_PROFILO}")

    # --- 8.1 Notion: righe già presenti (in prova solo se i Secrets ci sono) ---
    gia_notion = []
    nota_notion = ""
    if not DRY_RUN:
        if not NOTION_TOKEN or not DATABASE_ID:
            sys.exit("ERRORE: mancano NOTION_TOKEN o NOTION_DATABASE_ID (Secrets del repository).")
        controlla_colonne()
        gia_notion = righe_notion()
        nota_notion = f"Righe già presenti in Notion: {len(gia_notion)}"
    elif NOTION_TOKEN and DATABASE_ID:
        try:
            controlla_colonne()
            gia_notion = righe_notion()
            nota_notion = f"(prova) Righe già presenti in Notion: {len(gia_notion)}"
        except (RuntimeError, SystemExit) as e:
            nota_notion = f"(prova) Notion non letto: {e}"
    else:
        nota_notion = "(prova) Notion non letto: Secrets assenti"
    print(nota_notion)
    gia_uid = {x["uid"] for x in gia_notion}
    gia_chiavi = {x["chiave"] for x in gia_notion}
    # codici UIPM già scritti in Notion, per slug del profilo: così non si riaprono i profili ogni giorno
    for x in gia_notion:
        slug_profilo = x["uid"].split("|")[-1]
        if x["id_uipm"] and slug_profilo:
            profili_letti.setdefault(slug_profilo, x["id_uipm"])

    # --- 8.2 Elenco delle gare e scelta ---
    gare = elenco_gare()
    print(f"Gare di Pentathlon nell'elenco del sito (dal {DATA_INIZIO}): {len(gare)}")

    scelte, escluse, senza_ris = [], [], []
    for g in gare:
        g["livello"] = livello_gara(g["titolo"])
        if SOLO_GARA and SOLO_GARA not in g["slug"].lower() and SOLO_GARA not in g["titolo"].lower():
            continue
        if g["livello"] is None:
            escluse.append(g)
        elif not g["ha_risultati"] or (g["inizio"] and g["inizio"] > oggi):
            senza_ris.append(g)
        else:
            scelte.append(g)
    if not scelte:
        print("Nessuna gara scelta. Prime 15 gare dell'elenco (diagnosi):")
        for g in gare[:15]:
            print(f"   {g['inizio']} | {g['titolo']} | {g['slug']} | risultati={g['ha_risultati']}")

    # --- 8.3 Pagine delle gare e XML ---
    tutte, rapporto_gare, anomalie = [], [], []
    xml_vuoti = []
    for n, g in enumerate(sorted(scelte, key=lambda x: x["inizio"] or oggi), 1):
        print(f"[{n}/{len(scelte)}] {g['titolo']} ({g['citta']}, {g['inizio']} - {g['fine']}) · {g['livello']}")
        html = scarica(f"{SITO}/event/{g['slug']}", "sito", deve_finire_con="</html>")
        if html is None:
            anomalie.append(f"{g['slug']}: pagina non letta")
            continue
        if n <= 25:
            salva_pagina(f"gara_{g['slug']}.html", html)
        righe, controlli, gem = leggi_tabelle(html)
        n_xml = leggi_xml(gem) if gem else 0
        if gem and n_xml == 0:
            xml_vuoti.append(f"{nome_torneo(g)} (export {gem})")
        if not righe:
            anomalie.append(f"{g['slug']}: link «Results» presente ma nessuna tabella individuale")
        for data_id, attese, lette in controlli:
            if attese != lette:
                anomalie.append(f"{g['slug']} {data_id}: righe nella pagina {attese}, lette {lette}")
        g["torneo"] = nome_torneo(g)
        g["gem"] = gem
        for r in righe:
            r["gara"] = g
        tutte.extend(righe)
        fasi = {}
        for r in righe:
            k = f"{r['genere'][0]}-{r['fase'][:4]}"
            fasi[k] = fasi.get(k, 0) + 1
        rapporto_gare.append(f"{g['inizio']} · {g['torneo']} · {g['livello']} · righe {len(righe)} · "
                             f"XML {gem or '-'} ({n_xml} atleti) · {fasi}")

    # --- 8.4 ID univoco e righe nuove ---
    # ID univoco: slug gara | genere | fase+gruppo | profilo (o nome se manca il link).
    visti, ripetuti = set(), 0
    for r in tutte:
        chi = r["profilo"] or normalizza_nome(r["nome"]).lower()
        fase = r["fase"] + (" " + r["gruppo"] if r["gruppo"] else "")
        r["id_univoco"] = f"{r['gara']['slug']}|{r['genere']}|{fase}|{chi}"
        r["chiave"] = impronta_da_uid(r["id_univoco"], r["nome"])
        if r["id_univoco"] in visti:
            ripetuti += 1
        visti.add(r["id_univoco"])
    nuove, doppi_notion, chiavi_lancio = [], 0, set()
    for r in tutte:
        if r["id_univoco"] in gia_uid:
            continue
        if r["chiave"] in gia_chiavi or r["chiave"] in chiavi_lancio:
            doppi_notion += 1          # stessa riga già scritta con un altro indirizzo del profilo
            continue
        chiavi_lancio.add(r["chiave"])
        nuove.append(r)

    # --- 8.5 Codici UIPM e NOC: XML, poi Notion, poi profili (solo per le righe NUOVE) ---
    impara_noc(tutte)
    profili_aperti = 0
    for r in tutte:
        c = codici.get(normalizza_nome(r["nome"]))
        r["id_uipm"] = c[0] if c else profili_letti.get(r["profilo"], "")
        r["noc_xml"] = c[1] if c else ""
        r["noc"] = noc_di(r["iso2"], r["noc_xml"])   # NOVITÀ 0.2.1: prima vince la bandiera del sito
    mancanti = sorted({r["profilo"] for r in nuove if not r["id_uipm"] and r["profilo"]})
    print(f"Righe nuove: {len(nuove)} · atleti nuovi senza codice UIPM: {len(mancanti)}")
    if ID_DA_PROFILO:
        for slug in mancanti[:MAX_PROFILI]:
            codice_da_profilo(slug)
            profili_aperti += 1
        for r in tutte:
            if not r["id_uipm"] and r["profilo"] in profili_letti:
                r["id_uipm"] = profili_letti[r["profilo"]]

    # --- 8.6 CSV di controllo (punto e virgola, per Excel) con i nomi delle colonne Notion ---
    with open(FILE_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE + ["Nuova"], delimiter=";")
        w.writeheader()
        id_nuove = {r["id_univoco"] for r in nuove}
        for r in tutte:
            w.writerow({**valori_riga(r), "Nuova": "sì" if r["id_univoco"] in id_nuove else ""})

    # --- 8.7 Scrittura in Notion (solo righe nuove) ---
    scritte, errori, fermato = 0, 0, False
    if not DRY_RUN:
        for r in nuove:
            if minuti() > TEMPO_MAX_MINUTI:
                fermato = True
                print(f"ATTENZIONE: fermo dopo {TEMPO_MAX_MINUTI:.0f} minuti; il prossimo lancio riprende da qui.")
                break
            try:
                crea_riga(valori_riga(r))
                scritte += 1
                if scritte % 200 == 0:
                    print(f"  ... righe scritte: {scritte}/{len(nuove)}")
                time.sleep(PAUSA_NOTION)
            except RuntimeError as e:
                errori += 1
                print(f"  ! errore su {r['id_univoco']}: {e}")

    # --- 8.8 Rapporto ---
    per_livello, per_fase = {}, {}
    for r in tutte:
        per_livello[r["gara"]["livello"]] = per_livello.get(r["gara"]["livello"], 0) + 1
        per_fase[r["fase"]] = per_fase.get(r["fase"], 0) + 1
    senza_id = [r for r in tutte if not r["id_uipm"]]
    senza_noc = sorted({f"{r['iso2']}={r['paese']}" for r in tutte if not r["noc"]})
    pos_strane = sorted({r["pos_testo"] for r in tutte if r["pos"] is None})
    italiani = [r for r in tutte if r["noc"] == "ITA" and r["fase"] == "Finale" and r["pos"] and r["pos"] <= 8]
    conflitti = {k: v for k, v in iso_imparati.items() if len(v) > 1 or ISO2_NOC.get(k) not in v}

    L = []
    L.append(f"RAPPORTO AGENTE PENTATHLON {VERSIONE} - {modo} - {datetime.now():%Y-%m-%d %H:%M}")
    L.append(nota_notion)
    L.append(f"Gare nell'elenco (Pentathlon, dal {DATA_INIZIO}): {len(gare)}")
    L.append(f"Gare lette: {len(scelte)} · senza risultati o future: {len(senza_ris)} · escluse: {len(escluse)}")
    L.append(f"Righe (atleta x fase): {len(tutte)} · ID univoci ripetuti: {ripetuti} (deve essere 0)")
    L.append(f"Righe nuove (non ancora in Notion): {len(nuove)} · già in Notion con un altro indirizzo "
             f"del profilo (non riscritte): {doppi_notion}")
    if DRY_RUN:
        L.append("Righe scritte in Notion: 0 (è una prova)")
    else:
        L.append(f"Righe scritte in Notion: {scritte} · errori: {errori}"
                 + (" · FERMATO per tempo: il prossimo lancio completa" if fermato else ""))
    L.append(f"Per livello: {per_livello}")
    L.append(f"Per fase: {per_fase}")
    L.append(f"Codice UIPM presente: {len(tutte) - len(senza_id)} · mancante: {len(senza_id)} "
             f"(profili aperti in questo lancio: {profili_aperti})")
    L.append(f"Bandiere senza NOC: {senza_noc or 'nessuna'}")
    L.append(f"Bandiere con NOC diverso nell'XML (si scrive quello della bandiera): {conflitti or 'nessuna'}")
    L.append(f"Posizioni non numeriche: {pos_strane or 'nessuna'}")
    L.append(f"Richieste: sito {conta['richieste_sito']} · portale {conta['richieste_portale']} · "
             f"pagine tagliate {conta['tagliate']} · errori {conta['errori']}")
    L.append(f"Tempo: {(time.time() - inizio) / 60:.1f} minuti")
    L.append("")
    L.append("GARE LETTE")
    L.extend("  " + x for x in rapporto_gare)
    L.append("")
    L.append("EXPORT XML VUOTI (codici presi dagli altri XML, da Notion o dai profili)")
    L.extend("  " + x for x in xml_vuoti or ["nessuno"])
    L.append("")
    L.append("GARE SENZA RISULTATI O FUTURE")
    L.extend(f"  {g['inizio']} · {g['titolo']} ({g['citta']})" for g in senza_ris)
    L.append("")
    L.append("GARE ESCLUSE (giovanili, para, staffette, open nazionali, militari...)")
    L.extend(f"  {g['inizio']} · {g['titolo']} ({g['citta']})" for g in escluse)
    L.append("")
    L.append("ANOMALIE")
    L.extend("  " + x for x in anomalie or ["nessuna"])
    L.append("")
    L.append("RIGHE SENZA LINK AL PROFILO (ID univoco costruito con il nome)")
    L.extend(f"  {r['gara']['torneo']} · {r['genere']} {r['fase']} {r['gruppo']} · {r['nome']}"
             for r in tutte if not r["profilo"])
    L.append("")
    # NOVITÀ 0.2.1: atleti con bandiera neutrale (AIN) o UIPM, con il NOC che dà l'XML
    neutrali = {}
    for r in tutte:
        if r["iso2"] in ("xa", "ui"):
            k = (r["nome"], r["noc"])
            neutrali.setdefault(k, set()).add(r["noc_xml"] or "-")
    L.append(f"ATLETI NEUTRALI O CON BANDIERA UIPM: {len(neutrali)} (NOC scritto · NOC nell'XML)")
    L.extend(f"  {nome} · {noc} · XML {', '.join(sorted(x))}" for (nome, noc), x in sorted(neutrali.items()))
    L.append("")
    L.append("ITALIANI NEI PRIMI 8 DELLE FINALI")
    L.extend(f"  {r['gara']['torneo']} · {r['genere']} · {r['pos']}° {r['nome']} ({r['totale']} punti)"
             for r in italiani)
    testo = "\n".join(L)
    with open(FILE_RAPPORTO, "w", encoding="utf-8") as f:
        f.write(testo + "\n")
    print("\n" + testo)
    return 0 if tutte and not errori else 1


if __name__ == "__main__":
    try:
        codice = main()
    except SystemExit as e:
        # anche gli arresti volontari (es. Secrets mancanti) finiscono nel rapporto
        with open(FILE_RAPPORTO, "a", encoding="utf-8") as f:
            f.write(f"{e.code}\n")
        print(e.code)
        codice = e.code if isinstance(e.code, int) else 1
    sys.exit(codice)
