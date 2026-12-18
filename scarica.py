"""Scarica risultati, partite in programma, quote e xG in dati/dati.csv."""
import datetime as dt
import io
import os
import re
import time
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

PRINCIPALI = {"I1": "ITA-Serie A", "E0": "ENG-Premier League", "F1": "FRA-Ligue 1",
              "D1": "GER-Bundesliga", "SP1": "ESP-La Liga"}
SECONDE = ["I2", "E1", "F2", "D2", "SP2"]
BASE = "https://www.football-data.co.uk"
QUOTE = [p + c for p in ("B365", "Avg", "Max") for c in ("H", "D", "A", ">2.5", "<2.5")]
COLONNE = (["Div", "Date", "Time", "HomeTeam", "AwayTeam", "FTHG", "FTAG", "HS", "AS", "HST", "AST", "HC", "AC"]
           + QUOTE + ["AvgCH", "AvgCD", "AvgCA", "HxG", "AxG"])

oggi = dt.date.today()
anno = oggi.year if oggi.month >= 7 else oggi.year - 1
STAGIONI = [f"{a % 100:02d}{(a + 1) % 100:02d}" for a in range(anno - 5, anno + 1)]


def leggi(url):
    """CSV da football-data; None se il file non esiste ancora."""
    for tentativo in range(3):
        try:
            r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 404:
                return None
            r.raise_for_status()
            testo = r.content.decode("utf-8-sig", errors="replace")
            df = pd.read_csv(io.StringIO(testo), dtype=str, on_bad_lines="skip")
            return df.dropna(subset=["Div", "HomeTeam", "AwayTeam"])
        except (requests.RequestException, KeyError, ValueError) as errore:
            print("  tentativo fallito:", url, errore)
            time.sleep(5 * (tentativo + 1))
    return None


def aggiungi_xg(div, lega, partite):
    """Aggiunge HxG e AxG da Understat alle partite di un campionato."""
    import soccerdata as sd

    u = sd.Understat(leagues=lega, seasons=STAGIONI).read_schedule().reset_index()
    u = u.dropna(subset=["home_xg", "away_xg", "home_goals", "away_goals"]).copy()
    u["giorno"] = pd.to_datetime(u["date"]).dt.normalize()
    u[["home_goals", "away_goals"]] = u[["home_goals", "away_goals"]].astype(float)

    fd = partite.dropna(subset=["FTHG", "FTAG"]).copy()
    fd["giorno"] = pd.to_datetime(fd["Date"], dayfirst=True, format="mixed")
    fd["casa_gol"] = fd["FTHG"].astype(float)
    fd["ospiti_gol"] = fd["FTAG"].astype(float)

    # I nomi delle squadre differiscono: si abbinano tramite data e risultato
    m = u.merge(fd, left_on=["giorno", "home_goals", "away_goals"],
                right_on=["giorno", "casa_gol", "ospiti_gol"])
    coppie = pd.concat([
        m[["home_team", "HomeTeam"]].set_axis(["u", "fd"], axis=1),
        m[["away_team", "AwayTeam"]].set_axis(["u", "fd"], axis=1)])
    nomi = coppie.groupby("u")["fd"].agg(lambda x: x.mode()[0]).to_dict()
    u["HomeTeam"] = u["home_team"].map(nomi)
    u["AwayTeam"] = u["away_team"].map(nomi)

    j = fd[["Date", "giorno", "HomeTeam", "AwayTeam"]].merge(
        u[["giorno", "HomeTeam", "AwayTeam", "home_xg", "away_xg"]],
        on=["HomeTeam", "AwayTeam"], suffixes=("", "_u"))
    j = j[(j["giorno"] - j["giorno_u"]).abs() <= pd.Timedelta(days=1)]
    print(f"  xG {div}: {len(j)} partite abbinate su {len(fd)}")
    j = j.rename(columns={"home_xg": "HxG", "away_xg": "AxG"})
    return partite.merge(j[["Date", "HomeTeam", "AwayTeam", "HxG", "AxG"]],
                         on=["Date", "HomeTeam", "AwayTeam"], how="left")


API = "https://api.football-data.org/v4"
CODICI = {"SA": "I1", "PL": "E0", "FL1": "F1", "BL1": "D1", "PD": "SP1"}
STOP = {"fc", "afc", "ac", "as", "cf", "ssc", "us", "rc", "rcd", "ud", "sd", "cd", "ca", "sc", "sv",
        "vfb", "vfl", "tsg", "fsv", "cfc", "calcio", "club", "de", "di", "del", "la", "le"}
# Nomi dell'API che il confronto automatico non riconosce (chiave = nome normalizzato)
ALIAS = {"manchester city": "Man City", "manchester united": "Man United",
         "wolverhampton wanderers": "Wolves", "nottingham forest": "Nott'm Forest",
         "paris saint germain": "Paris SG", "internazionale milano": "Inter",
         "atletico madrid": "Ath Madrid", "athletic": "Ath Bilbao", "espanyol": "Espanol", "espanyol barcelona": "Espanol",
         "bayern munchen": "Bayern Munich", "borussia monchengladbach": "M'gladbach",
         "saint etienne": "St Etienne", "stade rennais": "Rennes"}


