"""Build local club/league logo assets for the Game career mode.

The game never changes the bundled ``data/`` packs.  This script downloads
real crests from public community collections / Wikipedia into
``Game/assets/logos`` and writes manifest JSON files that the UI reads at
runtime.  It is a one-off build helper; run it again only when the pack
clubs change.

Sources
-------
* luukhopman/football-logos (top-flight European clubs, PNG)
* gmorison-aiio/club_logos (2026-27 Premier League + EFL clubs, PNG)
* danielenetpulse/football-club-logos (LaLiga Hypermotion, webp)
* English Wikipedia infobox images (remaining second divisions + leagues)
"""

from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "Game" / "assets" / "logos"
CLUBS_DIR = ASSETS / "clubs"
LEAGUES_DIR = ASSETS / "leagues"
UA = "FootballSimGame/1.0 (local career mode; contact: local)"

# ---------------------------------------------------------------------------
# Source repositories
# ---------------------------------------------------------------------------

LUUK_REPO = "luukhopman/football-logos"
LUUK_BRANCH = "master"
GM_REPO = "gmorison-aiio/club_logos"
GM_BRANCH = "main"
DAN_REPO = "danielenetpulse/football-club-logos"
DAN_BRANCH = "main"

TOP_LEAGUE_DIRS = {
    "austrian_bundesliga_2026_27": "Austria - Bundesliga",
    "jupiler_pro_league_2026_27": "Belgium - Jupiler Pro League",
    "czech_liga_2026_27": "Czech Republic - Chance Liga",
    "danish_superliga_2026_27": "Denmark - Superliga",
    "epl_2026_27": "England - Premier League",
    "ligue_1_2026_27": "France - Ligue 1",
    "bundesliga_2026_27": "Germany - Bundesliga",
    "super_league_greece_2026_27": "Greece - Super League 1",
    "serie_a_2026_27": "Italy - Serie A",
    "eredivisie_2026_27": "Netherlands - Eredivisie",
    "eliteserien_2026_27": "Norway - Eliteserien",
    "primeira_liga_2026_27": "Portugal - Liga Portugal",
    "spfl_2026_27": "Scotland - Scottish Premiership",
    "laliga_2026_27": "Spain - LaLiga",
    "allsvenskan_2026_27": "Sweden - Allsvenskan",
    "swiss_super_league_2026_27": "Switzerland - Super League",
    "super_lig_2026_27": "Türkiye - Süper Lig",
}

