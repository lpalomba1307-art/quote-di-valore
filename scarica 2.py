"""Scarica risultati, partite in programma, quote e xG in dati/dati.csv."""
import datetime as dt
import io
import time
from pathlib import Path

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


def main():
    pezzi = []
    for div in list(PRINCIPALI) + SECONDE:
        stagioni = [leggi(f"{BASE}/mmz4281/{s}/{div}.csv") for s in STAGIONI]
        stagioni = [df for df in stagioni if df is not None]
        if not stagioni:
            if div in PRINCIPALI:
                raise SystemExit(f"Nessun dato per {div}: mantengo il sito precedente.")
            continue
        partite = pd.concat(stagioni, ignore_index=True)
        print(div, len(partite), "partite")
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

    tutto = pd.concat(pezzi, ignore_index=True).reindex(columns=COLONNE)
    Path("sito/dati").mkdir(parents=True, exist_ok=True)
    tutto.to_csv("sito/dati/dati.csv", index=False)
    Path("sito/dati/aggiornato.txt").write_text(
        dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    print("Salvate", len(tutto), "righe")


if __name__ == "__main__":
    main()
