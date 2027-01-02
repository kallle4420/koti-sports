#!/usr/bin/env python3
"""
Kodin urheiludata: hakee sarjojen otteluohjelmat ja sarjataulukot ja kirjoittaa ne yhteen tiedostoon
sports_data.json, joka julkaistaan salaiseen gistiin. Koti-sovellus lukee sen (yksi pyyntö laitteelta, ei avaimia
sovelluksessa). Ajastus: .github/workflows/update_sports.yml (julkinen repo, jotta Actions-minuutit ovat ilmaisia).

Lähteet (kaikki ilmaisia), päätetty 2026-12-14:
  - Otteluohjelma ja paikat itse: ESPN scoreboard, Euroliigan api-live.euroleague.net, liiga.fi/api/v2/games ja Korisliiga basket.fi:n tilastopalvelusta.
    Koko kauden ohjelma kerran viikossa (full_schedule_at); muissa ajoissa vain tuloksettomien otteluiden tulokset.
  - Tulokset VAIN päättyneistä otteluista (ei keskeneräisiä) ja sarjataulukot samassa ajossa klo 1 ja 13 (Suomen aikaa).
  - ONE Championship: virallinen kalenterisyöte (calendar.onefc.com, ICS), kaikki tapahtumat. Ei tuloksia.
  - Nyrkkeily: TheSportsDB:n ilmainen rajapinta päivä kerrallaan (koko kauden haku antaa vain 15 ottelua).
  - The Odds API (/v4/sports/{key}/events, ilmainen) vain varalle, jos oma lähde ei anna sarjan ohjelmaa.

Vikasietoisuus: jokainen sarja omassa try/exceptissä. Jos sarjan haku epäonnistuu, edellisen ajon tieto säilyy
(merkitään "stale"). Haut tehdään peräkkäin, pienellä tauolla ja selkeällä User-Agentilla. Ei logo-osoitteita.
Vain Pythonin vakiokirjasto.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

FULL_DAYS = 300     # koko kausi: näin pitkälle (haku loppuu, kun viikkoja on peräkkäin tyhjänä)
FULL_EVERY = 7      # päivää koko kauden ohjelman hakujen välillä
NEAR_DAYS = 3       # kevyessä ajossa tarkistettavat lähipäivät (siirretyt ottelut)
RESULT_DAYS = 330   # koko kauden tulokset (joukkuesivu näyttää kauden ensimmäisestä ottelusta alkaen)

# Workflow antaa polun (SPORTS_OUT, gistin nykyinen sisältö); oletus skriptin vieressä (paikallinen ajo).
OUT = os.environ.get("SPORTS_OUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "sports_data.json")
UA = "KotiSportsBot/1.0 (+https://github.com/kallle4420/koti-releases; open source TV launcher)"
PAUSE = 1.0  # sekuntia pyyntöjen välillä (kohteliaisuus)
ODDS_KEY = os.environ.get("ODDS_API_KEY", "").strip()

# id: (nimi, laji, Odds API -avain tai None, ESPN-polku tai None, erikoislähde)
LEAGUES = {
    "liiga": ("Liiga", "hockey", "icehockey_liiga", None, "liiga"),
    "nhl": ("NHL", "hockey", "icehockey_nhl", "hockey/nhl", None),
    "euroleague": ("Euroliiga", "basketball", "basketball_euroleague", None, "E"),
    "korisliiga": ("Korisliiga", "basketball", None, None, "korisliiga"),
    "nba": ("NBA", "basketball", "basketball_nba", "basketball/nba", None),
    "wnba": ("WNBA", "basketball", "basketball_wnba", "basketball/wnba", None),
    "ncaab": ("NCAA-koripallo", "basketball", "basketball_ncaab", "basketball/mens-college-basketball", None),
    "ucl": ("Mestarien liiga", "soccer", "soccer_uefa_champs_league", "soccer/uefa.champions", None),
    "eng": ("Valioliiga", "soccer", "soccer_epl", "soccer/eng.1", None),
    "esp": ("LaLiga", "soccer", "soccer_spain_la_liga", "soccer/esp.1", None),
    "ger": ("Bundesliga", "soccer", "soccer_germany_bundesliga", "soccer/ger.1", None),
    "ita": ("Serie A", "soccer", "soccer_italy_serie_a", "soccer/ita.1", None),
    "fra": ("Ligue 1", "soccer", "soccer_france_ligue_one", "soccer/fra.1", None),
    "ned": ("Eredivisie", "soccer", "soccer_netherlands_eredivisie", "soccer/ned.1", None),
    "por": ("Liga Portugal", "soccer", "soccer_portugal_primeira_liga", "soccer/por.1", None),
    "uel": ("Eurooppa-liiga", "soccer", "soccer_uefa_europa_league", "soccer/uefa.europa", None),
    "fin": ("Veikkausliiga", "soccer", "soccer_finland_veikkausliiga", "soccer/fin.1", None),
    "nfl": ("NFL", "football", "americanfootball_nfl", "football/nfl", None),
    "ncaaf": ("NCAA-jenkkifutis", "football", "americanfootball_ncaaf", "football/college-football", None),
    # UFC: ESPN:n tapahtumat (Odds API varalla listaa ottelut yksitellen).
    "ufc": ("UFC", "mma", "mma_mixed_martial_arts", "mma/ufc", None),
    # ONE ja nyrkkeily (1.5.3, Karli): vain tapahtumat kuten UFC:ssä.
    "one": ("ONE Championship", "mma", None, None, "one"),
    "boxing": ("Nyrkkeily", "mma", None, None, "boxing"),
}

# Joukkueiden nimien yhtenäistys: eri lähteiden nimet -> sisäinen id. Loput hoitaa slug() + vertailu taulukkoon.
ALIASES = {
    # Liiga
    "tappara tampere": "tappara", "tappara": "tappara", "ilves tampere": "ilves", "ilves": "ilves",
    "hifk helsinki": "hifk", "hifk": "hifk", "karpat oulu": "karpat", "oulun karpat": "karpat", "karpat": "karpat",
    "kalpa kuopio": "kalpa", "kalpa": "kalpa", "lukko rauma": "lukko", "rauman lukko": "lukko", "lukko": "lukko",
    "pelicans lahti": "pelicans", "lahti pelicans": "pelicans", "pelicans": "pelicans",
    "jyp jyvaskyla": "jyp", "jyp": "jyp", "kookoo kouvola": "kookoo", "kookoo": "kookoo",
    "saipa lappeenranta": "saipa", "saipa": "saipa", "vaasan sport": "sport", "sport vaasa": "sport", "sport": "sport",
    "assat pori": "assat", "porin assat": "assat", "assat": "assat", "tps turku": "tps", "tps": "tps",
    "hpk hameenlinna": "hpk", "hpk": "hpk", "jukurit mikkeli": "jukurit", "mikkelin jukurit": "jukurit", "jukurit": "jukurit",
    "kiekko espoo": "k-espoo", "k espoo": "k-espoo", "k-espoo": "k-espoo",
    # Euroliiga (sponsorinimet vaihtelevat)
    "anadolu efes istanbul": "anadolu-efes", "anadolu efes": "anadolu-efes", "efes": "anadolu-efes",
    "fenerbahce beko istanbul": "fenerbahce", "fenerbahce beko": "fenerbahce", "fenerbahce": "fenerbahce",
    "olympiacos piraeus": "olympiacos", "olympiacos": "olympiacos", "panathinaikos aktor athens": "panathinaikos",
    "panathinaikos athens": "panathinaikos", "panathinaikos": "panathinaikos", "fc barcelona": "barcelona", "barcelona": "barcelona",
    "real madrid": "real-madrid", "ea7 emporio armani milan": "olimpia-milano", "olimpia milano": "olimpia-milano", "olimpia milan": "olimpia-milano",
    "fc bayern munich": "bayern", "bayern munich": "bayern", "fc bayern munchen": "bayern", "bayern": "bayern",
    "maccabi playtika tel aviv": "maccabi-tel-aviv", "maccabi tel aviv": "maccabi-tel-aviv", "zalgiris kaunas": "zalgiris", "zalgiris": "zalgiris",
    "crvena zvezda meridianbet belgrade": "crvena-zvezda", "crvena zvezda": "crvena-zvezda", "red star belgrade": "crvena-zvezda",
    "partizan mozzart bet belgrade": "partizan", "partizan belgrade": "partizan", "partizan": "partizan",
    "virtus segafredo bologna": "virtus-bologna", "virtus bologna": "virtus-bologna", "ldlc asvel villeurbanne": "asvel", "asvel": "asvel",
    "as monaco": "monaco", "monaco": "monaco", "baskonia vitoria-gasteiz": "baskonia", "baskonia": "baskonia",
    "valencia basket": "valencia", "paris basketball": "paris", "hapoel tel aviv": "hapoel-tel-aviv", "dubai basketball": "dubai",
}

STOP = {"fc", "cf", "afc", "sc", "ac", "hc", "bc", "fk", "sk", "club", "de", "the", "cd", "ud", "sd", "rc", "ss", "as", "kk", "bk", "if", "ik"}


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_name(s):
    s = strip_accents(s or "").lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\- ]", " ", s)).strip()


def slug(s):
    return re.sub(r"-+", "-", norm_name(s).replace(" ", "-")).strip("-") or "unknown"


def tokens(s):
    return {t for t in norm_name(s).replace("-", " ").split() if t not in STOP and len(t) > 2}


class TeamMap:
    """Sarjan joukkueet: taulukon nimet ovat kanonisia; otteluohjelman nimet sovitetaan niihin."""

    def __init__(self):
        self.known = {}  # id -> näyttönimi

    def add(self, name, ext_id=None):
        # Taulukon nimet ovat kanonisia: vain alias tai oma tunniste, ei sumeaa vertailua (Lakers ≠ Clippers).
        tid = ALIASES.get(norm_name(name)) or (slug(ext_id) if ext_id else slug(name))
        self.known.setdefault(tid, name)
        return tid

    def resolve(self, name, add=True):
        n = norm_name(name)
        if n in ALIASES:
            return ALIASES[n]
        s = slug(name)
        if s in self.known:
            return s
        # Paras sanapäällekkäisyys jo tunnettuihin (esim. "Manchester City" ~ "Man City" ei, mutta "Tappara Tampere" ~ "Tappara").
        # Yksiselitteinen paras sanapäällekkäisyys tunnettuihin ("Tappara Tampere" ~ "Tappara"); tasapelissä ei arvata.
        # Toisen nimen erottavien sanojen on sisällyttävä toiseen: yksi yhteinen sana ei riitä (Manchester City ≠ Manchester United).
        tk = tokens(name)
        scored = sorted(((len(tk & td), tid) for tid, td in ((i, tokens(d)) for i, d in self.known.items()) if tk <= td or td <= tk), reverse=True)
        if scored and scored[0][0] >= 1 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1]
        if add:
            self.known.setdefault(s, name)
            return s
        return None


def get_json(url, params=None, pause=PAUSE, busy=5):
    return json.loads(get_text(url, params, pause, busy))


def get_text(url, params=None, pause=PAUSE, busy=5):
    """[busy] = odotus (s), kun lähteen pyyntöraja tuli vastaan (429)."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/calendar;q=0.9, */*;q=0.1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read().decode("utf-8")
            time.sleep(pause)
            return data
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep((busy if e.code == 429 else 5) * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise


def iso(t):
    """Aikaleima ISO-muotoon UTC:ssä (Z)."""
    if not t:
        return None
    t = t.strip()
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$", t):
            t = t[:-1] + ":00Z"
        d = dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def alts(name, *cands):
    """Lyhenteet ja lyhyet nimet kanavahakuun (1.3.1): esim. "MUN", "Man United". Ei tyhjiä eikä koko nimeä."""
    out = []
    for c in cands:
        c = (c or "").strip()
        if c and c.lower() != (name or "").lower() and c not in out:
            out.append(c)
    return out or None


def game(gid, start, home, away, tm, **extra):
    g = {"id": str(gid), "commence_time": iso(start),
         "home_team_id": tm.resolve(home) if home else "", "home_team_name": home or "",
         "away_team_id": tm.resolve(away) if away else "", "away_team_name": away or ""}
    g.update({k: v for k, v in extra.items() if v is not None})
    return g


def standing(rank, tm, name, played, wins, losses, points, goal_diff, ext_id=None, **extra):
    r = {"rank": rank, "team_id": tm.add(name, ext_id), "team_name": name, "played": played, "wins": wins,
         "losses": losses, "points": points, "goal_diff": goal_diff}
    r.update({k: v for k, v in extra.items() if v is not None})
    return r


def num(v, default=None):
    try:
        f = float(v)
        return int(f) if f == int(f) else round(f, 3)
    except (TypeError, ValueError):
        return default


# ---------------- The Odds API ----------------

def odds_schedule(sport_key, tm):
    data = get_json(f"https://api.the-odds-api.com/v4/sports/{sport_key}/events", {"apiKey": ODDS_KEY, "dateFormat": "iso"})
    out = []
    for e in data or []:
        out.append(game(e.get("id"), e.get("commence_time"), e.get("home_team"), e.get("away_team"), tm))
    return out


# ---------------- ESPN ----------------
# ---------------- otteluohjelma ja tulokset (oma haku) ----------------

ESPN_EXTRA = {"basketball/mens-college-basketball": {"groups": "50"}, "football/college-football": {"groups": "80"}}


ESPN_MODE = {}  # polku -> toimiva hakutapa (ESPN hylkää osan muodoista: "Failed to get events endpoint")


def espn_board(path, params):
    return (get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard", params) or {}).get("events") or []


def espn_chunk(path, d, e):
    """Yksi aikaväli; kokeillaan muotoja järjestyksessä ja muistetaan toimiva."""
    extra = ESPN_EXTRA.get(path, {})
    rng = f"{d.strftime('%Y%m%d')}-{(e - dt.timedelta(days=1)).strftime('%Y%m%d')}"
    modes = [ESPN_MODE[path]] if path in ESPN_MODE else ["range-limit", "range", "days"]
    for m in modes:
        try:
            if m == "range-limit":
                evs = espn_board(path, {"dates": rng, "limit": 1000, **extra})
            elif m == "range":
                evs = espn_board(path, {"dates": rng, **extra})
            else:
                evs, x = [], d
                while x < e:
                    evs += espn_board(path, {"dates": x.strftime("%Y%m%d"), **extra})
                    x += dt.timedelta(days=1)
            if path not in ESPN_MODE:
                ESPN_MODE[path] = m
                print(f"  ESPN {path}: hakutapa {m}", flush=True)
            return evs
        except urllib.error.HTTPError as ex:
            if ex.code != 400:
                raise
    return []


def espn_events(path, start, end, step=7):
    """ESPN scoreboard paloissa. Loppuu, kun 6 viikkoa peräkkäin on tyhjää (kausi päättyi)."""
    seen, out, empty, d = set(), [], 0, start
    while d < end:
        e = min(d + dt.timedelta(days=step), end)
        evs = espn_chunk(path, d, e)
        new = [x for x in evs if x.get("id") not in seen]
        seen.update(x.get("id") for x in new)
        out += new
        empty = 0 if new else empty + 1
        if empty >= max(1, 42 // step) and (d - start).days > 30:
            break
        d = e
    return out


def espn_team_schedule(path):
    """Koko kausi joukkueiden otteluohjelmista (ESPN:n scoreboard ei enää hyväksy pitkiä aikavälejä).
    Jalkapallossa tulevat ottelut erikseen (fixture=true). Ottelut yhdistetään id:n mukaan."""
    data = get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/teams", {"limit": 1000})
    ids = [((x.get("team") or {}).get("id")) for sp in (data or {}).get("sports") or [] for lg in sp.get("leagues") or [] for x in lg.get("teams") or []]
    ids = [i for i in ids if i]
    seen, out = set(), []
    for tid in ids:
        for extra in ([{}, {"fixture": "true"}] if path.startswith("soccer/") else [{}]):
            try:
                evs = (get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/teams/{tid}/schedule", extra) or {}).get("events") or []
            except urllib.error.HTTPError:
                continue
            for x in evs:
                if x.get("id") not in seen:
                    seen.add(x.get("id"))
                    out.append(x)
    return out


def score_of(c):
    sc = c.get("score")
    if isinstance(sc, dict):
        sc = sc.get("value") if sc.get("value") is not None else sc.get("displayValue")
    return num(sc)


def espn_status(e):
    st = (e.get("status") or ((e.get("competitions") or [{}])[0].get("status")) or {}).get("type") or {}
    name = (st.get("name") or "").upper()
    if "POSTPONED" in name or "CANCEL" in name or "SUSPENDED" in name:
        return "postponed"
    if st.get("completed") or st.get("state") == "post":
        return "final"
    return "scheduled"  # myös käynnissä oleva: keskeneräistä tulosta ei tallenneta


STAGE_RX = re.compile(r"round-of|quarter|semi|final|playoff|knockout", re.I)


def espn_stage(e, comp):
    """Pudotuspelivaihe (1.2.3: kaavio, kun se on luotu): kauden tyyppi 3 tai vaiheen nimi."""
    season = e.get("season") or {}
    slug = season.get("slug") or ""
    if season.get("type") != 3 and not STAGE_RX.search(slug):
        return None
    notes = comp.get("notes") or []
    head = (notes[0].get("headline") if notes else "") or slug.replace("-", " ").title() or "Pudotuspelit"
    return re.sub(r"\s*[-–]\s*Game\s*\d+.*$", "", head).strip() or "Pudotuspelit"


def venue_text(v):
    if not v:
        return None
    name = v.get("fullName") or v.get("name")
    city = (v.get("address") or {}).get("city")
    return f"{name}, {city}" if name and city and city not in name else name


def espn_games(events, tm, event_sport):
    """(ohjelma, päättyneet) ESPN-tapahtumista."""
    upcoming, results = [], []
    for e in events:
        comps = e.get("competitions") or []
        status = espn_status(e)
        if event_sport:
            last = comps[-1] if comps else {}
            winner = None
            if status == "final":
                for c in last.get("competitors") or []:
                    if c.get("order") == 1 or c.get("winner"):
                        winner = (c.get("athlete") or {}).get("displayName")
                        break
            g = {"id": str(e.get("id")), "commence_time": iso(e.get("date")), "home_team_id": slug(e.get("name", "")),
                 "home_team_name": e.get("name", ""), "away_team_id": "", "away_team_name": "", "status": status}
            vt = venue_text(last.get("venue"))
            if vt:
                g["venue"] = vt
            if winner:
                g["winner"] = winner
            (results if status == "final" else upcoming).append(g)
            continue
        comp = comps[0] if comps else {}
        home = away = None
        for c in comp.get("competitors") or []:
            if c.get("homeAway") == "home":
                home = c
            else:
                away = c
        if not home or not away:
            continue
        ht, at = home.get("team") or {}, away.get("team") or {}
        hn = ht.get("displayName", "")
        an = at.get("displayName", "")
        ha = alts(hn, ht.get("shortDisplayName"), ht.get("abbreviation"))
        aa = alts(an, at.get("shortDisplayName"), at.get("abbreviation"))
        vt = venue_text(comp.get("venue"))
        stage = espn_stage(e, comp)
        if status == "final":
            results.append(game(e.get("id"), e.get("date"), hn, an, tm, home_score=score_of(home),
                                away_score=score_of(away), venue=vt, status="final", stage=stage, home_alt=ha, away_alt=aa))
        else:
            upcoming.append(game(e.get("id"), e.get("date"), hn, an, tm, venue=vt, status=status, stage=stage, home_alt=ha, away_alt=aa))
    return upcoming, results


def euroleague_games(comp, tm):
    today = now_utc().date()
    season = f"{comp}{today.year if today.month >= 8 else today.year - 1}"
    data = (get_json(f"https://api-live.euroleague.net/v2/competitions/{comp}/seasons/{season}/games") or {}).get("data") or []
    upcoming, results = [], []
    for g in data:
        start = iso(g.get("utcDate")) or iso(g.get("date"))
        if not start:
            continue
        hc = (g.get("local") or {}).get("club") or {}
        ac = (g.get("road") or {}).get("club") or {}
        hn, an = hc.get("name", ""), ac.get("name", "")
        ha = alts(hn, hc.get("abbreviatedName"), hc.get("tvCode"))
        aa = alts(an, ac.get("abbreviatedName"), ac.get("tvCode"))
        venue = (g.get("venue") or {}).get("name")
        ph = g.get("phaseType") or {}
        stage = (ph.get("name") or ph.get("code")) if ph.get("code") not in (None, "", "RS") else None
        if g.get("played"):
            results.append(game(g.get("gameCode") or g.get("id"), start, hn, an, tm, home_score=num((g.get("local") or {}).get("score")),
                                away_score=num((g.get("road") or {}).get("score")), venue=venue, status="final", round=g.get("round"), stage=stage, home_alt=ha, away_alt=aa))
        else:
            upcoming.append(game(g.get("gameCode") or g.get("id"), start, hn, an, tm, venue=venue, status="scheduled", round=g.get("round"), stage=stage,
                                 home_alt=ha, away_alt=aa))
    return upcoming, results


def liiga_games(tm):
    today = now_utc().date()
    season = today.year + 1 if today.month >= 7 else today.year
    upcoming, results = [], []
    for tour in ("runkosarja", "playoffs"):
        try:
            games = get_json("https://liiga.fi/api/v2/games", {"season": season, "tournament": tour})
        except Exception:  # noqa: BLE001  (pudotuspelejä ei vielä ole)
            continue
        for g in games or []:
            start = iso(g.get("start"))
            if not start:
                continue
            h, a = g.get("homeTeam") or {}, g.get("awayTeam") or {}
            hn, an = h.get("teamName") or "", a.get("teamName") or ""
            venue = g.get("venue") or g.get("arena") or (g.get("homeTeam") or {}).get("arena")
            venue = venue.get("name") if isinstance(venue, dict) else venue
            stage = None
            if tour == "playoffs":
                ph = g.get("playoffPhase") or g.get("serie") or g.get("phase")
                stage = {1: "Puolivälierät", 2: "Välierät", 3: "Finaalit"}.get(ph, str(ph)) if isinstance(ph, int) else (ph or "Pudotuspelit")
            if g.get("ended"):
                results.append(game(g.get("id"), start, hn, an, tm, home_score=num(h.get("goals")), away_score=num(a.get("goals")),
                                    venue=venue, status="final", stage=stage))
            else:
                upcoming.append(game(g.get("id"), start, hn, an, tm, venue=venue, status="scheduled", stage=stage))
    return upcoming, results



def espn_standings(path, sport, tm):
    data = get_json(f"https://site.api.espn.com/apis/v2/sports/{path}/standings")
    groups = []

    def walk(o):
        for ch in o.get("children") or []:
            s = ch.get("standings") or {}
            if s.get("entries"):
                groups.append((ch.get("name", ""), s))
            else:
                walk(ch)
    walk(data or {})
    if not groups and (data or {}).get("standings", {}).get("entries"):
        groups.append((data.get("name", ""), data["standings"]))
    rows = []
    for gname, s in groups:
        part = []
        for e in s.get("entries", []):
            t = e.get("team") or e.get("athlete") or {}
            stats = {x.get("name"): x for x in e.get("stats") or []}
            v = lambda n: num((stats.get(n) or {}).get("value"))
            name = t.get("displayName") or t.get("name") or ""
            played = v("gamesPlayed")
            wins, losses = v("wins"), v("losses")
            if sport == "racing":
                pts, gd = v("championshipPts") or v("points"), None
            elif sport == "soccer":
                pts, gd = v("points"), v("pointDifferential")
            else:
                # Maali-/piste-ero: tehdyt miinus päästetyt (ESPN:n "differential" on joissain lajeissa ottelua kohden).
                pf, pa = v("pointsFor"), v("pointsAgainst")
                gd = (pf - pa) if pf is not None and pa is not None else v("pointDifferential")
                pts = v("points") if sport == "hockey" else None
            if played is None and wins is not None and losses is not None:
                played = wins + losses + (v("ties") or 0) + (v("otLosses") or 0)
            rank = v("rank") if sport in ("soccer", "racing") else v("playoffSeed")
            part.append((rank, standing(0, tm, name, played, wins, losses, pts, gd, ext_id=None,
                                         ties=v("ties"), ot_losses=v("otLosses"), win_pct=v("winPercent"), games_behind=v("gamesBehind"),
                                         group=gname or None)))
        if part and all(r is not None for r, _ in part):
            part.sort(key=lambda x: x[0])
        for i, (_, r) in enumerate(part):
            r["rank"] = i + 1
            rows.append(r)
    return rows


# ---------------- Euroliiga / Eurocup ----------------

def euroleague(comp, tm):
    today = now_utc().date()
    season = f"{comp}{today.year if today.month >= 8 else today.year - 1}"
    base = "https://api-live.euroleague.net"
    games = get_json(f"{base}/v2/competitions/{comp}/seasons/{season}/games")
    data = (games or {}).get("data") or []
    # Taulukko ensin: sen nimet ovat kanoniset.
    last_round = max([g.get("round") or 0 for g in data if g.get("played") and (g.get("phaseType") or {}).get("code", "RS") == "RS"] or [0])
    standings = []
    for r in range(last_round, max(0, last_round - 2), -1):
        try:
            st = get_json(f"{base}/v3/competitions/{comp}/seasons/{season}/rounds/{r}/basicstandings")
        except Exception:
            continue
        teams = (st or {}).get("teams") or []
        if not teams:
            continue
        for i, t in enumerate(sorted(teams, key=lambda x: x.get("position") or 99)):
            c = t.get("club") or {}
            w, l = num(t.get("gamesWon"), 0), num(t.get("gamesLost"), 0)
            pf, pa = num(t.get("pointsFor"), 0), num(t.get("pointsAgainst"), 0)
            grp = (t.get("group") or {}).get("name") if isinstance(t.get("group"), dict) else t.get("groupName")
            standings.append(standing(t.get("position") or i + 1, tm, c.get("name", ""), num(t.get("gamesPlayed"), w + l), w, l, None, pf - pa,
                                      ext_id=None, win_pct=round(w / (w + l), 3) if w + l else None, group=grp or None))
        break
    return standings


# ---------------- Korisliiga (basket.fi:n tilastopalvelu) ----------------
# Sama rajapinta, jota basket.fi:n omat tilastosivut käyttävät (Sportradar-data). Kausi valitaan AINA päivämäärästä:
# kausi, jonka start_date <= tänään <= end_date (esim. 2026-07-01 – 2027-06-30 = 2026–27).
KL_BASE = "https://basket.fi/wp-json/basket/v1/pena-api/api/v1/competitions/f874dc00-e92f-5090-beb3-e47826cda185"
_KL_SEASON = {}


def korisliiga_season():
    if "id" not in _KL_SEASON:
        today = now_utc().date().isoformat()
        seasons = [x for x in (get_json(f"{KL_BASE}/seasons") or {}).get("seasons") or [] if not x.get("deleted_at")]
        cur = [x for x in seasons if (x.get("start_date") or "9") <= today <= (x.get("end_date") or "0")]
        if not cur:  # kausien välissä: viimeisin alkanut
            cur = sorted([x for x in seasons if (x.get("start_date") or "9") <= today], key=lambda x: x["start_date"], reverse=True)[:1]
        if not cur:
            raise RuntimeError("Korisliigan kautta ei löytynyt")
        _KL_SEASON["id"], _KL_SEASON["name"] = cur[0]["season_public_id"], cur[0].get("season_name")
        print(f"    Korisliiga: kausi {_KL_SEASON['name']}", flush=True)
    return _KL_SEASON["id"]


def korisliiga(tm):
    rows = (get_json(f"{KL_BASE}/seasons/{korisliiga_season()}/standings") or {}).get("standings") or []
    # Vain ensimmäinen vaihe (runkosarja), jos niitä on useita.
    first = min([r.get("group_sort_order") or 0 for r in rows] or [0])
    standings = []
    for i, t in enumerate(sorted([r for r in rows if (r.get("group_sort_order") or 0) == first], key=lambda x: x.get("position") or 99)):
        w, l = num(t.get("wins"), 0), num(t.get("losses"), 0)
        gs, gl = num(t.get("goals_scored")), num(t.get("goals_lost"))
        standings.append(standing(t.get("position") or i + 1, tm, t.get("team_name_fi") or t.get("team_name_en") or "", num(t.get("games"), w + l),
                                  w, l, num(t.get("points")), gs - gl if gs is not None and gl is not None else None,
                                  win_pct=num(t.get("win_percentage"))))
    return standings


def korisliiga_games(tm):
    data = (get_json(f"{KL_BASE}/seasons/{korisliiga_season()}/games") or {}).get("games") or []
    upcoming, results = [], []
    for g in data:
        start = iso(g.get("time"))
        if not start or g.get("deleted_at"):
            continue
        hn, an = g.get("team_a_name_fi") or g.get("team_a_name_en") or "", g.get("team_b_name_fi") or g.get("team_b_name_en") or ""
        venue = g.get("arena_name_fi") or g.get("arena_name_en")
        stage = None if g.get("phase") in (None, "", "regular") else (g.get("group_name_fi") or g.get("group_pool_name_fi") or "Pudotuspelit")
        if g.get("status") == "CONFIRMED" and g.get("score_a") is not None:
            results.append(game(g.get("game_public_id"), start, hn, an, tm, home_score=num(g.get("score_a")), away_score=num(g.get("score_b")),
                                venue=venue, status="final", stage=stage))
        else:
            upcoming.append(game(g.get("game_public_id"), start, hn, an, tm, venue=venue, status="scheduled", stage=stage))
    return upcoming, results


def korisliiga_leaders(tm):
    """Korisliigan pörssit: pisteet, syötöt ja levypallot ottelua kohden. Vain tilastoihin kelpuutetut pelaajat
    (qualified_points/_ass/_rt: basket.fi:n oma raja), ettei 1–3 ottelun pelaaja nouse kärkeen."""
    players = (get_json(f"{KL_BASE}/seasons/{korisliiga_season()}/statistics/players") or {}).get("players") or []
    items = {"points": [], "assists": [], "rebounds": []}
    for p in players:
        n = " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
        t = p.get("team_name_fi") or p.get("team_name_en") or ""
        for key, k in (("points", "avg_points"), ("assists", "avg_ass"), ("rebounds", "avg_rt")):
            v = num(p.get(k))
            if n and v is not None and p.get("qualified_" + k[4:]) is not False:
                items[key].append((n, t, v, f"{v:.1f}"))
    return [r for r in (leader_list(k, items[k], tm) for k in ("points", "assists", "rebounds")) if r]


# ---------------- Liiga ----------------

def liiga(tm):
    today = now_utc().date()
    season = today.year + 1 if today.month >= 7 else today.year  # liiga.fi: kauden PÄÄTTYMISvuosi
    st = get_json("https://liiga.fi/api/v2/standings/", {"season": season})
    standings = []
    rows = (st or {}).get("season") or []
    for i, t in enumerate(sorted(rows, key=lambda x: x.get("ranking") or 99)):
        name = t.get("teamName") or t.get("name") or ""
        ext = (t.get("teamId") or "").split(":")[-1] or None
        w = num(t.get("wins"), 0) + num(t.get("overtimeWins"), 0)
        l = num(t.get("losses"), 0) + num(t.get("overtimeLosses"), 0)
        gd = None
        if t.get("goals") is not None and t.get("goalsAgainst") is not None:
            gd = num(t.get("goals"), 0) - num(t.get("goalsAgainst"), 0)
        standings.append(standing(t.get("ranking") or i + 1, tm, name, num(t.get("games")), w, l, num(t.get("points")), gd, ext_id=ext,
                                  ot_wins=num(t.get("overtimeWins")), ot_losses=num(t.get("overtimeLosses"))))
    return standings



# ---------------- pörssit (1.2.4) ----------------
# Haetaan jokaisessa ajossa (klo 1 ja 13) sarjataulukon kanssa. TOP 5 joka kategoriaan.
LEADER_CATS = {"hockey": ["points", "goals", "assists"], "basketball": ["points", "assists", "rebounds"], "soccer": ["points", "goals", "assists"]}
LEADER_TITLES = {"points": "Pistepörssi", "goals": "Maalipörssi", "assists": "Syöttöpörssi", "rebounds": "Levypallopörssi",
                 "steals": "Riistot", "blocks": "Torjunnat", "plusminus": "Plus/miinus", "savepct": "Torjunta-%",
                 "passing": "Heitot, jaardit", "rushing": "Juoksut, jaardit", "receiving": "Kopit, jaardit",
                 "touchdowns": "Touchdownit", "sacks": "Säkitykset"}
LEADER_IDS = {"liiga", "nhl", "nba", "wnba", "nfl", "ncaaf", "euroleague", "korisliiga"}  # + kaikki jalkapallosarjat
TOP = 5
PROBE = os.environ.get("SPORTS_PROBE") == "1"


def probe(label, data):
    if PROBE:
        print(f"  [probe] {label}: {json.dumps(data, ensure_ascii=False)[:900]}", flush=True)


def leader_list(key, items, tm):
    """items: (nimi, joukkue, arvo, näyttöarvo) -> TOP 5."""
    rows = []
    for i, (n, t, v, d) in enumerate(sorted([x for x in items if x[2] is not None], key=lambda x: -x[2])[:TOP]):
        r = {"rank": i + 1, "name": n, "value": d}
        if t:
            r["team_name"] = t
            r["team_id"] = tm.resolve(t, add=False) or ""
        rows.append(r)
    return {"key": key, "title": LEADER_TITLES[key], "rows": rows} if rows else None


_REF = {}


def ref_json(ref):
    url = ref.get("$ref") if isinstance(ref, dict) else ref
    if not url:
        return {}
    url = url.replace("http://", "https://")
    if url not in _REF:
        try:
            _REF[url] = get_json(url) or {}
        except Exception:  # noqa: BLE001
            _REF[url] = {}
    return _REF[url]


def disp(o):
    return (o or {}).get("displayName") or (o or {}).get("fullName") or (o or {}).get("name") or ""


ATH_RX = re.compile(r"/athletes/(\d+)")
CAT_NAMES = {
    "points": ["pointsPerGame", "avgPoints", "points", "pointsLeaders", "totalPoints"],
    "goals": ["goals", "goalsLeaders", "totalGoals"],
    "assists": ["assistsPerGame", "avgAssists", "assists", "assistsLeaders", "goalAssists"],
    "rebounds": ["reboundsPerGame", "avgRebounds", "rebounds", "totalRebounds"],
}


CAT_ABBR = {"points": ["PTS", "P"], "goals": ["G"], "assists": ["A", "AST", "APG"], "rebounds": ["REB", "RPG"]}
CAT_WORD = {"points": "point", "goals": "goal", "assists": "assist", "rebounds": "rebound"}


def pick_cat(cats, key):
    by = {(c.get("name") or ""): c for c in cats}
    for n in CAT_NAMES[key]:
        if n in by:
            return by[n]
    for c in cats:
        if (c.get("abbreviation") or "") in CAT_ABBR[key]:
            return c
    for c in cats:
        d = (c.get("displayName") or "").lower()
        if CAT_WORD[key] in d and "per" not in d.replace("per game", "") and "against" not in d:
            return c
    return None


def espn_leaders_raw(path, limit):
    """ESPN:n pörssit (core API). Palauttaa kategoriat tai []."""
    sport, league = path.split("/", 1)
    core = f"https://sports.core.api.espn.com/v2/sports/{sport}/leagues/{league}"
    urls = []  # Huom: kauden ilmainen /leaders antaa kaikkien aikojen tilastot, joten vain kausikohtaiset.
    try:
        season = ((get_json(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard") or {}).get("leagues") or [{}])[0].get("season") or {}
        y, t = season.get("year"), (season.get("type") or {}).get("type") if isinstance(season.get("type"), dict) else season.get("type")
        if y:
            for tt in [t, 2, 1]:
                if tt:
                    urls.append(f"{core}/seasons/{y}/types/{tt}/leaders")
    except Exception as e:  # noqa: BLE001
        probe(f"{path} season", str(e))
    for u in dict.fromkeys(urls):
        try:
            j = get_json(u, {"limit": limit})
        except Exception as e:  # noqa: BLE001
            probe(u, str(e))
            continue
        cats = (j or {}).get("categories") or []
        probe(u, [(c.get("name"), c.get("displayName"), c.get("abbreviation")) for c in cats])
        if cats:
            return cats
    return []


def espn_entry(e):
    """(urheilija-id, nimi-lähde, joukkue-lähde, arvo, näyttöarvo)"""
    a = e.get("athlete") or {}
    aid = str(a.get("id") or "") or (ATH_RX.search(a.get("$ref") or "") or [None, ""])[1]
    return aid, a, e.get("team") or a.get("team"), num(e.get("value")), e.get("displayValue") or str(e.get("value") or "")


def espn_named(a, team):
    if "$ref" in (a or {}) and not disp(a):
        a = ref_json(a)
    t = team
    if isinstance(t, dict) and "$ref" in t and not disp(t):
        t = ref_json(t)
    if not t and isinstance(a, dict) and a.get("team"):
        t = ref_json(a["team"]) if "$ref" in a["team"] else a["team"]
    return disp(a), disp(t) if isinstance(t, dict) else ""


def short_val(d):
    # Jalkapallon displayValue voi olla "Matches: 15, Goals: 12": vain luku.
    m = re.findall(r"[\d.,]+", d or "")
    return m[-1] if m and ":" in (d or "") else d


# ESPN:n verkkosivun pörssit: kaikki kategoriat nimineen ja joukkueineen yhdellä haulla (jalkapallolla tätä ei ole).
SITE_CATS = {
    "hockey": [("points", "points"), ("goals", "goals"), ("assists", "assists"), ("plusminus", "plusMinus"), ("savepct", "savePct")],
    "basketball": [("points", "pointsPerGame"), ("assists", "assistsPerGame"), ("rebounds", "reboundsPerGame"),
                   ("steals", "stealsPerGame"), ("blocks", "blocksPerGame")],
    "football": [("passing", "passingYards"), ("rushing", "rushingYards"), ("receiving", "receivingYards"),
                 ("touchdowns", "totalTouchdowns"), ("sacks", "sacks")],
}


def espn_site_leaders(path, sport, tm):
    try:
        j = get_json(f"https://site.api.espn.com/apis/site/v3/sports/{path}/leaders", {"limit": TOP}) or {}
    except Exception as e:  # noqa: BLE001
        probe(f"{path} site leaders", str(e))
        return []
    by = {c.get("name"): c for c in (j.get("leaders") or {}).get("categories") or []}
    out = []
    for key, name in SITE_CATS[sport]:
        items = []
        for e in (by.get(name) or {}).get("leaders") or []:
            _, a, t, v, d = espn_entry(e)
            if disp(a):
                items.append((disp(a), disp(t), v, d))
        r = leader_list(key, items, tm)
        if r:
            out.append(r)
    return out


def espn_leaders(path, sport, tm):
    out = espn_site_leaders(path, sport, tm) if sport in SITE_CATS else []
    if out or sport not in LEADER_CATS:
        return out
    cats = espn_leaders_raw(path, 100 if sport == "soccer" else TOP)
    if not cats:
        return out
    for key in LEADER_CATS[sport]:
        c = pick_cat(cats, key)
        if c is None and not (sport == "soccer" and key == "points"):
            continue
        if sport == "soccer" and key == "points":
            # Jalkapallon pisteet = maalit + syötöt (yhdistetään molemmista listoista urheilijan id:llä).
            tot, src = {}, {}
            for k in ("goals", "assists"):
                cc = pick_cat(cats, k)
                for e in (cc or {}).get("leaders") or []:
                    aid, a, t, v, _ = espn_entry(e)
                    if aid and v is not None:
                        tot[aid] = tot.get(aid, 0) + v
                        src.setdefault(aid, (a, t))
            items = []
            for aid, v in sorted(tot.items(), key=lambda x: -x[1])[:TOP]:
                n, tn = espn_named(*src[aid])
                items.append((n, tn, v, str(int(v)) if float(v).is_integer() else str(v)))
            r = leader_list(key, items, tm)
        else:
            items = []
            for e in ((c or {}).get("leaders") or [])[:TOP]:
                aid, a, t, v, d = espn_entry(e)
                n, tn = espn_named(a, t)
                items.append((n, tn, v, short_val(d)))
            r = leader_list(key, items, tm)
        if r:
            out.append(r)
    return out


def liiga_leaders(tm):
    today = now_utc().date()
    season = today.year + 1 if today.month >= 7 else today.year
    urls = [f"https://liiga.fi/api/v2/players/stats/summed/{season}/{season}/runkosarja/false?dataType=basicStats",
            f"https://liiga.fi/api/v2/players/stats/summed/{season}/{season}/runkosarja/true?dataType=basicStats",
            f"https://liiga.fi/api/v2/players/stats/{season}/runkosarja"]
    players = []
    for u in urls:
        try:
            j = get_json(u)
        except Exception as e:  # noqa: BLE001
            probe(u, str(e))
            continue
        probe(u, j if not isinstance(j, list) else j[:2])
        if isinstance(j, dict):
            j = next((v for v in j.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [])
        if isinstance(j, list) and j:
            players = j
            break
    items = {"points": [], "goals": [], "assists": []}
    for p in players:
        n = p.get("fullName") or " ".join(x for x in (p.get("firstName"), p.get("lastName")) if x) or p.get("name") or ""
        tt = p.get("team")
        t = p.get("teamName") or p.get("teamShortName") or (tt.get("name") if isinstance(tt, dict) else tt) or ""
        g, a = num(p.get("goals")), num(p.get("assists"))
        pts = num(p.get("points"))
        if pts is None and g is not None:
            pts = g + (a or 0)
        if n:
            items["points"].append((n.title() if n.isupper() else n, t, pts, str(pts)))
            items["goals"].append((n.title() if n.isupper() else n, t, g, str(g)))
            items["assists"].append((n.title() if n.isupper() else n, t, a, str(a)))
    return [r for r in (leader_list(k, items[k], tm) for k in ("points", "goals", "assists")) if r]


def euroleague_leaders(comp, tm):
    """Euroliigan pörssit (1.2.6): pisteet, syötöt ja levypallot ottelua kohden, TOP 5."""
    today = now_utc().date()
    season = f"{comp}{today.year if today.month >= 8 else today.year - 1}"
    base = "https://api-live.euroleague.net"
    urls = [f"{base}/v3/competitions/{comp}/statistics/players/traditional?seasonMode=Single&seasonCode={season}&statisticMode=perGame"
            f"&statisticSortMode=perGame&limit=500&sortDirection=descending&phaseTypeCode=RS",
            f"{base}/v3/competitions/{comp}/statistics/players/traditional?seasonMode=Single&seasonCode={season}&statisticMode=perGame&limit=500"]
    players = []
    for u in urls:
        try:
            j = get_json(u)
        except Exception as e:  # noqa: BLE001
            probe(u, str(e))
            continue
        probe(u, j if not isinstance(j, dict) else {k: (v[:1] if isinstance(v, list) else v) for k, v in j.items()})
        lst = j if isinstance(j, list) else next((v for v in (j or {}).values() if isinstance(v, list) and v and isinstance(v[0], dict)), [])
        if lst:
            players = lst
            break

    def pick(p, *keys):
        for k in keys:
            if p.get(k) is not None:
                return num(p.get(k))
        return None
    items = {"points": [], "assists": [], "rebounds": []}
    for p in players:
        pl = p.get("player") or {}
        n = pl.get("name") or p.get("playerName") or ""
        if "," in n:  # "DOE, JOHN" -> "John Doe"
            last, first = [x.strip() for x in n.split(",", 1)]
            n = f"{first} {last}"
        n = n.title() if n.isupper() else n
        team = pl.get("team") or pl.get("club") or p.get("team") or p.get("club") or {}
        t = team.get("name") if isinstance(team, dict) else str(team or "")
        for key, ks in (("points", ("pointsScored", "points", "pts")), ("assists", ("assists", "ast")),
                        ("rebounds", ("totalRebounds", "rebounds", "reb"))):
            v = pick(p, *ks)
            if n and v is not None:
                items[key].append((n, t, v, f"{v:.1f}"))
    return [r for r in (leader_list(k, items[k], tm) for k in ("points", "assists", "rebounds")) if r]


# ---------------- ONE ja nyrkkeily ----------------
# Kenttä "find" kertoo sovellukselle, millä ohjelma tunnistetaan TV-oppaasta: lista vaihtoehtoja, joista yhden kaikkien
# ilmausten on oltava tekstissä. Isolla alkava sana vaaditaan isolla myös tekstissä ("ONE Championship", ei "one championship").

def fight_event(eid, name, start, find, **extra):
    g = {"id": eid, "commence_time": start, "home_team_id": slug(name), "home_team_name": name,
         "away_team_id": "", "away_team_name": "", "status": "scheduled", "find": find}
    g.update({k: v for k, v in extra.items() if v})
    return g


ONE_ICS = "https://calendar.onefc.com/ONE-Championship-events.ics"


def ics_events(text):
    """Kalenterin tapahtumat: [{kenttä: arvo}]. Jatkorivit alkavat välilyönnillä tai sarkaimella."""
    out, cur = [], None
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur is not None:
                out.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            val = re.sub(r"\\([,;\\])", r"\1", re.sub(r"\\[nN]", "\n", val)).strip()
            cur.setdefault(key.split(";")[0].upper(), val)
    return out


def one_find(name):
    find = [[x] for x in ("ONE Friday Fights", "ONE Fight Night", "ONE Samurai") if x.lower() in name.lower()]
    m = re.search(r"Inner Circle (\d+)", name, re.I)
    if m:
        find.append([f"Inner Circle {m.group(1)}"])
    return (find or [[" ".join(re.findall(r"\w+", name))]]) + [["ONE Championship"]]


def one_games(text=None):
    text = text if text is not None else get_text(ONE_ICS)
    if "BEGIN:VCALENDAR" not in text:
        raise ValueError("ONE: vastaus ei ole kalenteri")
    out = []
    for e in ics_events(text):
        # Ajat ovat UTC:tä; sekunnit ovat kalenterin sisäistä kohinaa (11:30:34).
        m = re.match(r"^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)\d\dZ$", e.get("DTSTART", ""))
        name = re.sub(r"\s+", " ", e.get("SUMMARY", "")).strip()
        if not m or not name:
            continue
        y, mo, d, h, mi = m.groups()
        # Oma tunniste nimestä ja päivästä, jotta siirretty kellonaika päivittää saman tapahtuman.
        out.append(fight_event(f"one-{y}{mo}{d}-{slug(name)}", name, f"{y}-{mo}-{d}T{h}:{mi}:00Z", one_find(name),
                               venue=re.sub(r"\s+", " ", e.get("LOCATION", "")).strip(),
                               status="postponed" if e.get("STATUS", "").upper() == "CANCELLED" else None))
    if not out:
        raise ValueError("ONE: kalenterissa ei ole tapahtumia")
    return out


TSDB = "https://www.thesportsdb.com/api/v1/json/123/eventsday.php"  # julkinen ilmainen avain, 30 pyyntöä/min, 3 ottelua/pv
BOXING_DAYS = 100
SUFFIX = {"jr", "sr", "ii", "iii", "iv"}


def surname(s):
    w = [x for x in re.findall(r"[\w'’-]+", s) if x.lower() not in SUFFIX]
    return w[-1] if w else s.strip()


def boxing_winner(text, names):
    """Voittaja TheSportsDB:n vapaasta tulostekstistä; None, jos se ei ole yksiselitteinen."""
    t = norm_name(text)
    hits = []
    for n in names:
        s = re.escape(norm_name(surname(n)))
        m = re.search(rf"\b{s}\b((?:(?!\b(?:was|were|got|lost|loses|not)\b).){{0,40}}?)\b(?:(?:won|wins|retained|retains|defended|defends)|(?:knocked out|knocks out|edged|outscored|defeated|defeats|beat|beats|def|stopped|stops|outpointed|outpoints)(?! by))\b", t)
        if m and not any(norm_name(surname(o)) in m.group(1).split() for o in names if o != n):
            hits.append(n)
    return hits[0] if len(hits) == 1 else None


def boxing_games(events):
    """(ohjelma, päättyneet) TheSportsDB:n tapahtumista."""
    upcoming, results = [], []
    for e in events:
        name, day = (e.get("strEvent") or "").strip(), e.get("dateEvent") or ""
        if not name or not re.match(r"^\d{4}-\d\d-\d\d$", day):
            continue
        # Kellonaika tulee lähteeseen usein vasta lähempänä: 00:00 tarkoittaa, ettei sitä tiedetä (tbc).
        at = iso(e.get("strTimestamp"))
        tbc = not at or (e.get("strTime") or "00:00:00")[:5] == "00:00"
        pair = re.split(r"\s+vs?\.?\s+", name, maxsplit=1, flags=re.I)
        find = [[surname(x).lower() for x in pair]] if len(pair) == 2 else [[" ".join(re.findall(r"\w+", name))]]
        winner = boxing_winner(e.get("strResult") or "", pair) if len(pair) == 2 else None
        done = bool(winner) or (e.get("strStatus") or "").upper() in ("FT", "AOT", "MATCH FINISHED", "FINISHED")
        off = (e.get("strPostponed") or "").lower() == "yes" or (e.get("strStatus") or "").upper() in ("CANC", "PST", "CANCELLED", "POSTPONED")
        g = fight_event(f"box-{e.get('idEvent')}", name, f"{day}T20:00:00Z" if tbc else at, find, tbc=tbc, winner=winner,
                        venue=", ".join(x for x in ((e.get("strVenue") or "").strip(), (e.get("strCity") or "").split(",")[0].strip()) if x),
                        status="postponed" if off else "final" if done else None)
        (results if g["status"] == "final" else upcoming).append(g)
    return upcoming, results


def boxing_events(start, days):
    out = []
    for i in range(days):
        d = (start + dt.timedelta(days=i)).strftime("%Y-%m-%d")
        out += get_json(TSDB, {"d": d, "l": "4445"}, pause=2.5, busy=60).get("events") or []
    return out


# ---------------- kokoaminen ----------------

def ts(g):
    return g.get("commence_time") or ""


def build_league(lid, prev, full):
    name, sport, odds_key, espn, special = LEAGUES[lid]
    tm = TeamMap()
    prev = prev or {}
    standings, sources, errors = [], [], []
    event_sport = sport in ("mma", "racing")
    now = now_utc()
    now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1) Sarjataulukko ensin: sen nimet ovat kanoniset joukkueiden id:ille.
    try:
        if special == "liiga":
            standings = liiga(tm); sources.append("liiga.fi")
        elif special in ("E", "U"):
            standings = euroleague(special, tm); sources.append("euroleague")
        elif special == "korisliiga":
            standings = korisliiga(tm); sources.append("basket.fi")
        elif espn and not event_sport:
            standings = espn_standings(espn, sport, tm); sources.append("espn")
    except Exception as e:  # noqa: BLE001
        errors.append(f"standings: {e}")
    if not standings:
        # Taulukkoa ei saatu: edellisen taulukon nimet pitävät joukkueiden tunnisteet samoina.
        for r in prev.get("standings") or []:
            if r.get("team_id") and r.get("team_name"):
                tm.known.setdefault(r["team_id"], r["team_name"])

    # 2) Otteluohjelma ja paikat haetaan koko kaudeksi kerran viikossa (full). Muissa ajoissa (klo 1 ja 13) haetaan
    #    VAIN niiden otteluiden tulokset, jotka ovat alkaneet eikä niillä vielä ole tulosta (mahdollisimman kevyt).
    prev_sched = prev.get("schedule") or []
    prev_done = {g.get("id") for g in prev.get("results") or []}
    pending = [g for g in prev_sched if g.get("id") not in prev_done and ts(g) <= now_s
               and ts(g) >= (now - dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")]
    upcoming, results, own_ok, replace = None, [], False, False
    try:
        if special in ("liiga", "E", "U", "korisliiga"):
            if full or pending or not prev_sched:
                upcoming, results = liiga_games(tm) if special == "liiga" else korisliiga_games(tm) if special == "korisliiga" \
                    else euroleague_games(special, tm)
                own_ok = True; sources.append({"liiga": "liiga.fi-games", "korisliiga": "basket.fi-games"}.get(special, "euroleague-games"))
        elif special == "one":
            # Yksi pieni tiedosto: haetaan joka ajossa kokonaan, jotta siirrot ja perumiset näkyvät heti.
            upcoming = one_games(); own_ok = replace = True; sources.append("onefc-kalenteri")
        elif special == "boxing":
            # Koko ohjelma viikoittain; muulloin lähipäivät (kellonajat, siirrot ja tulokset).
            wide = full or not prev_sched
            upcoming, results = boxing_games(boxing_events(now - dt.timedelta(days=3), 3 + BOXING_DAYS if wide else 7))
            own_ok = True; sources.append("thesportsdb" + ("-full" if wide else ""))
        elif espn:
            many = espn.startswith(("basketball/mens-college", "football/college"))
            day0 = (now - dt.timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
            if full or not prev_sched:
                if event_sport:
                    events = espn_events(espn, day0, day0 + dt.timedelta(days=FULL_DAYS))
                elif many:
                    # NCAA: satoja joukkueita, joten vain kaksi viikkoa eteenpäin päivä kerrallaan.
                    events = espn_events(espn, day0, day0 + dt.timedelta(days=16))
                else:
                    events = espn_events(espn, day0, day0 + dt.timedelta(days=3))
                    known = {x.get("id") for x in events}
                    events += [x for x in espn_team_schedule(espn) if x.get("id") not in known]
                upcoming, results = espn_games(events, tm, event_sport); own_ok = True
                sources.append("espn-full")
            elif pending or not (many or event_sport):
                # ESPN:n päivämäärät ovat USA:n itärannikon aikaa: haetaan ottelun ET-päivä.
                et = dt.timezone(dt.timedelta(hours=-5))
                days = sorted({dt.datetime.fromisoformat(ts(g).replace("Z", "+00:00")).astimezone(et).date() for g in pending})
                events = []
                for dday in days:
                    d0 = dt.datetime(dday.year, dday.month, dday.day, tzinfo=dt.timezone.utc)
                    events += espn_events(espn, d0, d0 + dt.timedelta(days=1))
                if not (many or event_sport):
                    # Lähipäivien siirretyt ottelut heti, ei vasta viikon päästä koko haussa.
                    try:
                        seen = {x.get("id") for x in events}
                        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
                        events += [x for x in espn_events(espn, today, today + dt.timedelta(days=NEAR_DAYS)) if x.get("id") not in seen]
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"near: {e}")
                upcoming, results = espn_games(events, tm, event_sport); own_ok = True
                sources.append(f"espn-tulokset({len(days)} pv)")
    except Exception as e:  # noqa: BLE001
        errors.append(f"schedule: {e}")

    if not full and prev_sched and not replace:
        # Kevyt ajo: aiempi ohjelma säilyy; haetut tiedot päivittävät samat ottelut (id).
        new = {g["id"]: g for g in upcoming or []}
        upcoming = [new.pop(g["id"], g) for g in prev_sched] + list(new.values())
        own_ok = True

    # 3) Varalla The Odds API, jos koko kauden haku ei antanut tulevia otteluita.
    if (full or not prev_sched) and not upcoming and odds_key and ODDS_KEY:
        try:
            odds = odds_schedule(odds_key, tm)
            if odds:
                # Oma haku epäonnistui: aiempi ohjelma säilyy, ja varalähteestä lisätään vain siitä puuttuvat ottelut.
                upcoming = [g for g in prev_sched if ts(g) >= now_s[:10]]
                have = {(g.get("home_team_id"), g.get("away_team_id"), ts(g)[:10]) for g in upcoming}
                upcoming += [g for g in odds if (g["home_team_id"], g["away_team_id"], ts(g)[:10]) not in have]
                sources.append("the-odds-api")
        except Exception as e:  # noqa: BLE001
            errors.append(f"odds: {e}")
    if not upcoming:
        upcoming = [g for g in prev_sched if ts(g) >= now_s[:10]]
        if upcoming and not own_ok:
            sources.append("edellinen")

    # Tulokset: uudet päättyneet + edelliset (id:n mukaan), vain viimeiset RESULT_DAYS päivää.
    since = (now - dt.timedelta(days=RESULT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    res = {g["id"]: g for g in prev.get("results") or [] if ts(g) >= since}
    res.update({g["id"]: g for g in results if ts(g) >= since and ts(g) <= now_s})
    done = set(res)
    # Ohjelmasta pois päättyneet; tuloksettomat pidetään 3 päivää (niille haetaan tulos seuraavissa ajoissa).
    old = (now - dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sched = {}
    for g in upcoming:
        if g["id"] not in done and ts(g) >= old:
            sched.setdefault(g["id"], g)
    upcoming = sorted(sched.values(), key=ts)
    results = sorted(res.values(), key=ts, reverse=True)

    entry = {"name": name, "sport": sport, "schedule": upcoming, "standings": standings, "results": results, "sources": sources}

    # 4) Pörssit (1.2.4): samassa ajossa kuin sarjataulukko; virheessä edelliset säilyvät.
    if lid in LEADER_IDS or sport == "soccer":
        leaders = []
        try:
            leaders = liiga_leaders(tm) if special == "liiga" else euroleague_leaders(special, tm) if special in ("E", "U") \
                else korisliiga_leaders(tm) if special == "korisliiga" \
                else espn_leaders(espn, sport, tm) if espn else []
        except Exception as e:  # noqa: BLE001
            errors.append(f"leaders: {e}")
        if leaders:
            entry["leaders"] = leaders; sources.append("pörssit")
        elif prev.get("leaders"):
            entry["leaders"] = prev["leaders"]
    if not standings and prev.get("standings") and any(x.startswith("standings") for x in errors):
        entry["standings"] = prev["standings"]
        entry["stale"] = True
    if errors:
        entry["errors"] = errors
    return entry


def main():
    prev, prev_full = {}, ""
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                old = json.load(f)
            prev, prev_full = old.get("leagues", {}), old.get("full_schedule_at") or ""
        except Exception:  # noqa: BLE001
            prev = {}
    # Koko kauden ohjelma kerran viikossa (tai pyydettäessä SPORTS_FULL=1).
    full_due = not prev_full or prev_full < (now_utc() - dt.timedelta(days=FULL_EVERY)).strftime("%Y-%m-%dT%H:%M:%SZ")
    full = os.environ.get("SPORTS_FULL") == "1" or full_due
    print("Koko kauden ohjelma" if full else "Kevyt ajo: vain puuttuvat tulokset + sarjataulukot", flush=True)
    only = set(sys.argv[1:])
    if only and not prev:
        # Turvaraja: osa sarjoista ilman edellistä syötettä pyyhkisi muut sarjat pois.
        print("Edellistä syötettä ei saatu: haetaan kaikki sarjat.", flush=True)
        only = set()
    leagues = {}
    for lid in LEAGUES:
        if only and lid not in only:
            if lid in prev:
                leagues[lid] = prev[lid]
            continue
        try:
            leagues[lid] = build_league(lid, prev.get(lid), full)
        except Exception as e:  # noqa: BLE001  (ei koskaan kaada koko ajoa)
            leagues[lid] = dict(prev.get(lid) or {"name": LEAGUES[lid][0], "sport": LEAGUES[lid][1], "schedule": [], "standings": []})
            leagues[lid]["errors"] = [f"schedule: {e}"]
        e = leagues[lid]
        print(f"{lid:11s} ohjelma {len(e.get('schedule', [])):4d}  tulokset {len(e.get('results', [])):3d}  taulukko {len(e.get('standings', [])):3d}  "
              f"{'+'.join(e.get('sources', []))} {('VIRHE ' + '; '.join(e['errors'])) if e.get('errors') else ''}", flush=True)
        for b in e.get("leaders") or []:
            print(f"    {b['title']}: " + ", ".join(f"{r['name']} ({r.get('team_name', '')}) {r['value']}" for r in b["rows"]), flush=True)
    data = {"updated_at": now_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), "leagues": leagues,
            "full_schedule_at": prev_full}
    if full and not only:
        # Jos jonkin sarjan ohjelma jäi saamatta, koko haku tehdään uudelleen jo vuorokauden päästä eikä vasta viikon.
        failed = [i for i, e in leagues.items() if any(x.startswith("schedule") for x in e.get("errors") or [])]
        at = now_utc() - dt.timedelta(days=FULL_EVERY - 1 if failed else 0)
        data["full_schedule_at"] = at.strftime("%Y-%m-%dT%H:%M:%SZ")
    # Kirjoitetaan vain, jos sisältö muuttui (updated_at ei yksin aiheuta committia).
    if prev and data["full_schedule_at"] == prev_full and json.dumps(prev, sort_keys=True) == json.dumps(leagues, sort_keys=True):
        print("Ei muutoksia.")
        return
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Kirjoitettu {OUT} ({os.path.getsize(OUT) // 1024} kt)")


if __name__ == "__main__":
    main()