# Our short club name -> the exact stem used by the source repository.
TOP_ALIASES: dict[str, str] = {
    # Belgium
    "St. Gilloise": "Union Saint-Gilloise",
    "Club Brugge": "Club Brugge KV",
    "Charleroi": "Royal Charleroi SC",
    "Gent": "KAA Gent",
    "Anderlecht": "RSC Anderlecht",
    "Standard": "Standard Liège",
    "Genk": "KRC Genk",
    "Waregem": "Zulte Waregem",
    "Westerlo": "KVC Westerlo",
    "Beveren": "SK Beveren",
    "St Truiden": "Sint-Truidense VV",
    "Antwerp": "Royal Antwerp FC",
    "Mechelen": "KV Mechelen",
    "RAAL La Louviere": "RAAL La Louvière",
    "Kortrijk": "KV Kortrijk",
    # Czech Republic
    "AC Sparta Praha": "AC Sparta Prague",
    "FC Nordsjælland": "FC Nordsjaelland",
    # England
    "Man City": "Manchester City",
    "Brighton": "Brighton & Hove Albion",
    "Leeds": "Leeds United",
    "Chelsea": "Chelsea FC",
    "Bournemouth": "AFC Bournemouth",
    "Hull": "Hull City",
    "Tottenham": "Tottenham Hotspur",
    "Newcastle": "Newcastle United",
    "Everton": "Everton FC",
    "Coventry": "Coventry City",
    "Nott'm Forest": "Nottingham Forest",
    "Fulham": "Fulham FC",
    "Ipswich": "Ipswich Town",
    "Sunderland": "Sunderland AFC",
    "Man United": "Manchester United",
    "Arsenal": "Arsenal FC",
    "Liverpool": "Liverpool FC",
    "Brentford": "Brentford FC",
    # France
    "Paris SG": "Paris Saint-Germain",
    "Marseille": "Olympique Marseille",
    "Lyon": "Olympique Lyon",
    "Monaco": "AS Monaco",
    "Lille": "LOSC Lille",
    "Brest": "Stade Brestois 29",
    "Nice": "OGC Nice",
    "Rennes": "Stade Rennais FC",
    "Lorient": "FC Lorient",
    "Lens": "RC Lens",
    "Toulouse": "FC Toulouse",
    "Le Mans": "Le Mans FC",
    "Strasbourg": "RC Strasbourg Alsace",
    "Auxerre": "AJ Auxerre",
    "Troyes": "ESTAC Troyes",
    "Angers": "Angers SCO",
    "Le Havre": "Le Havre AC",
    # Germany
    "Dortmund": "Borussia Dortmund",
    "Leverkusen": "Bayer 04 Leverkusen",
    "Freiburg": "SC Freiburg",
    "Werder Bremen": "SV Werder Bremen",
    "Ein Frankfurt": "Eintracht Frankfurt",
    "Augsburg": "FC Augsburg",
    "Mainz": "1.FSV Mainz 05",
    "Elversberg": "SV 07 Elversberg",
    "Hamburg": "Hamburger SV",
    "Stuttgart": "VfB Stuttgart",
    "FC Koln": "1.FC Köln",
    "Paderborn": "SC Paderborn 07",
    "Hoffenheim": "TSG 1899 Hoffenheim",
    "Schalke 04": "FC Schalke 04",
    "Union Berlin": "1.FC Union Berlin",
    "M'gladbach": "Borussia Mönchengladbach",
    # Greece
    "Olympiakos": "Olympiacos Piraeus",
    "AEK": "AEK Athens",
    "PAOK": "PAOK Thessaloniki",
    "Aris": "Aris Thessaloniki",
    "Kifisia": "AE Kifisia",
    "Kalamata": "Kalamata FC",
    "Iraklis": "Iraklis Thessaloniki",
    "Asteras Tripolis": "Asteras Aktor",
    "Atromitos": "Atromitos Athens",
    "Levadeiakos": "Levadiakos",
    # Italy
    "Lazio": "SS Lazio",
    "Roma": "AS Roma",
    "Inter": "Inter Milan",
    "Milan": "AC Milan",
    "Como": "Como 1907",
    "Frosinone": "Frosinone Calcio",
    "Juventus": "Juventus FC",
    "Bologna": "Bologna FC 1909",
    "Napoli": "SSC Napoli",
    "Atalanta": "Atalanta BC",
    "Genoa": "Genoa CFC",
    "Cagliari": "Cagliari Calcio",
    "Torino": "Torino FC",
    "Monza": "AC Monza",
    "Lecce": "US Lecce",
    "Fiorentina": "ACF Fiorentina",
    "Venezia": "Venezia FC",
    "Sassuolo": "US Sassuolo",
    "Udinese": "Udinese Calcio",
    "Parma": "Parma Calcio 1913",
    # Netherlands
    "Ajax": "Ajax Amsterdam",
    "Twente": "FC Twente Enschede",
    "Heerenveen": "SC Heerenveen",
    "Feyenoord": "Feyenoord Rotterdam",
    "For Sittard": "Fortuna Sittard",
    "Cambuur": "SC Cambuur Leeuwarden",
    "Groningen": "FC Groningen",
    "Nijmegen": "NEC Nijmegen",
    "Zwolle": "PEC Zwolle",
    "Excelsior": "Excelsior Rotterdam",
    "Utrecht": "FC Utrecht",
    "Telstar": "SC Telstar",
    "Den Haag": "ADO Den Haag",
    "Willem II": "Willem II Tilburg",
    # Norway
    "FK Bodø/Glimt": "FK BodøGlimt",
    # Portugal
    "Porto": "FC Porto",
    "Benfica": "SL Benfica",
    "Sp Lisbon": "Sporting CP",
    "Santa Clara": "CD Santa Clara",
    "Arouca": "FC Arouca",
    "Gil Vicente": "Gil Vicente FC",
    "Sp Braga": "SC Braga",
    "Academico Viseu": "Académico Viseu FC",
    "Alverca": "FC Alverca",
    "Famalicao": "FC Famalicão",
    "Estrela": "CF Estrela Amadora",
    "Moreirense": "Moreirense FC",
    "Nacional": "CD Nacional",
    "Guimaraes": "Vitória Guimarães SC",
    "Casa Pia": "Casa Pia AC",
    "Rio Ave": "Rio Ave FC",
    "Maritimo": "CS Marítimo",
    "Estoril": "GD Estoril Praia",
    # Scotland
    "Rangers": "Rangers FC",
    "Celtic": "Celtic FC",
    "Hearts": "Heart of Midlothian FC",
    "Falkirk": "Falkirk FC",
    "Dundee United": "Dundee United FC",
    "St Johnstone": "St. Johnstone FC",
    "Dundee": "Dundee FC",
    "Motherwell": "Motherwell FC",
    "Aberdeen": "Aberdeen FC",
    "Hibernian": "Hibernian FC",
    "St Mirren": "St. Mirren FC",
    "Kilmarnock": "Kilmarnock FC",
    # Spain
    "Barcelona": "FC Barcelona",
    "Ath Madrid": "Atlético de Madrid",
    "Betis": "Real Betis Balompié",
    "Sevilla": "Sevilla FC",
    "Sociedad": "Real Sociedad",
    "Villarreal": "Villarreal CF",
    "Ath Bilbao": "Athletic Bilbao",
    "Alaves": "Deportivo Alavés",
    "Santander": "Racing Santander",
    "Osasuna": "CA Osasuna",
    "La Coruna": "Deportivo A Coruña",
    "Vallecano": "Rayo Vallecano",
    "Espanol": "RCD Espanyol Barcelona",
    "Valencia": "Valencia CF",
    "Celta": "Celta de Vigo",
    "Getafe": "Getafe CF",
    "Levante": "Levante UD",
    "Elche": "Elche CF",
    "Malaga": "Málaga CF",
    # Türkiye
    "Besiktas": "Besiktas JK",
    "Amedspor": "Amed SK",
    "Buyuksehyr": "Basaksehir FK",
    "Rizespor": "Caykur Rizespor",
    "Goztep": "Göztepe",
    "Corum": "Corum FK",
    "Genclerbirligi": "Genclerbirligi Ankara",
    "Erzurumspor": "Erzurumspor FK",
    "Gaziantep": "Gaziantep FK",
    "Eyupspor": "Eyüpspor",
}