def norm(nome):
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s.replace("'", ""))
    return [t for t in s.split() if t not in STOP and not t.isdigit()]


def contiene(corto, lungo):
    return bool(corto) and all(any(b.startswith(a) for b in lungo) for a in corto)


def abbina(candidati, nomi):
    """Nome usato da football-data.co.uk per una squadra dell'API; None se incerto."""
    mappa = {" ".join(norm(n)): n for n in nomi}
    for c in candidati:
        k = " ".join(norm(c))
        if ALIAS.get(k) in nomi:
            return ALIAS[k]
        if k in mappa:
            return mappa[k]
    for c in candidati:
        t = norm(c)
        trovati = [n for n in nomi if contiene(norm(n), t) or contiene(t, norm(n))]
        if len(trovati) == 1:
            return trovati[0]
    import difflib
    for c in candidati:
        v = difflib.get_close_matches(" ".join(norm(c)), list(mappa), n=1, cutoff=0.85)
        if v:
            return mappa[v[0]]
    return None


def da_api(nomi, gia):
    """Partite dei prossimi giorni da football-data.org (serve la chiave gratuita)."""
    chiave = os.environ.get("FOOTBALL_DATA_API_KEY", "").strip()
    if not chiave:
        print("Nessuna chiave API: salto il calendario aggiuntivo.")
        return []
    righe = []
    for codice, div in CODICI.items():
        try:
            r = requests.get(f"{API}/competitions/{codice}/matches", timeout=30,
                             headers={"X-Auth-Token": chiave},
                             params={"dateFrom": str(oggi), "dateTo": str(oggi + dt.timedelta(days=4))})
            r.raise_for_status()
            partite = r.json().get("matches", [])
        except (requests.RequestException, ValueError) as errore:
            print(f"  API {codice} non disponibile: {errore}")
            time.sleep(7)
            continue
        for m in partite:
            if m.get("status") not in ("SCHEDULED", "TIMED"):
                continue
            c, o = (abbina([s["name"], s.get("shortName") or ""], nomi[div])
                    for s in (m["homeTeam"], m["awayTeam"]))
            if not c or not o:
                print("  nome non abbinato:", m["homeTeam"]["name"], "-", m["awayTeam"]["name"])
                continue
            if (div, c, o) in gia:
                continue
            ora = dt.datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Rome"))
            righe.append({"Div": div, "Date": ora.strftime("%d/%m/%Y"), "Time": ora.strftime("%H:%M"),
                          "HomeTeam": c, "AwayTeam": o})
        time.sleep(7)  # il piano gratuito ammette 10 richieste al minuto
    print("Partite aggiunte dall'API:", len(righe))
    return righe


def main():
    pezzi = []
    nomi = {}
    for div in list(PRINCIPALI) + SECONDE:
        stagioni = [leggi(f"{BASE}/mmz4281/{s}/{div}.csv") for s in STAGIONI]
        stagioni = [df for df in stagioni if df is not None]
        if not stagioni:
            if div in PRINCIPALI:
                raise SystemExit(f"Nessun dato per {div}: mantengo il sito precedente.")
            continue
        partite = pd.concat(stagioni, ignore_index=True)
        print(div, len(partite), "partite")
        nomi[div] = set(partite["HomeTeam"]) | set(partite["AwayTeam"])
        if div in PRINCIPALI:
            try:
                partite = aggiungi_xg(div, PRINCIPALI[div], partite)
            except Exception as errore:  # gli xG sono facoltativi
                print(f"  xG non disponibili per {div}: {errore}")
        pezzi.append(partite)

    prossime = leggi(f"{BASE}/fixtures.csv")
    if prossime is None:
        raise SystemExit("fixtures.csv non scaricato: mantengo il sito precedente.")
    prossime = prossime.drop(columns=["FTHG", "FTAG"], errors="ignore")
    pezzi.append(prossime[prossime["Div"].isin(PRINCIPALI)])
    try:
        gia = set(zip(prossime["Div"], prossime["HomeTeam"], prossime["AwayTeam"]))
        extra = da_api(nomi, gia)
        if extra:
            pezzi.append(pd.DataFrame(extra))
    except Exception as errore:  # il calendario aggiuntivo è facoltativo
        print("Calendario API non disponibile:", errore)

    tutto = pd.concat(pezzi, ignore_index=True).reindex(columns=COLONNE)
    Path("sito/dati").mkdir(parents=True, exist_ok=True)
    tutto.to_csv("sito/dati/dati.csv", index=False)
    Path("sito/dati/aggiornato.txt").write_text(
        dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    print("Salvate", len(tutto), "righe")


if __name__ == "__main__":
    main()