ENGLAND_FULL = {
    "Arsenal": "Arsenal", "Man City": "ManchesterCity", "Liverpool": "Liverpool",
    "Brighton": "BrightonAndHoveAlbion", "Leeds": "LeedsUnited", "Brentford": "Brentford",
    "Chelsea": "Chelsea", "Bournemouth": "Bournemouth", "Hull": "HullCity",
    "Tottenham": "TottenhamHotspur", "Aston Villa": "AstonVilla", "Newcastle": "NewcastleUnited",
    "Everton": "Everton", "Coventry": "CoventryCity", "Nott'm Forest": "NottinghamForest",
    "Fulham": "Fulham", "Ipswich": "IpswichTown", "Sunderland": "Sunderland",
    "Man United": "ManchesterUnited", "Crystal Palace": "CrystalPalace",
    "Wolves": "WolverhamptonWanderers", "West Brom": "WestBromwichAlbion", "Stoke": "StokeCity",
    "Middlesbrough": "Middlesbrough", "Southampton": "Southampton", "Swansea": "SwanseaCity",
    "Birmingham": "BirminghamCity", "QPR": "QueensParkRangers", "West Ham": "WestHamUnited",
    "Sheffield United": "SheffieldUnited", "Blackburn": "BlackburnRovers", "Norwich": "NorwichCity",
    "Portsmouth": "Portsmouth", "Wrexham": "Wrexham", "Bolton": "BoltonWanderers",
    "Charlton": "CharltonAthletic", "Millwall": "Millwall", "Cardiff": "CardiffCity",
    "Bristol City": "BristolCity", "Watford": "Watford", "Lincoln": "LincolnCity",
    "Burnley": "Burnley", "Preston": "PrestonNorthEnd", "Derby": "DerbyCounty",
    "Stockport": "StockportCounty", "Huddersfield": "HuddersfieldTown", "Oxford": "OxfordUnited",
    "Luton": "LutonTown", "Bradford": "BradfordCity", "Sheffield Weds": "SheffieldWednesday",
    "Cambridge": "CambridgeUnited", "Leyton Orient": "LeytonOrient", "Leicester": "LeicesterCity",
    "Reading": "Reading", "Plymouth": "PlymouthArgyle", "Milton Keynes Dons": "MiltonKeynesDons",
    "Stevenage": "Stevenage", "Wycombe": "WycombeWanderers", "Burton": "BurtonAlbion",
    "Mansfield": "MansfieldTown", "AFC Wimbledon": "AFCWimbledon", "Wigan": "WiganAthletic",
    "Notts County": "NottsCounty", "Doncaster": "DoncasterRovers", "Blackpool": "Blackpool",
    "Peterboro": "PeterboroughUnited", "Bromley": "Bromley", "Barnsley": "Barnsley",
    "Barnet": "Barnet", "Salford": "SalfordCity", "Chesterfield": "Chesterfield",
    "Grimsby": "GrimsbyTown", "Tranmere": "TranmereRovers", "Walsall": "Walsall",
    "York": "YorkCity", "Crewe": "CreweAlexandra", "Gillingham": "Gillingham",
    "Port Vale": "PortVale", "Exeter": "ExeterCity", "Fleetwood Town": "FleetwoodTown",
    "Cheltenham": "CheltenhamTown", "Newport County": "NewportCounty",
    "Accrington": "AccringtonStanley", "Rochdale": "Rochdale", "Shrewsbury": "ShrewsburyTown",
    "Bristol Rvs": "BristolRovers", "Northampton": "NorthamptonTown", "Swindon": "SwindonTown",
    "Colchester": "ColchesterUnited", "Crawley Town": "CrawleyTown", "Oldham": "OldhamAthletic",
    "Rotherham": "RotherhamUnited",
}

SPAIN2_FILES = {
    "Almeria": "ud-almeria", "Castellon": "cd-castellón", "Granada": "granada-club-de-fútbol",
    "Girona": "girona-fc", "Burgos": "burgos-cf", "Cordoba": "córdoba-cf", "Eibar": "sd-eibar",
    "Mallorca": "rcd-mallorca", "Las Palmas": "ud-las-palmas", "Sp Gijon": "real-sporting-de-gijon",
    "Valladolid": "real-valladolid-cf", "Oviedo": "real-oviedo", "Sabadell": "ce-sabadell-fc",
    "Eldense": "cd-eldense", "Tenerife": "cd-tenerifewebp", "Leganes": "club-deportivo-leganés",
    "Albacete": "albacete-balompie", "Sociedad B": "real-sociedad",
    "Celta B": "rc-celta-de-vigo-fortuna", "Cadiz": "cádiz-cf", "Andorra": "fc-andorra",
    "Ceuta": "ad-ceuta-fc",
}

# Remaining second-division clubs are resolved from Wikipedia infobox images.
WIKI_TITLES = {
    # 2. Bundesliga
    "Hertha": "Hertha_BSC", "Magdeburg": "1._FC_Magdeburg",
    "Kaiserslautern": "1._FC_Kaiserslautern", "Nurnberg": "1._FC_Nürnberg",
    "Wolfsburg": "VfL_Wolfsburg", "Bochum": "VfL_Bochum", "Bielefeld": "Arminia_Bielefeld",
    "Heidenheim": "1._FC_Heidenheim", "Hannover": "Hannover_96", "St Pauli": "FC_St._Pauli",
    "Dresden": "Dynamo_Dresden", "Braunschweig": "Eintracht_Braunschweig",
    "Darmstadt": "SV_Darmstadt_98", "Holstein Kiel": "Holstein_Kiel",
    "Cottbus": "FC_Energie_Cottbus", "Greuther Furth": "SpVgg_Greuther_Fürth",
    "Osnabruck": "VfL_Osnabrück", "Karlsruhe": "Karlsruher_SC",
    # Ligue 2
    "St Etienne": "AS_Saint-Étienne", "Nancy": "AS_Nancy_Lorraine",
    "Montpellier": "Montpellier_HSC", "Reims": "Stade_de_Reims", "Metz": "FC_Metz",
    "Dunkerque": "USL_Dunkerque", "Pau FC": "Pau_FC", "Annecy": "FC_Annecy",
    "Red Star": "Red_Star_FC", "Dijon": "Dijon_FCO", "Guingamp": "En_Avant_Guingamp",
    "Boulogne": "US_Boulogne", "Nantes": "FC_Nantes", "Rodez": "Rodez_AF",
    "Laval": "Stade_Lavallois", "Sochaux": "FC_Sochaux-Montbéliard",
    "Clermont": "Clermont_Foot_63", "Grenoble": "Grenoble_Foot_38",
    # Serie B
    "Palermo": "Palermo_FC", "Modena": "Modena_FC_2018", "Mantova": "Mantova_1911",
    "Ascoli": "Ascoli_Calcio_1898_FC", "Avellino": "US_Avellino_1912", "Pisa": "Pisa_SC",
    "Cesena": "Cesena_FC", "Carrarese": "Carrarese_Calcio_1908",
    "Benevento": "Benevento_Calcio", "Cremonese": "US_Cremonese", "Sudtirol": "FC_Südtirol",
    "Juve Stabia": "SS_Juve_Stabia", "Verona": "Hellas_Verona_FC", "Padova": "Calcio_Padova",
    "Sampdoria": "UC_Sampdoria", "Catanzaro": "US_Catanzaro_1929", "Arezzo": "SS_Arezzo",
    "Virtus Entella": "Virtus_Entella", "Vicenza": "LR_Vicenza", "Empoli": "Empoli_FC",
}

WIKI_LEAGUES = {
    "austrian_bundesliga_2026_27": "Austrian_Football_Bundesliga",
    "jupiler_pro_league_2026_27": "Belgian_Pro_League",
    "czech_liga_2026_27": "Czech_First_League",
    "danish_superliga_2026_27": "Danish_Superliga",
    "epl_2026_27": "Premier_League",
    "championship_2026_27": "EFL_Championship",
    "league_one_2026_27": "EFL_League_One",
    "league_two_2026_27": "EFL_League_Two",
    "ligue_1_2026_27": "Ligue_1",
    "ligue_2_2026_27": "Ligue_2",
    "bundesliga_2026_27": "Bundesliga",
    "bundesliga2_2026_27": "2._Bundesliga",
    "super_league_greece_2026_27": "Super_League_Greece",
    "serie_a_2026_27": "Serie_A",
    "serie_b_2026_27": "Serie_B",
    "eredivisie_2026_27": "Eredivisie",
    "eliteserien_2026_27": "Eliteserien",
    "primeira_liga_2026_27": "Primeira_Liga",
    "spfl_2026_27": "Scottish_Premiership",
    "laliga_2026_27": "La_Liga",
    "laliga2_2026_27": "Segunda_División",
    "allsvenskan_2026_27": "Allsvenskan",
    "swiss_super_league_2026_27": "Swiss_Super_League",
    "super_lig_2026_27": "Süper_Lig",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text or "logo"


def normalize(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def fetch_json(url: str, timeout: int = 60) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def github_tree(repo: str, branch: str) -> list[str]:
    data = fetch_json(f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1")
    return [item["path"] for item in data.get("tree", [])]


def sniff_extension(payload: bytes) -> str | None:
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if payload.startswith(b"RIFF") and payload[8:12] == b"WEBP":
        return ".webp"
    if payload.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    head = payload[:200].lstrip().lower()
    if head.startswith(b"<?xml") or head.startswith(b"<svg"):
        return ".svg"
    return None


def download(url: str, dest: Path) -> Path | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            payload = response.read()
            if not payload:
                return None
            ext = sniff_extension(payload)
            if ext:
                dest = dest.with_suffix(ext)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)
            return dest
    except Exception as exc:  # pragma: no cover - network helper
        print(f"  ! download failed {url}: {exc}", file=sys.stderr)
        return None


def wiki_infobox_images(titles: Iterable[str]) -> dict[str, str]:
    """Resolve infobox image file names for many page titles."""
    titles = [t for t in dict.fromkeys(titles) if t]
    result: dict[str, str] = {}
    for index in range(0, len(titles), 40):
        batch = titles[index:index + 40]
        url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {
                "action": "query",
                "titles": "|".join(batch),
                "prop": "revisions",
                "rvslots": "main",
                "rvprop": "content",
                "format": "json",
                "redirects": 1,
            }
        )
        data = fetch_json(url, timeout=90)
        pages = data.get("query", {}).get("pages", {})
        by_title = {p.get("title", ""): p for p in pages.values()}
        for page in by_title.values():
            content = ""
            try:
                content = page["revisions"][0]["slots"]["main"]["*"]
            except Exception:
                pass
            match = re.search(r"\|\s*(?:image|logo|badge)\s*=\s*([^\n]+)", content, re.I)
            if not match:
                continue
            value = match.group(1).strip()
            value = re.sub(r"<!--.*?-->", "", value).strip()
            value = value.split("{{!}}")[0].strip()
            value = re.sub(r"^\[\[(?:File|Image):", "", value, flags=re.I)
            value = value.split("|")[0].strip().strip("]]").strip()
            value = value.replace("File:", "").replace("Image:", "").strip()
            if value:
                result[page.get("title", "")] = value
    return result


def wiki_image_urls(files: Iterable[str]) -> dict[str, str]:
    """Resolve File: names to 512px thumbnail URLs."""
    files = [f for f in dict.fromkeys(files) if f]
    result: dict[str, str] = {}
    for index in range(0, len(files), 40):
        batch = files[index:index + 40]
        titles = "|".join("File:" + f for f in batch)
        url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {
                "action": "query",
                "titles": titles,
                "prop": "imageinfo",
                "iiprop": "url",
                "iiurlwidth": 512,
                "format": "json",
            }
        )
        data = fetch_json(url, timeout=90)
        pages = data.get("query", {}).get("pages", {})
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            thumb = info.get("thumburl") or info.get("url")
            if thumb:
                result[page.get("title", "")] = thumb
    return result


def clean_wiki_name(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^(?:File|Image):", "", value, flags=re.I)
    value = value.replace("_", " ").strip()
    return value


# ---------------------------------------------------------------------------
# Main build
# ---------------------------------------------------------------------------

def main() -> int:
    sys.path.insert(0, str(ROOT))
    from football_sim.data.packs import load_index, load_pack

    ASSETS.mkdir(parents=True, exist_ok=True)
    CLUBS_DIR.mkdir(parents=True, exist_ok=True)
    LEAGUES_DIR.mkdir(parents=True, exist_ok=True)

    data_dir = ROOT / "data"
    index = load_index(data_dir)
    leagues: dict[str, dict[str, Any]] = {}
    all_teams: list[tuple[str, str, str]] = []  # club, league_id, country
    for item in index.get("leagues", []):
        league_id = str(item["id"])
        teams, _matches, meta = load_pack("league", league_id, data_dir)
        leagues[league_id] = {"id": league_id, "name": meta.get("name", league_id), "teams": [t.name for t in teams]}
        for team in teams:
            all_teams.append((team.name, league_id, str(meta.get("country", ""))))

    club_manifest: dict[str, str] = {}
    club_source: dict[str, str] = {}
    league_manifest: dict[str, str] = {}
    league_source: dict[str, str] = {}

    print("== GitHub collections")
    luuk_paths = github_tree(LUUK_REPO, LUUK_BRANCH)
    gm_paths = github_tree(GM_REPO, GM_BRANCH)
    dan_paths = github_tree(DAN_REPO, DAN_BRANCH)

    luuk_by_dir: dict[str, dict[str, str]] = {}
    for path in luuk_paths:
        if not path.startswith("logos/") or not path.endswith(".png") or path.count("/") < 2:
            continue
        parts = path.split("/")
        luuk_by_dir.setdefault(parts[1], {})[parts[-1][: -4]] = path

    def asset_key(path: str) -> str:
        return unicodedata.normalize("NFC", Path(path).name)

    gm_by_name = {asset_key(p): p for p in gm_paths if p.endswith(".png") and "ClubLogo" in p}
    dan_by_name = {asset_key(p): p for p in dan_paths if p.endswith((".png", ".webp"))}

    downloads: list[tuple[str, Path, str]] = []  # url, dest, source

    for league_id, repo_dir in TOP_LEAGUE_DIRS.items():
        candidates = luuk_by_dir.get(repo_dir, {})
        for club, _lid, _country in [(c, l, co) for c, l, co in all_teams if l == league_id]:
            stem = TOP_ALIASES.get(club, club)
            if stem not in candidates:
                # best-effort fallback on normalised names
                lookup = {normalize(k): k for k in candidates}
                stem = lookup.get(normalize(stem), "")
            if not stem or stem not in candidates:
                continue
            path = candidates[stem]
            url = f"https://raw.githubusercontent.com/{LUUK_REPO}/{LUUK_BRANCH}/" + urllib.parse.quote(path)
            dest = CLUBS_DIR / f"{slugify(club)}.png"
            downloads.append((url, dest, f"{LUUK_REPO}/{path}"))

    for club, _lid, _country in [(c, l, co) for c, l, co in all_teams if l.endswith(("_england",)) or c in ENGLAND_FULL]:
        full = ENGLAND_FULL.get(club)
        if not full:
            continue
        filename = f"{full}_ClubLogo.png"
        path = gm_by_name.get(filename)
        if not path:
            continue
        url = f"https://raw.githubusercontent.com/{GM_REPO}/{GM_BRANCH}/" + urllib.parse.quote(path)
        dest = CLUBS_DIR / f"{slugify(club)}.png"
        downloads.append((url, dest, f"{GM_REPO}/{path}"))

    for club, filename in SPAIN2_FILES.items():
        key = unicodedata.normalize("NFC", filename)
        path = dan_by_name.get(key + ".webp") or dan_by_name.get(key + ".png")
        if not path:
            continue
        url = f"https://raw.githubusercontent.com/{DAN_REPO}/{DAN_BRANCH}/" + urllib.parse.quote(path)
        ext = Path(path).suffix
        dest = CLUBS_DIR / f"{slugify(club)}{ext}"
        downloads.append((url, dest, f"{DAN_REPO}/{path}"))

    print(f"planned {len(downloads)} repo downloads")

    def run_download(item: tuple[str, Path, str]) -> tuple[Path, str, bool]:
        url, dest, source = item
        actual = download(url, dest)
        return (actual or dest), source, bool(actual)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run_download, downloads))
    for dest, source, ok in results:
        if ok:
            club = next((c for c, _l, _co in all_teams if slugify(c) == dest.stem), dest.stem)
            club_manifest[club] = str(dest.relative_to(ASSETS))
            club_source[club] = source

    print(f"repo crests ready: {len(club_manifest)}")

    # Wikipedia: remaining clubs + all league logos.
    remaining = [club for club, _l, _co in all_teams if club not in club_manifest and club in WIKI_TITLES]
    league_ids = [item["id"] for item in index.get("leagues", [])]
    wiki_club_titles = {club: WIKI_TITLES[club] for club in remaining}
    wiki_league_titles = {lid: WIKI_LEAGUES[lid] for lid in league_ids if lid in WIKI_LEAGUES}

    print(f"resolving {len(wiki_club_titles)} clubs and {len(wiki_league_titles)} leagues from Wikipedia")
    all_titles = list(wiki_club_titles.values()) + list(wiki_league_titles.values())
    images = wiki_infobox_images(all_titles)
    file_urls = wiki_image_urls(clean_wiki_name(v) for v in images.values())

    def resolve(title: str) -> tuple[str, str] | None:
        # API normalises redirects; find a result whose title loosely matches.
        target = title.replace("_", " ")
        for key, value in images.items():
            if normalize(key) == normalize(target):
                file_name = clean_wiki_name(value)
                for fkey, url in file_urls.items():
                    if normalize(fkey.replace("File:", "")) == normalize(file_name):
                        return file_name, url
        return None

    wiki_downloads: list[tuple[str, Path, str]] = []
    for club, title in wiki_club_titles.items():
        resolved = resolve(title)
        if not resolved:
            print(f"  ! no Wikipedia crest for {club} ({title})")
            continue
        file_name, url = resolved
        ext = Path(file_name).suffix or ".png"
        dest = CLUBS_DIR / f"{slugify(club)}{ext}"
        wiki_downloads.append((url, dest, f"https://en.wikipedia.org/wiki/{title} ({file_name})"))

    for league_id, title in wiki_league_titles.items():
        resolved = resolve(title)
        if not resolved:
            print(f"  ! no Wikipedia league logo for {league_id} ({title})")
            continue
        file_name, url = resolved
        ext = Path(file_name).suffix or ".png"
        dest = LEAGUES_DIR / f"{slugify(league_id)}{ext}"
        wiki_downloads.append((url, dest, f"https://en.wikipedia.org/wiki/{title} ({file_name})"))

    with ThreadPoolExecutor(max_workers=6) as pool:
        wiki_results = list(pool.map(run_download, wiki_downloads))

    for (url, _planned, source), (dest, _s, ok) in zip(wiki_downloads, wiki_results):
        if not ok:
            continue
        if dest.parent == CLUBS_DIR:
            club = next((c for c, _l, _co in all_teams if slugify(c) == dest.stem), dest.stem)
            club_manifest[club] = str(dest.relative_to(ASSETS))
            club_source[club] = source
        else:
            league_id = next((lid for lid in league_ids if slugify(lid) == dest.stem), dest.stem)
            league_manifest[league_id] = str(dest.relative_to(ASSETS))
            league_source[league_id] = source

    (ASSETS / "clubs.json").write_text(json.dumps(club_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (ASSETS / "leagues.json").write_text(json.dumps(league_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (ASSETS / "sources.json").write_text(
        json.dumps({"clubs": club_source, "leagues": league_source}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    missing = [c for c, _l, _co in all_teams if c not in club_manifest]
    print(f"clubs: {len(club_manifest)}/{len(all_teams)}  leagues: {len(league_manifest)}/{len(league_ids)}")
    if missing:
        print("missing clubs:", ", ".join(sorted(missing)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
