import http.client
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

ARG_TZ = timezone(timedelta(hours=-3))
INA_SERIES_BASE_URL = "https://alerta.ina.gob.ar/a5/obs/puntual/series"
PNA_DIRECT_URL = "https://contenidosweb.prefecturanaval.gob.ar/alturas/"
PNA_ALTURAS_URL = os.environ.get(
    "PNA_ALTURAS_URL",
    PNA_DIRECT_URL,
).strip()
SIGA_INTA_URL = "https://siga.inta.gob.ar/iFFDPi6xS1YPoheV.php?param_type=datohorario&param_value=694"
SIGA_URLSERVER_JS = "https://siga.inta.gob.ar/js/urlserver.js"
SIGA_STATION_ID = "694"
HIDRAULICA_RAIN_URL = "https://www.hidraulica.gob.ar/redpluv/ajax.get.precipitaciones.json.php"
HIDRAULICA_STATION_CODES = ("163", "183", "160", "161", "162")
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
STATE_FILE = Path(os.environ.get("ALERT_STATE_FILE", ".alert_state.json"))
OUTPUT_HTML_PATH = os.environ.get("OUTPUT_HTML_PATH", "").strip()
CARTO_API_KEY = os.environ.get("CARTO_API_KEY", "").strip()
TELEGRAM_CHANNEL_URL = "https://t.me/Alertas_Villa_Paranacito"
WEB_APP_URL = os.environ.get("WEB_APP_URL", "https://fsosaleonetti.github.io/Alerta-Rio/").strip()
URGENT_COOLDOWN_HOURS = 6
SSL_WARN_DAYS = 14
ADMIN_ALERT_COOLDOWN_HOURS = 24
DATA_STALE_HOURS = 12
MONITORED_SSL_HOSTS = (
    "contenidosweb.prefecturanaval.gob.ar",
    "alerta.ina.gob.ar",
    "siga.inta.gob.ar",
    "www.hidraulica.gob.ar",
    "alerta-rio-sooty.vercel.app",
)
NEW_YEAR_2027_STATE_KEY = "new_year_2027_sent"
NEW_YEAR_2027_START = datetime(2026, 12, 31, 23, 45, 0, tzinfo=ARG_TZ)
NEW_YEAR_2027_END = datetime(2027, 1, 2, 0, 0, 0, tzinfo=ARG_TZ)
NEW_YEAR_2027_TELEGRAM_MSG = (
    "🥂 ¡Feliz 2027, isleños, vecinos y amigos!\n\n"
    "Espero que cierren este año lo mejor posible y que el 2027 nos traiga mucha salud, trabajo y tranquilidad a todos.\n\n"
    "Sé que no es el fin de año que nadie esperaba con el agua así, pero acompañémonos en estos momentos complicados: entre todos, ayudándonos y estando informados, vamos a pasar esta situación mucho más tranquilos.\n\n"
    "De mi lado, voy a seguir actualizando y mejorando el monitor para que no les falte información clara en ningún momento.\n\n"
    "¡Un abrazo grande a cada familia y muy feliz año nuevo! 🌊✨"
)
NEW_YEAR_2027_WEB_MSG = (
    "🥂 ¡Feliz 2027, isleños, vecinos y amigos! Que el año que empieza sea mucho mejor para todos. "
    "Acompañémonos en estos momentos complicados: entre todos podemos pasar esta situación más tranquilos. ¡Un abrazo grande!"
)
PNA_CERT_NOTICE_KEY = "pna_cert_fix_20270102_sent"
PNA_CERT_NOTICE_START = datetime(2027, 1, 2, 0, 0, 0, tzinfo=ARG_TZ)
PNA_CERT_NOTICE_END = datetime(2027, 1, 2, 12, 0, 0, tzinfo=ARG_TZ)
PNA_CERT_NOTICE_MSG = (
    "ℹ️ <b>Aviso sobre las últimas lecturas</b>\n\n"
    "Se venció un certificado de seguridad en el sitio de Prefectura Naval Argentina y por eso en las últimas horas el monitor mostró alturas desactualizadas.\n\n"
    "Ya quedó corregido y volvemos a informar los datos en vivo con normalidad. ¡Sepan disculpar las molestias!"
)

# Mapeo de puertos en la tabla en vivo de Prefectura Naval Argentina -> series_id del INA
PNA_PORT_TO_SERIES_ID: dict[str, int] = {
    "PARANACITO": 43,
    "ANDRESITO": 8,
    "IGUAZU": 9,
    "SANTA FE": 30,
    "ROSARIO": 34,
    "SAN PEDRO": 38,
    "IBICUY": 45,
    "PASO DE LOS LIBRES": 72,
    "MONTE CASEROS": 74,
    "SALTO GRANDE ARRIBA": 77,
    "SALTO GRANDE ABAJO": 78,
    "CONCORDIA": 79,
    "CONCEPCION DEL URUGUAY": 81,
    "GUALEGUAYCHU": 99,
    "BOCA GUALEGUAYCHU": 84,
    "PUERTO RUIZ": 46,
}

# Coordenadas (lat, lon) para el mapa interactivo de la cuenca
STATION_COORDS: dict[int, tuple[float, float]] = {
    43: (-33.713, -58.659),     # Villa Paranacito
    8: (-25.670, -54.041),      # Andresito
    9: (-25.597, -54.578),      # Puerto Iguazú
    30: (-31.648, -60.708),     # Santa Fe
    34: (-32.944, -60.630),     # Rosario
    38: (-33.679, -59.662),     # San Pedro
    45: (-33.758, -59.174),     # Ibicuy
    72: (-29.713, -57.088),     # Paso de los Libres
    74: (-30.252, -57.636),     # Monte Caseros
    77: (-31.266, -57.934),     # Salto Grande (Embalse)
    78: (-31.278, -57.938),     # Salto Grande (Abajo)
    79: (-31.393, -58.017),     # Concordia
    81: (-32.485, -58.232),     # Concepción del Uruguay
    99: (-33.009, -58.511),     # Gualeguaychú
    84: (-33.076, -58.419),     # Boca Gualeguaychú
    3280: (-33.875, -58.416),   # Nueva Palmira
    46: (-33.226, -59.354),     # Puerto Ruiz (Río Gualeguay)
    52: (-34.436, -58.545),     # San Fernando
    85: (-34.578, -58.395),     # Buenos Aires (Río de la Plata)
}

PNA_MONTHS: dict[str, int] = {
    "JAN": 1, "ENE": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4, "ABR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8, "AGO": 8,
    "SEP": 9, "SET": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12, "DIC": 12,
}

# Coordenadas de Villa Paranacito
LAT = -33.70
LON = -58.65

# Estación principal
MAIN_STATION_ID = 43
ALERT_LEVEL = 2.30
EVACUATION_LEVEL = 2.60
LOW_WATER_LEVEL = 1.10


@dataclass(frozen=True)
class StationConfig:
    series_id: int
    name: str
    group: str
    alert: float | None = None
    evacuation: float | None = None
    note: str = ""
    travel_days: str = ""


UPSTREAM_STATIONS: tuple[StationConfig, ...] = (
    # Río Iguazú (cuenca alta)
    StationConfig(8, "Andresito", "iguazu", alert=10.50, evacuation=13.50, travel_days="~19–21 días al Delta"),
    StationConfig(9, "Puerto Iguazú", "iguazu", alert=25.00, evacuation=28.00, travel_days="~18–20 días al Delta"),
    # Río Paraná (bajada desde el norte)
    StationConfig(30, "Santa Fe", "parana", alert=5.30, evacuation=5.70, travel_days="~9–11 días al Delta"),
    StationConfig(34, "Rosario", "parana", alert=5.00, evacuation=5.25, travel_days="~2–4 días al Delta"),
    StationConfig(38, "San Pedro", "parana", alert=3.40, evacuation=3.60, travel_days="~1–2 días al Delta"),
    StationConfig(45, "Ibicuy", "parana", alert=2.00, evacuation=2.30, travel_days="en el día (en el Delta)"),
    # Río Uruguay y Represa Salto Grande
    StationConfig(72, "Paso de los Libres", "uruguay", alert=7.50, evacuation=8.50, travel_days="~7–8 días al Delta"),
    StationConfig(74, "Monte Caseros", "uruguay", alert=7.50, evacuation=8.50, travel_days="~5–6 días al Delta"),
    StationConfig(77, "Salto Grande (Embalse)", "uruguay", alert=35.50, evacuation=36.00),
    StationConfig(78, "Salto Grande (Abajo)", "uruguay", alert=17.30, evacuation=17.80, travel_days="~2–3 días al Delta"),
    StationConfig(79, "Concordia", "uruguay", alert=11.00, evacuation=12.50, travel_days="~2–3 días al Delta"),
    StationConfig(81, "Concepción del Uruguay", "uruguay", alert=5.30, evacuation=6.30, travel_days="~1–2 días al Delta"),
    StationConfig(99, "Gualeguaychú", "uruguay", alert=3.50, evacuation=3.80, travel_days="~1 día al Delta"),
    StationConfig(84, "Boca Gualeguaychú", "uruguay", alert=2.90, evacuation=3.10, travel_days="~12–24 hs al Delta"),
    StationConfig(3280, "Nueva Palmira", "uruguay", note="dato horario", travel_days="en el día (frente al Delta)"),
    # Afluente cercano
    StationConfig(46, "Puerto Ruiz (Río Gualeguay)", "tributary", alert=4.50, evacuation=5.00, travel_days="en el día (afluente cercano)"),
    # Río de la Plata / Desembocadura (en vivo, refleja sudestadas)
    StationConfig(52, "San Fernando", "plata", alert=3.00, evacuation=3.50, travel_days="impacta en el Delta en horas"),
    StationConfig(85, "Buenos Aires (Río de la Plata)", "plata", alert=3.30, evacuation=3.90, travel_days="impacta en el Delta en horas"),
)


def http_get_json(url: str, timeout: int = 15) -> dict | list:
    """Realiza un GET HTTP y devuelve el JSON decodificado."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ParanacitoAlertBot/2.1"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_observations(series_id: int, days: int = 7) -> list[dict]:
    """Descarga y ordena cronológicamente las observaciones recientes de una serie del INA."""
    now_utc = datetime.now(timezone.utc)
    timestart = (now_utc - timedelta(days=days)).strftime("%Y-%m-%d")
    timeend = (now_utc + timedelta(days=1)).strftime("%Y-%m-%d")

    params = urllib.parse.urlencode({"timestart": timestart, "timeend": timeend})
    url = f"{INA_SERIES_BASE_URL}/{series_id}/observaciones?{params}"
    data = http_get_json(url)

    valid = [row for row in data if row.get("valor") is not None and row.get("timestart")]
    valid.sort(key=lambda r: r["timestart"])
    return valid


def parse_pna_datetime(raw: str) -> str | None:
    """Convierte fecha/hora de Prefectura ('28/DEC/26 - 1200') a ISO UTC."""
    m = re.search(r"(\d{1,2})/([A-Z]{3})/(\d{2,4})\s*-\s*(\d{2})(\d{2})", raw.upper())
    if not m:
        return None
    day, mon_str, yr_str, hh, mm = m.groups()
    month = PNA_MONTHS.get(mon_str)
    if not month:
        return None
    year = int(yr_str)
    if year < 100:
        year += 2000
    try:
        dt_arg = datetime(year, month, int(day), int(hh), int(mm), tzinfo=ARG_TZ)
    except ValueError:
        return None
    return dt_arg.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def fetch_prefectura_live() -> dict[int, list[dict]]:
    """Descarga la tabla en vivo de Prefectura Naval Argentina (actualizada cada 3-6 hs)."""
    headers = {"User-Agent": "ParanacitoAlertBot/2.2"}
    html = ""
    try:
        req = urllib.request.Request(PNA_ALTURAS_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
        print(f"Aviso: fallo URL primaria de Prefectura ({exc}); reintentando directo...", file=sys.stderr)
        try:
            ctx = ssl._create_unverified_context()
            req = urllib.request.Request(PNA_DIRECT_URL, headers=headers)
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ssl.SSLError) as fallback_exc:
            print(f"Aviso: no se pudo leer Prefectura en vivo: {fallback_exc}", file=sys.stderr)
            return {}

    parsed: dict[int, list[dict]] = {}
    for row_match in re.finditer(r"(?is)<tr\b[^>]*>(?:(?!</tr).)*?</tr>", html):
        row = row_match.group(0)
        port_m = re.search(r'(?is)<th[^>]*data-label="Puerto:"[^>]*>(.*?)</th>', row)
        if not port_m:
            continue
        port_name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", port_m.group(1))).strip().upper()
        series_id = PNA_PORT_TO_SERIES_ID.get(port_name)
        if not series_id:
            continue

        def extract_cell(label: str) -> str:
            cm = re.search(rf'(?is)data-label="{re.escape(label)}"[^>]*>(.*?)</td>', row)
            if not cm:
                return ""
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", cm.group(1))).strip()

        obs_list: list[dict] = []
        prev_val_str = extract_cell("Registro Anterior:").replace(",", ".")
        prev_dt_iso = parse_pna_datetime(extract_cell("Fecha Anterior:"))
        if prev_dt_iso:
            try:
                obs_list.append({"timestart": prev_dt_iso, "valor": float(prev_val_str)})
            except ValueError:
                pass

        cur_val_str = extract_cell("Ultimo Registro:").replace(",", ".")
        cur_dt_iso = parse_pna_datetime(extract_cell("Fecha Hora:"))
        if cur_dt_iso:
            try:
                obs_list.append({"timestart": cur_dt_iso, "valor": float(cur_val_str)})
            except ValueError:
                pass

        if obs_list:
            parsed[series_id] = obs_list

    return parsed


def merge_observations(ina_obs: list[dict], pna_obs: list[dict]) -> list[dict]:
    """Fusiona historial del INA con los últimos registros en vivo de Prefectura."""
    if not pna_obs:
        return ina_obs
    by_ts: dict[str, dict] = {row["timestart"]: row for row in ina_obs}
    for row in pna_obs:
        by_ts[row["timestart"]] = row
    merged = list(by_ts.values())
    merged.sort(key=lambda r: r["timestart"])
    return merged


def fetch_all_stations() -> tuple[list[dict], dict[int, list[dict]], bool]:
    """Descarga en paralelo INA + Prefectura en vivo y fusiona los datos más recientes."""
    all_ids = [MAIN_STATION_ID, *[s.series_id for s in UPSTREAM_STATIONS]]
    results: dict[int, list[dict]] = {}
    pna_live: dict[int, list[dict]] = {}

    with ThreadPoolExecutor(max_workers=7) as executor:
        pna_future = executor.submit(fetch_prefectura_live)
        futures = {
            executor.submit(fetch_observations, sid, 7 if sid == MAIN_STATION_ID else 4): sid
            for sid in all_ids
        }
        for future in as_completed(futures):
            sid = futures[future]
            try:
                results[sid] = future.result()
            except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
                print(f"Aviso: no se pudo leer serie {sid}: {exc}", file=sys.stderr)
                results[sid] = []
        try:
            pna_live = pna_future.result()
        except Exception as exc:
            print(f"Aviso: error al procesar Prefectura en vivo: {exc}", file=sys.stderr)

    for sid in all_ids:
        results[sid] = merge_observations(results.get(sid, []), pna_live.get(sid, []))

    return results.get(MAIN_STATION_ID, []), results, bool(pna_live)


def resolve_siga_inta_url() -> str | None:
    """Obtiene la URL vigente de datohorario desde urlserver.js de SIGA INTA."""
    req = urllib.request.Request(
        SIGA_URLSERVER_JS,
        headers={"User-Agent": "ParanacitoAlertBot/2.1"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        js = resp.read().decode("utf-8", errors="replace")
    m = re.search(r"^var\s+URL_MYSQL_DATO_HORARIO\s*=\s*['\"]([^'\"]+)['\"]", js, re.MULTILINE)
    if not m:
        return None
    endpoint = m.group(1).lstrip("/")
    return f"https://siga.inta.gob.ar/{endpoint}{SIGA_STATION_ID}"


def fetch_siga_inta() -> dict | None:
    """Consulta la estación automática SIGA INTA en Villa Paranacito (id 694, Cerro / Coop. Delta)."""
    try:
        try:
            rows = http_get_json(SIGA_INTA_URL, timeout=12)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            resolved_url = resolve_siga_inta_url()
            if not resolved_url or resolved_url == SIGA_INTA_URL:
                raise
            rows = http_get_json(resolved_url, timeout=12)
        if not isinstance(rows, list) or not rows:
            return None
        latest = rows[-1]
        rain_today = sum(float(r.get("precipitacion") or 0.0) for r in rows)
        raw_fecha = str(latest.get("fecha", ""))
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})", raw_fecha)
        time_label = f"{m.group(3)}/{m.group(2)} {m.group(4)}:{m.group(5)} hs" if m else raw_fecha
        return {
            "available": True,
            "temp": float(latest["temperatura"]) if latest.get("temperatura") is not None else None,
            "humidity": float(latest["humedad"]) if latest.get("humedad") is not None else None,
            "rain_today": rain_today,
            "time_label": time_label,
        }
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Aviso: no se pudo leer SIGA INTA (694): {exc}", file=sys.stderr)
        return None


def fetch_hidraulica_rain() -> dict | None:
    """Consulta la Red Pluviométrica de Hidráulica de Entre Ríos para Islas del Ibicuy."""
    try:
        data = http_get_json(HIDRAULICA_RAIN_URL, timeout=12)
        if not isinstance(data, dict):
            return None
        stations = []
        for code in HIDRAULICA_STATION_CODES:
            item = data.get(code)
            if not isinstance(item, dict):
                continue
            raw_rain = item.get("lluvia")
            if raw_rain is None or str(raw_rain).strip() == "":
                mm: float | None = None
            else:
                try:
                    mm = float(str(raw_rain).replace(",", "."))
                except ValueError:
                    mm = None
            stations.append({"name": str(item.get("nombre", code)), "mm": mm})
        if not stations:
            return None
        valid_mms = [s["mm"] for s in stations if s["mm"] is not None]
        return {
            "available": True,
            "stations": stations,
            "max_mm": max(valid_mms) if valid_mms else None,
        }
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ValueError, json.JSONDecodeError) as exc:
        print(f"Aviso: no se pudo leer Hidráulica Entre Ríos: {exc}", file=sys.stderr)
        return None


def fetch_weather() -> dict | None:
    """Consulta viento y lluvia actual + próximas 72 hs en Villa Paranacito (Open-Meteo)."""
    params = urllib.parse.urlencode(
        {
            "latitude": LAT,
            "longitude": LON,
            "current": "temperature_2m,precipitation,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
            "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation,precipitation_probability",
            "forecast_days": 3,
            "timezone": "America/Argentina/Buenos_Aires",
        }
    )
    try:
        return http_get_json(f"{OPEN_METEO_URL}?{params}", timeout=12)
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, ValueError, json.JSONDecodeError) as exc:
        print(f"Aviso: no se pudo leer clima de Open-Meteo: {exc}", file=sys.stderr)
        return None


def parse_iso_to_arg(iso_str: str) -> datetime:
    """Convierte un timestamp ISO UTC a hora local de Argentina (UTC-3)."""
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    return dt.astimezone(ARG_TZ)


def compass_from_degrees(deg: float) -> str:
    """Convierte grados meteorológicos en punto cardinal en español."""
    dirs = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]
    idx = round((deg % 360) / 45) % 8
    return dirs[idx]


def is_sudestada_wind(deg: float, speed: float, gusts: float) -> bool:
    """Detecta viento del cuadrante E/SE/S con intensidad capaz de frenar el desagüe."""
    from_se_quadrant = 90 <= (deg % 360) <= 200
    return from_se_quadrant and (speed >= 25 or gusts >= 40)


def analyze_weather(weather: dict | None) -> dict:
    """Resume clima actual, riesgo de sudestada y lluvia en próximas 24 hs y 48-72 hs."""
    if not weather or "current" not in weather:
        return {"available": False}

    cur = weather["current"]
    temp = float(cur.get("temperature_2m", 0.0))
    wind_speed = float(cur.get("wind_speed_10m", 0.0))
    wind_gusts = float(cur.get("wind_gusts_10m", 0.0))
    wind_deg = float(cur.get("wind_direction_10m", 0.0))
    wind_dir = compass_from_degrees(wind_deg)

    hourly = weather.get("hourly", {})
    times = hourly.get("time", [])
    h_speeds = hourly.get("wind_speed_10m", [])
    h_dirs = hourly.get("wind_direction_10m", [])
    h_gusts = hourly.get("wind_gusts_10m", [])
    h_rain = hourly.get("precipitation", [])
    h_prob = hourly.get("precipitation_probability", [])

    now_local = datetime.now(ARG_TZ).replace(tzinfo=None)
    limit_24h = now_local + timedelta(hours=24)
    limit_72h = now_local + timedelta(hours=72)

    rain_24h = 0.0
    rain_72h = 0.0
    prob_24h = 0
    prob_72h = 0
    max_se_speed = 0.0
    max_se_gusts = 0.0
    sudestada_24h = is_sudestada_wind(wind_deg, wind_speed, wind_gusts)
    sudestada_72h = sudestada_24h

    for i, t_str in enumerate(times):
        try:
            t = datetime.fromisoformat(t_str)
        except ValueError:
            continue
        if not (now_local <= t <= limit_72h):
            continue

        rain_val = float(h_rain[i]) if i < len(h_rain) and h_rain[i] is not None else 0.0
        prob_val = int(h_prob[i]) if i < len(h_prob) and h_prob[i] is not None else 0
        spd = float(h_speeds[i]) if i < len(h_speeds) and h_speeds[i] is not None else 0.0
        gst = float(h_gusts[i]) if i < len(h_gusts) and h_gusts[i] is not None else 0.0
        deg = float(h_dirs[i]) if i < len(h_dirs) and h_dirs[i] is not None else 0.0

        rain_72h += rain_val
        prob_72h = max(prob_72h, prob_val)
        is_se = is_sudestada_wind(deg, spd, gst)
        if is_se:
            sudestada_72h = True
            max_se_speed = max(max_se_speed, spd)
            max_se_gusts = max(max_se_gusts, gst)

        if t <= limit_24h:
            rain_24h += rain_val
            prob_24h = max(prob_24h, prob_val)
            if is_se:
                sudestada_24h = True

    strong_sudestada = max_se_speed >= 35 or max_se_gusts >= 50 or (
        is_sudestada_wind(wind_deg, wind_speed, wind_gusts) and (wind_speed >= 35 or wind_gusts >= 50)
    )

    return {
        "available": True,
        "temp": temp,
        "wind_speed": wind_speed,
        "wind_gusts": wind_gusts,
        "wind_dir": wind_dir,
        "rain_24h": rain_24h,
        "rain_72h": rain_72h,
        "prob_24h": prob_24h,
        "prob_72h": prob_72h,
        "sudestada_risk": sudestada_24h,
        "sudestada_72h": sudestada_72h,
        "strong_sudestada": strong_sudestada,
        "max_se_speed": max_se_speed,
        "max_se_gusts": max_se_gusts,
    }


def get_status_label(level: float) -> str:
    """Devuelve el estado según los umbrales oficiales de Prefectura en Villa Paranacito."""
    if level >= EVACUATION_LEVEL:
        return f"🚨 <b>EVACUACIÓN</b> (supera {EVACUATION_LEVEL:.2f} m)"
    if level >= ALERT_LEVEL:
        return f"⚠️ <b>ALERTA</b> (desde {ALERT_LEVEL:.2f} m)"
    if level <= LOW_WATER_LEVEL:
        return f"⬇️ <b>AGUAS BAJAS</b> (≤ {LOW_WATER_LEVEL:.2f} m)"
    return f"🟢 <b>NORMAL</b> (alerta desde {ALERT_LEVEL:.2f} m)"


def get_trend_label(current: float, previous: float | None) -> str:
    """Calcula la tendencia comparando con la medición anterior."""
    if previous is None:
        return "ℹ️ Sin dato previo para comparar"

    diff = current - previous
    if diff > 0.005:
        return f"📈 <b>CRECE</b> (+{diff:.2f} m respecto al dato anterior)"
    if diff < -0.005:
        return f"📉 <b>BAJA</b> ({diff:.2f} m respecto al dato anterior)"
    return "➡️ <b>ESTABLE</b> (sin cambios)"


def get_station_diff(obs: list[dict]) -> float | None:
    """Devuelve la variación reciente de una estación (últimas ~3h en alta frecuencia, o dato previo)."""
    if len(obs) < 2:
        return None
    latest = obs[-1]
    val = float(latest["valor"])
    prev_val = float(obs[-2]["valor"])
    if len(obs) >= 12:
        target_dt = parse_iso_to_arg(latest["timestart"]) - timedelta(hours=3)
        older = [o for o in obs[:-1] if parse_iso_to_arg(o["timestart"]) <= target_dt]
        if older:
            prev_val = float(older[-1]["valor"])
    return val - prev_val


def get_station_summary(cfg: StationConfig, obs: list[dict]) -> dict:
    """Extrae los datos estructurados de una estación para Telegram y HTML."""
    if not obs:
        return {
            "name": cfg.name,
            "group": cfg.group,
            "available": False,
            "state": "nodata",
            "color": "⚪",
            "color_class": "nodata",
            "arrow": "",
            "val_str": "sin datos",
            "diff_str": "",
            "threshold_text": "",
            "dt_str": "",
        }

    latest = obs[-1]
    val = float(latest["valor"])
    diff = get_station_diff(obs)

    if diff is not None and diff > 0.02:
        trend_arrow = "⬆️"
        diff_str = f"+{diff:.2f} m"
    elif diff is not None and diff < -0.02:
        trend_arrow = "⬇️"
        diff_str = f"{diff:.2f} m"
    else:
        trend_arrow = "➡️"
        diff_str = "sin cambios"

    state = "normal"
    threshold_text = ""
    if cfg.evacuation is not None and val >= cfg.evacuation:
        color = "🔴"
        color_class = "bad"
        state = "evac"
        threshold_text = f"🚨 En evacuación (≥ {cfg.evacuation:.2f} m)"
    elif cfg.alert is not None and val >= cfg.alert:
        color = "🔴"
        color_class = "bad"
        state = "alert"
        threshold_text = f"⚠️ En alerta (≥ {cfg.alert:.2f} m)"
    elif diff is not None and diff > 0.02:
        color = "🟡"
        color_class = "warn"
        if cfg.alert is not None:
            threshold_text = f"Alerta desde {cfg.alert:.2f} m"
    else:
        color = "🟢"
        color_class = "good"
        if cfg.alert is not None:
            threshold_text = f"Alerta desde {cfg.alert:.2f} m"

    dt_str = parse_iso_to_arg(latest["timestart"]).strftime("%d/%m %H:%M hs")
    if cfg.note:
        dt_str = f"{dt_str} • {cfg.note}"
    if cfg.travel_days:
        dt_str = f"{dt_str} • ⏱️ {cfg.travel_days}"

    return {
        "name": cfg.name,
        "group": cfg.group,
        "available": True,
        "state": state,
        "color": color,
        "color_class": color_class,
        "arrow": trend_arrow,
        "val_str": f"{val:.2f} m",
        "diff_str": diff_str,
        "threshold_text": threshold_text,
        "dt_str": dt_str,
    }


_TELEGRAM_SHORT_NAMES: dict[str, str] = {
    "Puerto Iguazú": "Pto. Iguazú",
    "Paso de los Libres": "P. de los Libres",
    "Monte Caseros": "M. Caseros",
    "Salto Grande (Embalse)": "S. Grande (Emb.)",
    "Salto Grande (Abajo)": "S. Grande (Abajo)",
    "Concepción del Uruguay": "C. del Uruguay",
    "Boca Gualeguaychú": "Boca Gchu.",
    "Nueva Palmira": "N. Palmira",
    "Puerto Ruiz (Río Gualeguay)": "Pto. Ruiz",
    "Buenos Aires (Río de la Plata)": "Bs. As.",
}


def format_station_line(cfg: StationConfig, obs: list[dict]) -> tuple[str, str]:
    """Formatea una estación para Telegram en 1 línea ultra compacta: color+flecha, nombre corto, altura y variación."""
    info = get_station_summary(cfg, obs)
    short_name = _TELEGRAM_SHORT_NAMES.get(cfg.name, cfg.name)
    if not info["available"]:
        return f"⚪ <b>{escape(short_name)}</b>: s/d", "nodata"

    latest = obs[-1]
    val = float(latest["valor"])
    diff = get_station_diff(obs)
    diff_txt = f"{diff:+.2f}" if (diff is not None and abs(diff) > 0.02) else "="

    line = f"{info['color']}{info['arrow']} <b>{escape(short_name)}</b>: {val:.2f} m ({diff_txt})"
    return line, info["state"]


def estimate_surge_risk(
    main_val: float,
    main_diff: float | None,
    all_obs: dict[int, list[dict]],
    upstream_states: dict[str, list[str]],
    wx: dict,
) -> tuple[str, str]:
    """Estima riesgo combinado de repunte ('Bajo', 'Medio', 'Alto') cruzando cuenca + clima."""
    score = 0
    reasons = []

    if main_val >= ALERT_LEVEL:
        score += 2
        reasons.append("río local ya en alerta/evacuación")
    if main_diff is not None and main_diff >= 0.05:
        score += 1
        reasons.append("tendencia en subida")

    high_up = len(upstream_states["evac"]) + len(upstream_states["alert"])
    if high_up >= 3:
        score += 2
        reasons.append("varias estaciones aguas arriba altas")
    elif high_up >= 1:
        score += 1
        reasons.append("alerta aguas arriba")

    # Vecinos directos y desembocadura subiendo
    for sid, label in ((45, "Ibicuy"), (3280, "Nueva Palmira"), (52, "San Fernando")):
        diff = get_station_diff(all_obs.get(sid, []))
        if diff is not None and diff >= 0.12:
            score += 1
            reasons.append(f"{label} subiendo")
            break

    if wx.get("available"):
        if wx["sudestada_risk"]:
            score += 2
            reasons.append("viento SE en próximas 24 hs")
        elif wx["sudestada_72h"]:
            score += 1
            reasons.append("viento SE en 48–72 hs")
        if wx["rain_72h"] >= 35:
            score += 1
            reasons.append(f"lluvia fuerte prevista ({wx['rain_72h']:.0f} mm en 72 hs)")

    if score >= 4:
        badge = "🔴 <b>ALTO</b>"
    elif score >= 2:
        badge = "🟡 <b>MEDIO</b>"
    else:
        badge = "🟢 <b>BAJO</b>"

    detail = ", ".join(reasons) if reasons else "sin señales de crecida ni sudestada"
    return badge, detail


def build_plain_summary(
    main_val: float,
    main_diff: float | None,
    upstream_states: dict[str, list[str]],
    wx: dict,
) -> str:
    """Arma un resumen claro en lenguaje cotidiano para leer rápido."""
    parts = []

    if main_val >= EVACUATION_LEVEL:
        parts.append("El agua superó el nivel de evacuación: hay que estar atentos a las indicaciones locales.")
    elif main_val >= ALERT_LEVEL:
        faltan = EVACUATION_LEVEL - main_val
        parts.append(f"El río está en nivel de alerta, a {faltan:.2f} m del nivel de evacuación.")
    elif main_val <= LOW_WATER_LEVEL:
        parts.append(f"El nivel en Villa Paranacito está en aguas bajas (≤ {LOW_WATER_LEVEL:.2f} m).")
    else:
        faltan = ALERT_LEVEL - main_val
        parts.append(f"El nivel en Villa Paranacito está normal (a {faltan:.2f} m del nivel de alerta).")

    if main_diff is not None and main_diff >= 0.05:
        parts.append(f"Viene subiendo (+{main_diff:.2f} m respecto al registro anterior).")
    elif main_diff is not None and main_diff > 0.005:
        parts.append(f"Leve repunte (+{main_diff:.2f} m respecto al registro anterior).")
    elif main_diff is not None and main_diff <= -0.05:
        parts.append(f"Viene bajando ({main_diff:.2f} m respecto al registro anterior).")
    elif main_diff is not None and main_diff < -0.005:
        parts.append(f"Leve descenso ({main_diff:.2f} m respecto al registro anterior).")

    high_up = len(upstream_states["evac"]) + len(upstream_states["alert"])
    if high_up > 0:
        high_names = set(upstream_states["evac"] + upstream_states["alert"])
        eta_hints = []
        if high_names & {"Concordia", "Concepción del Uruguay", "Gualeguaychú", "Boca Gualeguaychú"}:
            eta_hints.append("por el Uruguay (~1–3 días)")
        elif high_names & {"Paso de los Libres", "Monte Caseros"}:
            eta_hints.append("desde el alto Uruguay (~5–8 días)")
        if high_names & {"Rosario", "San Pedro"}:
            eta_hints.append("por el Paraná medio/bajo (~2–4 días)")
        elif "Santa Fe" in high_names:
            eta_hints.append("desde Santa Fe (~9–11 días)")
        if high_names & {"Puerto Iguazú", "Andresito"}:
            eta_hints.append("desde Iguazú (~18–20 días)")
        eta_text = f" Tiempos estimados de bajada: {'; '.join(eta_hints)}." if eta_hints else " Esa agua tarda días en bajar hacia el Delta."
        parts.append(
            f"Aguas arriba hay {high_up} estaciones en alerta/evacuación.{eta_text}"
        )
    else:
        parts.append("Las estaciones de arriba (Iguazú, Paraná, Uruguay y Salto Grande) están en valores normales.")

    if wx.get("available"):
        if wx["sudestada_risk"]:
            parts.append("Ojo con el viento del sudeste en las próximas 24 hs, que puede frenar el desagüe del río.")
        elif wx["sudestada_72h"]:
            parts.append("Se ve viento del sudeste entre 48 y 72 hs; conviene seguirlo de cerca.")
        else:
            parts.append("Sin sudestada prevista para los próximos 3 días.")

    return " ".join(parts)


def load_alert_state() -> dict:
    """Lee el estado previo de alertas urgentes para evitar mensajes repetidos."""
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_alert_state(
    state: dict,
    *,
    urgent_reason: str | None = None,
    main_val: float | None = None,
    slot: str | None = None,
    new_year_sent: bool = False,
    sent_flag_key: str | None = None,
    admin_alert_keys: list[str] | None = None,
) -> dict:
    """Actualiza el archivo de estado con el último envío programado y/o urgente."""
    updated = dict(state)
    if urgent_reason is not None and main_val is not None:
        updated["last_urgent_at"] = datetime.now(timezone.utc).isoformat()
        updated["last_reason"] = urgent_reason
        updated["last_level"] = main_val
    if slot is not None:
        updated["last_sent_slot"] = slot
    if new_year_sent:
        updated[NEW_YEAR_2027_STATE_KEY] = True
    if sent_flag_key:
        updated[sent_flag_key] = True
    if admin_alert_keys:
        admin_map = dict(updated.get("admin_alerts") or {})
        now_iso = datetime.now(timezone.utc).isoformat()
        for key in admin_alert_keys:
            admin_map[key] = now_iso
        updated["admin_alerts"] = admin_map
    try:
        STATE_FILE.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"Aviso: no se pudo guardar {STATE_FILE}: {exc}", file=sys.stderr)
    return updated


def should_send_window_notice(
    state: dict,
    state_key: str,
    start: datetime,
    end: datetime,
    now_arg: datetime | None = None,
) -> bool:
    """Devuelve True si corresponde enviar un aviso único dentro de una ventana horaria."""
    if state.get(state_key):
        return False
    current = now_arg or datetime.now(ARG_TZ)
    return start <= current < end


def should_send_new_year_greeting(state: dict, now_arg: datetime | None = None) -> bool:
    """Devuelve True si corresponde enviar el saludo único de Año Nuevo 2027."""
    return should_send_window_notice(
        state, NEW_YEAR_2027_STATE_KEY, NEW_YEAR_2027_START, NEW_YEAR_2027_END, now_arg=now_arg
    )


def is_in_urgent_cooldown(reason: str, main_val: float, state: dict) -> bool:
    """Evita repetir avisos urgentes dentro del cooldown salvo que empeore significativamente."""
    last_at_str = state.get("last_urgent_at")
    if not last_at_str:
        return False
    try:
        last_at = datetime.fromisoformat(last_at_str)
    except ValueError:
        return False

    elapsed = datetime.now(timezone.utc) - last_at
    if elapsed >= timedelta(hours=URGENT_COOLDOWN_HOURS):
        return False

    last_level = float(state.get("last_level", 0.0))
    crossed_evac = last_level < EVACUATION_LEVEL <= main_val
    jumped_more = (main_val - last_level) >= 0.08
    if crossed_evac or jumped_more:
        return False

    return True


def should_send_now(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    force: bool,
    state: dict,
) -> tuple[bool, str, bool, str | None]:
    """Devuelve (enviar, motivo, es_urgente, slot). De 08:00 a 00:00 envía cada 30 min en silencio; urgencias suenan siempre."""
    if force:
        return True, "envío manual o forzado", False, None

    now_arg = datetime.now(ARG_TZ)
    is_overnight = (now_arg.hour == 0 and now_arg.minute >= 25) or (1 <= now_arg.hour < 8)
    slot_min = 0 if now_arg.minute < 30 else 30
    current_slot = f"{now_arg.strftime('%Y-%m-%d %H')}:{slot_min:02d}"

    urgent_reason = ""
    main_val = float(main_obs[-1]["valor"]) if main_obs else 0.0

    if main_obs:
        prev = float(main_obs[-2]["valor"]) if len(main_obs) >= 2 else None
        diff = (main_val - prev) if prev is not None else 0.0

        if main_val >= EVACUATION_LEVEL and diff >= 0.02:
            urgent_reason = "nivel de evacuación en aumento"
        elif main_val >= ALERT_LEVEL and diff >= 0.03:
            urgent_reason = "nivel de alerta en aumento"
        elif diff >= 0.10:
            urgent_reason = "crecida rápida en Villa Paranacito"

    if not urgent_reason and not is_overnight:
        for sid, label in ((3280, "Nueva Palmira"), (52, "San Fernando"), (85, "Buenos Aires")):
            jump = get_station_diff(all_obs.get(sid, []))
            if jump is not None and jump >= 0.25:
                urgent_reason = f"subida rápida en {label} (+{jump:.2f} m)"
                break

    if not urgent_reason and wx.get("strong_sudestada"):
        if not is_overnight or main_val >= 2.00:
            urgent_reason = "pronóstico de sudestada fuerte"

    if urgent_reason and not is_in_urgent_cooldown(urgent_reason, main_val, state):
        return True, f"alerta urgente: {urgent_reason}", True, current_slot

    # Entre las 08:00 y las 00:00 ARG: reporte cada 30 min sin sonido (máximo 1 vez por ventana)
    if not is_overnight:
        if state.get("last_sent_slot") == current_slot:
            return False, f"ya enviado en la ventana {current_slot}", False, None
        return True, "reporte programado (cada 30 min en silencio)", False, current_slot

    return False, "horario nocturno (00:30–08:00) sin urgencias", False, None


def clean_hidraulica_names(stations: list[dict]) -> list[tuple[str, float | None]]:
    """Simplifica nombres de estaciones de Hidráulica manteniendo sufijo solo si hay duplicados."""
    abbrevs = {
        "Prefectura": "Pref.",
        "Puesto Caminero": "P. Caminero",
        "Comisaría": "Com.",
        "Destacamento": "Dest.",
    }
    parsed: list[tuple[str, str, float | None]] = []
    base_counts: dict[str, int] = {}
    for s in stations:
        raw = str(s.get("name", "")).strip()
        if " - " in raw:
            base, suffix = raw.split(" - ", 1)
            base, suffix = base.strip(), suffix.strip()
        else:
            base, suffix = raw, ""
        base_counts[base] = base_counts.get(base, 0) + 1
        parsed.append((base, suffix, s.get("mm")))

    result: list[tuple[str, float | None]] = []
    for base, suffix, mm in parsed:
        if suffix and base_counts.get(base, 0) > 1:
            short_suffix = abbrevs.get(suffix, suffix)
            label = f"{base} ({short_suffix})"
        else:
            label = base
        result.append((label, mm))
    return result


def format_hidraulica_summary(hid: dict | None) -> str:
    """Resume las lluvias registradas hoy en la red de Hidráulica (Islas del Ibicuy)."""
    if not hid or not hid.get("available"):
        return ""
    cleaned = clean_hidraulica_names(hid["stations"])
    valid = [(name, mm) for name, mm in cleaned if mm is not None]
    if not valid:
        return "Sin datos cargados hoy en Islas del Ibicuy"
    wet = [(name, mm) for name, mm in valid if mm > 0]
    if not wet:
        return "0 mm en Islas del Ibicuy"
    return ", ".join(f"{name}: {mm:.1f} mm" for name, mm in wet)


def build_service_delay_notice(
    main_obs: list[dict],
    pna_ok: bool,
    wx: dict | None = None,
) -> str | None:
    """Devuelve un aviso unificado si hay demora o caída en las fuentes oficiales."""
    reasons: list[str] = []
    if not pna_ok:
        reasons.append("página de Prefectura sin respuesta")
    if not main_obs:
        reasons.append("sin datos recientes de Villa Paranacito")
    else:
        try:
            last_dt = datetime.fromisoformat(main_obs[-1]["timestart"].replace("Z", "+00:00"))
            age_hours = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
            if age_hours > DATA_STALE_HOURS:
                reasons.append(f"sin lecturas nuevas hace {age_hours:.0f} hs")
        except (ValueError, KeyError):
            pass
    if wx is None:
        reasons.append("API de clima sin respuesta")
    if not reasons:
        return None
    detail = "; ".join(reasons)
    return f"Hay una demora en las fuentes oficiales ({detail}). Se actualizará automáticamente cuando se normalice."


def build_message(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    siga: dict | None = None,
    hid: dict | None = None,
    reason: str = "",
    pna_ok: bool = True,
) -> str:
    """Arma el mensaje completo compacto en HTML para Telegram (<= 4096 caracteres)."""
    if not main_obs:
        return (
            "🌊 <b>Reporte Villa Paranacito</b>\n\n"
            "❌ No se recibieron mediciones recientes desde la API del INA.\n"
            "Podés consultar manualmente en: https://alerta.ina.gob.ar/"
        )

    latest = main_obs[-1]
    previous = main_obs[-2] if len(main_obs) >= 2 else None
    current_val = float(latest["valor"])
    prev_val = float(previous["valor"]) if previous else None
    main_diff = (current_val - prev_val) if prev_val is not None else None
    latest_dt = parse_iso_to_arg(latest["timestart"])

    status = get_status_label(current_val)
    trend = get_trend_label(current_val, prev_val)

    recent_pairs = []
    recent_items = [
        f"{parse_iso_to_arg(o['timestart']).strftime('%d/%m %H')}h: <b>{float(o['valor']):.2f} m</b>"
        for o in main_obs[-4:]
    ]
    for i in range(0, len(recent_items), 2):
        recent_pairs.append("• " + " | ".join(recent_items[i : i + 2]))

    grouped_lines: dict[str, list[str]] = {"iguazu": [], "parana": [], "uruguay": [], "tributary": [], "plata": []}
    upstream_states: dict[str, list[str]] = {"evac": [], "alert": [], "normal": [], "nodata": []}

    for cfg in UPSTREAM_STATIONS:
        line, st = format_station_line(cfg, all_obs.get(cfg.series_id, []))
        grouped_lines[cfg.group].append(line)
        upstream_states[st].append(cfg.name)

    risk_badge, risk_detail = estimate_surge_risk(current_val, main_diff, all_obs, upstream_states, wx)
    summary = build_plain_summary(current_val, main_diff, upstream_states, wx)

    if wx.get("available"):
        plata_rising = any(
            (get_station_diff(all_obs.get(sid, [])) or 0.0) >= 0.08
            for sid in (52, 85)
        )
        if wx["sudestada_risk"]:
            peak_spd = max(wx["wind_speed"], wx["max_se_speed"])
            peak_gst = max(wx["wind_gusts"], wx["max_se_gusts"])
            motivo = f"viento {wx['wind_dir']} hasta {peak_spd:.0f} km/h, ráf. {peak_gst:.0f}"
            if plata_rising:
                motivo += " + Plata en alza"
            se_note = f"⚠️ <b>Sudestada</b> ({escape(motivo)})"
        elif wx["sudestada_72h"]:
            se_note = f"🟡 <b>Posible SE/S 48–72h</b> (ráf. {wx['max_se_gusts']:.0f} km/h)"
        else:
            se_note = "🟢 Sin sudestada (3 d)"

        weather_block = [
            f"🌬️ <b>Clima:</b> <b>{wx['temp']:.0f}°C</b> | Viento <b>{escape(wx['wind_dir'])} {wx['wind_speed']:.0f} km/h</b> (ráf. {wx['wind_gusts']:.0f}) | {se_note}",
            f"🌧️ <b>Lluvia:</b> 24h <b>{wx['rain_24h']:.1f} mm</b> ({wx['prob_24h']}%) | 72h <b>{wx['rain_72h']:.1f} mm</b> ({wx['prob_72h']}%)",
        ]
    else:
        weather_block = ["🌬️ <b>Clima:</b> sin datos meteorológicos disponibles."]

    if siga and siga.get("available"):
        t_txt = f"{siga['temp']:.1f}°C" if siga["temp"] is not None else "—"
        h_txt = f"{siga['humidity']:.0f}%" if siga["humidity"] is not None else "—"
        weather_block.append(
            f"📡 <b>INTA Cerro:</b> <b>{t_txt}</b> | HR <b>{h_txt}</b> | Lluvia hoy <b>{siga['rain_today']:.1f} mm</b> ({escape(siga['time_label'])})"
        )
    if hid and hid.get("available"):
        cleaned_hid = clean_hidraulica_names(hid["stations"])
        valid_hid = [(name.replace("Villa Paranacito", "VP"), mm) for name, mm in cleaned_hid if mm is not None]
        if valid_hid:
            hid_items = " | ".join(f"{escape(name)} {mm:.1f}" for name, mm in valid_hid)
            weather_block.append(f"💧 <b>Hidráulica ER (hoy):</b> {hid_items} mm")
        else:
            weather_block.append("💧 <b>Hidráulica ER (hoy):</b> sin datos cargados")

    now_arg = datetime.now(ARG_TZ).strftime("%d/%m/%Y %H:%M")
    header_extra = f" | ⚡ <i>{escape(reason)}</i>" if "urgente" in reason else ""

    lines = [
        f"🌊 <b>Villa Paranacito</b> — <code>{current_val:.2f} m</code>{header_extra}",
        f"🚦 {status} | 📊 {trend}",
        f"🧭 <b>Repunte 24–72h:</b> {risk_badge} ({escape(risk_detail)}) · Oficial: {latest_dt.strftime('%d/%m %H:%M')}h",
        f"💬 <b>Resumen:</b> {escape(summary)}",
        "",
        "📅 <b>Últimos registros:</b>",
        *recent_pairs,
        "",
        *weather_block,
        "",
        "🌲 <b>Iguazú:</b>",
        *grouped_lines["iguazu"],
        "🛰️ <b>Paraná:</b>",
        *grouped_lines["parana"],
        "🏞️ <b>Uruguay / S. Grande:</b>",
        *grouped_lines["uruguay"],
        "🌿 <b>Gualeguay:</b>",
        *grouped_lines["tributary"],
        "🌊 <b>Río de la Plata:</b>",
        *grouped_lines["plata"],
    ]
    delay_notice = build_service_delay_notice(main_obs, pna_ok, wx)
    if delay_notice:
        lines.extend(["", f"⏳ <i>{escape(delay_notice)}</i>"])
    lines.extend([
        "",
        f"<i>Auto: {now_arg}h (ARG) • Fuentes: PNA / INA / INTA SIGA / Hidráulica ER / AFE / DNOyL / Open-Meteo\n© 2026 Fabricio Agustín Sosa Leonetti</i>",
    ])
    text = "\n".join(lines)
    if len(text) > 4000:
        print(f"Advertencia: mensaje Telegram supera 4000 caracteres ({len(text)}); compactando espacios.", file=sys.stderr)
        text = re.sub(r"\n{2,}", "\n", text)
        text = re.sub(r" {2,}", " ", text)
    return text


def split_telegram_message(text: str, limit: int = 4096) -> list[str]:
    """Divide mensajes que superen el límite de 4096 caracteres de Telegram respetando saltos de línea."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            while len(line) > limit:
                chunks.append(line[:limit])
                line = line[limit:]
            current = line
    if current:
        chunks.append(current)
    return chunks


def send_telegram_message(token: str, chat_id: str, text: str, silent: bool = False) -> None:
    """Envía el mensaje a un chat de Telegram usando la Bot API."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    parts = split_telegram_message(text)
    for idx, part in enumerate(parts):
        body: dict = {
            "chat_id": chat_id,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": silent,
        }
        if idx == len(parts) - 1 and WEB_APP_URL:
            body["reply_markup"] = {
                "inline_keyboard": [[{"text": "🗺️ Ver mapa interactivo e histórico", "url": WEB_APP_URL}]]
            }
        payload = json.dumps(body).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if not result.get("ok"):
                raise RuntimeError(f"Error de Telegram API para chat {chat_id}: {result}")


def parse_chat_ids(raw: str) -> list[str]:
    """Permite uno o varios Chat IDs separados por coma."""
    return [cid.strip() for cid in raw.split(",") if cid.strip()]


def _fmt_comma(val: float, decimals: int = 2) -> str:
    """Formatea números con coma decimal (estilo rioplatense)."""
    return f"{val:.{decimals}f}".replace(".", ",")


def _status_dot_class(color_class: str) -> str:
    return {
        "bad": "bg-accent",
        "warn": "bg-warning",
        "good": "bg-success",
        "info": "bg-info",
    }.get(color_class, "bg-light-outline dark:bg-dark-outline")


def _render_station_card(info: dict) -> str:
    """Renderiza una tarjeta de estación centrada, fondo neutro (claro/oscuro) y pestaña izquierda por estado."""
    state = info.get("state", "nodata")
    dot_cls = {
        "evac": "bg-red-600 dark:bg-red-500",
        "alert": "bg-yellow-500 dark:bg-yellow-400",
        "normal": "bg-emerald-600 dark:bg-emerald-500",
    }.get(state, "bg-light-outline dark:bg-dark-outline")
    border_left_cls = {
        "evac": "border-l-4 border-l-red-600 dark:border-l-red-500",
        "alert": "border-l-4 border-l-yellow-500 dark:border-l-yellow-400",
        "normal": "border-l-4 border-l-emerald-600 dark:border-l-emerald-500",
    }.get(state, "border-l-4 border-l-light-outline dark:border-l-dark-outline")
    card_state_cls = "bg-light-surface-container-low dark:bg-dark-surface-container border-light-outline-variant dark:border-dark-outline-variant"

    if info["arrow"] == "⬆️":
        trend_icon = "trending_up"
        trend_text = "Creciendo"
        trend_cls = "text-red-600 dark:text-red-400"
    elif info["arrow"] == "⬇️":
        trend_icon = "trending_down"
        trend_text = "Bajando"
        trend_cls = "text-sky-700 dark:text-sky-400"
    elif info["arrow"] == "➡️":
        trend_icon = "trending_flat"
        trend_text = "Estable"
        trend_cls = "text-emerald-700 dark:text-emerald-400"
    else:
        trend_icon = "horizontal_rule"
        trend_text = "Sin dato"
        trend_cls = "text-light-on-surface-variant dark:text-dark-on-surface-variant"

    val_display = escape(info["val_str"].replace(".", ","))
    diff_display = escape(info["diff_str"].replace(".", ",")) if info["diff_str"] else ""
    diff_cls = (
        "text-red-600 dark:text-red-400"
        if state == "evac"
        else "text-yellow-700 dark:text-yellow-300"
        if state == "alert"
        else "text-light-on-surface-variant dark:text-dark-on-surface-variant"
    )
    diff_html = (
        f'<span class="font-mono text-mono-sm {diff_cls} ml-1 whitespace-nowrap">({diff_display})</span>'
        if diff_display
        else ""
    )
    sub_threshold = (
        f'<div class="font-body text-body-sm text-light-on-surface dark:text-dark-on-surface">{escape(info["threshold_text"])}</div>'
        if info.get("threshold_text")
        else ""
    )

    dt_parts = [p.strip() for p in info.get("dt_str", "").split("•") if p.strip()]
    if dt_parts:
        dt_spans = "".join(
            f'<span class="whitespace-nowrap">{escape(part)}</span>'
            for part in dt_parts
        )
        sub_dt = (
            f'<div class="flex flex-wrap items-center justify-center gap-x-2 gap-y-0.5 font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">'
            f'  {dt_spans}'
            f'</div>'
        )
    else:
        sub_dt = ""

    return (
        f'<div class="{card_state_cls} {border_left_cls} border rounded-md p-gutter-md flex flex-col items-center text-center gap-gutter-xs">'
        f'  <div class="flex items-center justify-center gap-gutter-xs font-title text-title-md text-light-on-surface dark:text-dark-on-surface">'
        f'    <span class="inline-block w-2.5 h-2.5 rounded-full {dot_cls} shrink-0" aria-hidden="true"></span>'
        f'    <span>{escape(info["name"])}</span>'
        f'  </div>'
        f'  <div class="inline-flex items-center justify-center gap-1 font-label text-label-sm {trend_cls}">'
        f'    <span class="material-symbols-outlined text-body-md" aria-hidden="true">{trend_icon}</span>'
        f'    <span>{trend_text}</span>'
        f'  </div>'
        f'  <div class="font-mono text-headline-md text-light-on-surface dark:text-dark-on-surface tabular-nums whitespace-nowrap">{val_display}{diff_html}</div>'
        f'  {sub_threshold}'
        f'  {sub_dt}'
        f'</div>'
    )


def _compute_period_deltas(obs: list[dict]) -> list[tuple[str, float | None]]:
    """Calcula la variación de altura en 24h, 48h y 72h respecto al último dato."""
    if len(obs) < 2:
        return [("Ayer", None), ("Hace 2 días", None), ("Hace 3 días", None)]
    latest_dt = parse_iso_to_arg(obs[-1]["timestart"])
    latest_val = float(obs[-1]["valor"])
    parsed = [(parse_iso_to_arg(o["timestart"]), float(o["valor"])) for o in obs[:-1]]

    results: list[tuple[str, float | None]] = []
    labels = {24: "Ayer", 48: "Hace 2 días", 72: "Hace 3 días"}
    for hours in (24, 48, 72):
        target_dt = latest_dt - timedelta(hours=hours)
        best_val = None
        best_err = timedelta(hours=9)
        for dt, val in parsed:
            err = abs(dt - target_dt)
            if err <= best_err:
                best_err = err
                best_val = val
        results.append((labels[hours], (latest_val - best_val) if best_val is not None else None))
    return results


def _format_freshness(latest_dt: datetime, now_dt: datetime) -> tuple[str, bool]:
    """Devuelve texto legible de antigüedad del dato y si está demorado (>= 36h)."""
    mins = max(0, int((now_dt - latest_dt).total_seconds() // 60))
    if mins < 60:
        return f"hace {mins} min • vigente", False
    hours = mins // 60
    if hours < 36:
        return f"hace {hours} h • vigente", False
    return f"hace {hours} h • demorado", True


def _render_evolution_svg(obs: list[dict], is_alert: bool, is_evac: bool) -> str:
    """Genera un gráfico SVG liviano con la evolución de los últimos 7 días y líneas de umbral."""
    if len(obs) < 2:
        return '<div class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant py-gutter-md text-center">Sin suficientes datos para graficar</div>'

    points = [(parse_iso_to_arg(o["timestart"]), float(o["valor"])) for o in obs]
    vals = [v for _, v in points]
    y_min = min(0.0, min(vals) - 0.25)
    y_max = max(3.0, EVACUATION_LEVEL + 0.35, max(vals) + 0.25)
    y_span = max(0.5, y_max - y_min)

    w, h = 640, 200
    pad_l, pad_r, pad_t, pad_b = 42, 16, 16, 26
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    t0 = points[0][0].timestamp()
    t1 = points[-1][0].timestamp()
    t_span = max(1.0, t1 - t0)

    def x_pos(dt: datetime) -> float:
        return pad_l + ((dt.timestamp() - t0) / t_span) * plot_w

    def y_pos(val: float) -> float:
        return pad_t + (1.0 - (val - y_min) / y_span) * plot_h

    coords = [(x_pos(dt), y_pos(val)) for dt, val in points]
    poly_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    area_pts = f"{coords[0][0]:.1f},{pad_t + plot_h:.1f} {poly_pts} {coords[-1][0]:.1f},{pad_t + plot_h:.1f}"

    stroke_col = "#E11D48" if is_evac else ("#B45309" if is_alert else "#0F5257")
    fill_col = "rgba(225,29,72,0.14)" if is_evac else ("rgba(180,83,9,0.14)" if is_alert else "rgba(15,82,87,0.14)")

    y_alert = y_pos(ALERT_LEVEL)
    y_evac = y_pos(EVACUATION_LEVEL)
    last_x, last_y = coords[-1]
    mid_dt = points[len(points) // 2][0]

    return (
        f'<svg viewBox="0 0 {w} {h}" class="w-full h-auto overflow-visible" role="img" aria-label="Evolución del nivel en los últimos días">'
        f'  <line x1="{pad_l}" y1="{y_evac:.1f}" x2="{w - pad_r}" y2="{y_evac:.1f}" stroke="#E11D48" stroke-width="1.2" stroke-dasharray="4 4" />'
        f'  <text x="{pad_l - 6}" y="{y_evac + 3:.1f}" text-anchor="end" fill="#E11D48" font-size="9" font-family="Space Mono, monospace">2,60</text>'
        f'  <line x1="{pad_l}" y1="{y_alert:.1f}" x2="{w - pad_r}" y2="{y_alert:.1f}" stroke="#B45309" stroke-width="1.2" stroke-dasharray="4 4" />'
        f'  <text x="{pad_l - 6}" y="{y_alert + 4:.1f}" text-anchor="end" fill="#B45309" font-size="9" font-family="Space Mono, monospace">2,30</text>'
        f'  <line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{w - pad_r}" y2="{pad_t + plot_h}" stroke="currentColor" stroke-opacity="0.2" stroke-width="1" />'
        f'  <polygon points="{area_pts}" fill="{fill_col}" />'
        f'  <polyline fill="none" stroke="{stroke_col}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{poly_pts}" />'
        f'  <circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="4.5" fill="{stroke_col}" />'
        f'  <text x="{pad_l}" y="{h - 6}" text-anchor="start" fill="currentColor" fill-opacity="0.65" font-size="10" font-family="Space Mono, monospace">{points[0][0].strftime("%d/%m")}</text>'
        f'  <text x="{pad_l + plot_w / 2:.1f}" y="{h - 6}" text-anchor="middle" fill="currentColor" fill-opacity="0.65" font-size="10" font-family="Space Mono, monospace">{mid_dt.strftime("%d/%m")}</text>'
        f'  <text x="{w - pad_r}" y="{h - 6}" text-anchor="end" fill="currentColor" fill-opacity="0.65" font-size="10" font-family="Space Mono, monospace">{points[-1][0].strftime("%d/%m %H:%M")}</text>'
        f'</svg>'
    )


def _render_history_block(
    history_obs: list[dict],
    fallback_obs: list[dict],
    is_alert: bool,
    is_evac: bool,
    now_dt: datetime,
) -> str:
    """Genera el bloque interactivo de histórico con selector 1D / 7D / 30D."""
    base_obs = history_obs if len(history_obs) >= 2 else fallback_obs
    if len(base_obs) < 2:
        return ""

    ranges = (("1d", "1D", 1), ("7d", "7D", 7), ("30d", "30D", 30))
    buttons_html = []
    panels_html = []

    for key, label, days in ranges:
        cutoff = now_dt - timedelta(days=days)
        sliced = [o for o in base_obs if parse_iso_to_arg(o["timestart"]) >= cutoff]
        if len(sliced) < 2:
            sliced = base_obs

        vals = [float(o["valor"]) for o in sliced]
        min_v, max_v, avg_v = min(vals), max(vals), sum(vals) / len(vals)
        svg = _render_evolution_svg(sliced, is_alert=is_alert, is_evac=is_evac)
        active = key == "7d"

        btn_cls = (
            "bg-light-primary text-light-on-primary dark:bg-dark-primary dark:text-dark-on-primary"
            if active
            else "bg-light-surface-container-lowest dark:bg-dark-surface-container-low text-light-on-surface-variant dark:text-dark-on-surface-variant border border-light-outline-variant dark:border-dark-outline-variant"
        )
        buttons_html.append(
            f'<button type="button" data-hist-btn="{key}" aria-pressed="{str(active).lower()}" '
            f'class="hist-tab px-gutter-sm py-gutter-xs rounded font-mono text-mono-sm transition-colors duration-state-change ease-state-change {btn_cls}">{label}</button>'
        )

        hidden_attr = "" if active else " hidden"
        panels_html.append(
            f'<div data-hist-panel="{key}"{hidden_attr} class="flex flex-col gap-gutter-sm">'
            f'  {svg}'
            f'  <div class="grid grid-cols-3 gap-gutter-sm">'
            f'    <div class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low rounded p-gutter-xs text-center">'
            f'      <span class="block font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Mínimo</span>'
            f'      <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface tabular-nums">{_fmt_comma(min_v)} m</span>'
            f'    </div>'
            f'    <div class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low rounded p-gutter-xs text-center">'
            f'      <span class="block font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Promedio</span>'
            f'      <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface tabular-nums">{_fmt_comma(avg_v)} m</span>'
            f'    </div>'
            f'    <div class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low rounded p-gutter-xs text-center">'
            f'      <span class="block font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Máximo</span>'
            f'      <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface tabular-nums">{_fmt_comma(max_v)} m</span>'
            f'    </div>'
            f'  </div>'
            f'</div>'
        )

    return (
        f'<div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-sm">'
        f'  <div class="flex flex-wrap items-center justify-between gap-gutter-sm">'
        f'    <div>'
        f'      <span class="font-title text-title-md text-light-on-surface dark:text-dark-on-surface">Histórico de Villa Paranacito</span>'
        f'      <span class="block font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Alerta 2,30 m • Evac. 2,60 m</span>'
        f'    </div>'
        f'    <div class="flex items-center gap-gutter-xs">{"".join(buttons_html)}</div>'
        f'  </div>'
        f'  {"".join(panels_html)}'
        f'</div>'
    )


def build_html_page(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    siga: dict | None = None,
    hid: dict | None = None,
    history_obs: list[dict] | None = None,
    pna_ok: bool = True,
) -> str:
    """Genera la página web estática (diseño Alerta Río — High-Contrast Hydro)."""
    now_dt = datetime.now(ARG_TZ)
    now_arg = now_dt.strftime("%d/%m/%Y %H:%M hs")

    emergency_banner_html = ""
    if main_obs:
        latest = main_obs[-1]
        previous = main_obs[-2] if len(main_obs) >= 2 else None
        current_val = float(latest["valor"])
        prev_val = float(previous["valor"]) if previous else None
        main_diff = (current_val - prev_val) if prev_val is not None else None
        latest_dt = parse_iso_to_arg(latest["timestart"])
        latest_dt_str = latest_dt.strftime("%d/%m %H:%M hs")
        freshness_txt, is_stale = _format_freshness(latest_dt, now_dt)

        if current_val >= EVACUATION_LEVEL:
            badge_cls = "bg-light-error-container text-light-on-error-container dark:bg-dark-error-container dark:text-dark-on-error-container"
            badge_icon = "emergency_home"
            status_text = f"Evacuación • ≥ {_fmt_comma(EVACUATION_LEVEL)} m"
            bar_fill_cls = "bg-accent"
            emergency_banner_html = (
                '<div role="alert" class="bg-light-error-container dark:bg-dark-error-container text-light-on-error-container dark:text-dark-on-error-container border border-accent/40 rounded-lg px-gutter-md py-gutter-md flex items-start gap-gutter-sm">'
                '  <span class="material-symbols-outlined text-headline-md shrink-0" aria-hidden="true">emergency_home</span>'
                '  <div class="flex flex-col gap-gutter-xs">'
                '    <span class="font-title text-title-md">Nivel de evacuación alcanzado en Villa Paranacito</span>'
                '    <span class="font-body text-body-sm">Seguir siempre las indicaciones oficiales de Prefectura Naval Argentina y Defensa Civil.</span>'
                '  </div>'
                '</div>'
            )
        elif current_val >= ALERT_LEVEL:
            badge_cls = "bg-yellow-300/45 text-yellow-950 dark:bg-yellow-400/20 dark:text-yellow-200"
            badge_icon = "warning"
            status_text = f"Alerta • ≥ {_fmt_comma(ALERT_LEVEL)} m"
            bar_fill_cls = "bg-yellow-500"
            emergency_banner_html = (
                '<div role="alert" class="bg-yellow-300/40 text-yellow-950 dark:bg-yellow-400/20 dark:text-yellow-200 border border-yellow-500/50 rounded-lg px-gutter-md py-gutter-md flex items-start gap-gutter-sm">'
                '  <span class="material-symbols-outlined text-headline-md shrink-0" aria-hidden="true">warning</span>'
                '  <div class="flex flex-col gap-gutter-xs">'
                '    <span class="font-title text-title-md">Nivel de alerta alcanzado en Villa Paranacito</span>'
                '    <span class="font-body text-body-sm">Mantener precaución y seguir los avisos de Prefectura Naval Argentina y Defensa Civil.</span>'
                '  </div>'
                '</div>'
            )
        elif current_val <= LOW_WATER_LEVEL:
            badge_cls = "bg-info-container text-on-info-container"
            badge_icon = "water_drop"
            status_text = f"Aguas bajas • ≤ {_fmt_comma(LOW_WATER_LEVEL)} m"
            bar_fill_cls = "bg-info"
        else:
            badge_cls = "bg-success-container text-on-success-container"
            badge_icon = "check_circle"
            status_text = f"Normal • Alerta {_fmt_comma(ALERT_LEVEL)} m"
            bar_fill_cls = "bg-light-primary dark:bg-dark-primary"

        if main_diff is None:
            trend_icon, trend_cls, trend_text = "horizontal_rule", "text-light-on-surface-variant dark:text-dark-on-surface-variant", "Sin dato previo"
        elif main_diff > 0.005:
            trend_icon, trend_cls, trend_text = "trending_up", "text-warning", f"Crece (+{_fmt_comma(main_diff)} m)"
        elif main_diff < -0.005:
            trend_icon, trend_cls, trend_text = "trending_down", "text-info", f"Baja ({_fmt_comma(main_diff)} m)"
        else:
            trend_icon, trend_cls, trend_text = "trending_flat", "text-success", "Estable"

        pct = max(0.0, min(100.0, (current_val / 4.0) * 100.0))
        deltas_html = "".join(
            f'<div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded p-gutter-sm flex flex-col items-center gap-gutter-xs">'
            f'  <span class="font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">{lbl}</span>'
            f'  <span class="font-mono text-mono-md {("text-warning" if d is not None and d > 0.02 else ("text-info" if d is not None and d < -0.02 else "text-light-on-surface dark:text-dark-on-surface"))} tabular-nums">{("+" if d > 0 else "") + _fmt_comma(d) + " m" if d is not None else "s/d"}</span>'
            f'</div>'
            for lbl, d in _compute_period_deltas(main_obs)
        )
        evolution_svg = _render_history_block(
            history_obs or main_obs,
            main_obs,
            is_alert=current_val >= ALERT_LEVEL,
            is_evac=current_val >= EVACUATION_LEVEL,
            now_dt=now_dt,
        )
        recent_obs = main_obs[-4:]
        history_tiles = []
        for idx, obs_item in enumerate(recent_obs):
            is_last = idx == len(recent_obs) - 1
            tile_bg = (
                "bg-light-secondary-container dark:bg-dark-secondary-container"
                if is_last
                else "bg-light-surface-container-low dark:bg-dark-surface-container"
            )
            tile_txt = (
                "text-light-on-secondary-container dark:text-dark-on-secondary-container"
                if is_last
                else "text-light-on-surface dark:text-dark-on-surface"
            )
            tile_sub = (
                "text-light-on-secondary-container dark:text-dark-on-secondary-container opacity-80"
                if is_last
                else "text-light-on-surface-variant dark:text-dark-on-surface-variant"
            )
            dt_lbl = parse_iso_to_arg(obs_item["timestart"]).strftime("%d/%m %H:%M")
            val_lbl = _fmt_comma(float(obs_item["valor"]))
            history_tiles.append(
                f'<div class="{tile_bg} rounded p-gutter-sm flex flex-col items-center gap-gutter-xs">'
                f'  <span class="font-mono text-mono-sm {tile_sub} tabular-nums">{dt_lbl}</span>'
                f'  <span class="font-mono text-mono-md {tile_txt} tabular-nums">{val_lbl} m</span>'
                f'</div>'
            )
        history_html = "".join(history_tiles)
        wa_text = (
            f"🌊 Villa Paranacito: {_fmt_comma(current_val)} m "
            f"({status_text} • {trend_text}) — {latest_dt_str}."
        )
    else:
        current_val = 0.0
        main_diff = None
        latest_dt_str = "Sin datos recientes"
        freshness_txt, is_stale = "sin datos", True
        badge_cls = "bg-light-surface-container dark:bg-dark-surface-container text-light-on-surface-variant dark:text-dark-on-surface-variant"
        badge_icon = "help"
        status_text = "Sin datos del INA"
        bar_fill_cls = "bg-light-outline dark:bg-dark-outline"
        trend_icon, trend_cls, trend_text = "horizontal_rule", "text-light-on-surface-variant dark:text-dark-on-surface-variant", "—"
        pct = 0.0
        deltas_html = ""
        evolution_svg = ""
        history_html = '<div class="col-span-2 sm:col-span-4 font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant text-center py-gutter-sm">Sin registros recientes</div>'
        wa_text = "🌊 Alerta Río Villa Paranacito — Monitor en vivo"

    wa_share_url = f"https://wa.me/?text={urllib.parse.quote(wa_text + ' https://fsosaleonetti.github.io/paranacito-bot/')}"
    freshness_cls = "text-warning" if is_stale else "text-success"

    grouped_cards: dict[str, list[str]] = {"iguazu": [], "parana": [], "uruguay": [], "tributary": [], "plata": []}
    upstream_states: dict[str, list[str]] = {"evac": [], "alert": [], "normal": [], "nodata": []}

    main_color_hex = (
        "#DC2626"
        if main_obs and current_val >= EVACUATION_LEVEL
        else "#EAB308"
        if main_obs and current_val >= ALERT_LEVEL
        else "#0369A1"
        if main_obs and current_val <= LOW_WATER_LEVEL
        else "#16A34A"
        if main_obs
        else "#74777F"
    )
    map_markers: list[dict] = [
        {
            "id": 43,
            "name": "Villa Paranacito",
            "lat": STATION_COORDS[43][0],
            "lon": STATION_COORDS[43][1],
            "val": f"{_fmt_comma(current_val)} m" if main_obs else "sin datos",
            "status": status_text,
            "trend": trend_text,
            "dt": latest_dt_str,
            "color": main_color_hex,
            "main": True,
        }
    ]
    state_hex = {"evac": "#DC2626", "alert": "#EAB308", "normal": "#16A34A", "nodata": "#74777F"}

    for cfg in UPSTREAM_STATIONS:
        info = get_station_summary(cfg, all_obs.get(cfg.series_id, []))
        upstream_states[info["state"]].append(cfg.name)
        grouped_cards[cfg.group].append(_render_station_card(info))
        if cfg.series_id in STATION_COORDS:
            lat, lon = STATION_COORDS[cfg.series_id]
            map_markers.append(
                {
                    "id": cfg.series_id,
                    "name": info["name"],
                    "lat": lat,
                    "lon": lon,
                    "val": info["val_str"].replace(".", ","),
                    "status": info["threshold_text"] or "Sin alerta",
                    "trend": info["diff_str"].replace(".", ","),
                    "dt": info["dt_str"],
                    "color": state_hex.get(info["state"], "#74777F"),
                    "main": False,
                }
            )
    map_markers_json = json.dumps(map_markers, ensure_ascii=False).replace("</", "<\\/")
    if CARTO_API_KEY:
        tile_url = f"https://{{s}}.basemaps.cartocdn.com/rastertiles/voyager/{{z}}/{{x}}/{{y}}{{r}}.png?key={urllib.parse.quote(CARTO_API_KEY)}"
        tile_attr = "&copy; OpenStreetMap contributors, &copy; CARTO"
    else:
        tile_url = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        tile_attr = "&copy; OpenStreetMap contributors"

    risk_badge_raw, risk_detail = estimate_surge_risk(current_val, main_diff, all_obs, upstream_states, wx)
    if "ALTO" in risk_badge_raw:
        risk_pill_cls = "bg-light-error-container text-light-on-error-container dark:bg-dark-error-container dark:text-dark-on-error-container"
        risk_icon = "warning"
        risk_label = "Alto"
    elif "MEDIO" in risk_badge_raw:
        risk_pill_cls = "bg-warning-container text-on-warning-container"
        risk_icon = "schedule"
        risk_label = "Medio"
    else:
        risk_pill_cls = "bg-success-container text-on-success-container"
        risk_icon = "verified_user"
        risk_label = "Bajo"

    summary = build_plain_summary(current_val, main_diff, upstream_states, wx) if main_obs else "Sin datos oficiales del INA en este momento."

    # Clima y Sudestada
    if wx.get("available"):
        plata_rising = any((get_station_diff(all_obs.get(sid, [])) or 0.0) >= 0.08 for sid in (52, 85))
        if wx["sudestada_risk"]:
            se_badge_cls = "bg-light-error-container text-light-on-error-container dark:bg-dark-error-container dark:text-dark-on-error-container"
            se_badge_txt = "Riesgo de sudestada hoy"
            peak_spd = max(wx["wind_speed"], wx["max_se_speed"])
            peak_gst = max(wx["wind_gusts"], wx["max_se_gusts"])
            se_note = f"Viento del {wx['wind_dir']} hasta {peak_spd:.0f} km/h (ráf. {peak_gst:.0f} km/h)"
            if plata_rising:
                se_note += " + Río de la Plata en alza"
        elif wx["sudestada_72h"]:
            se_badge_cls = "bg-warning-container text-on-warning-container"
            se_badge_txt = "Posible SE/S en 48–72 hs"
            se_note = f"Ráfagas previstas del SE/S de hasta {wx['max_se_gusts']:.0f} km/h en 48–72 hs"
        else:
            se_badge_cls = "bg-success-container text-on-success-container"
            se_badge_txt = "Sin sudestada (3 días)"
            se_note = ""

        wx_now_main = f"{wx['temp']:.0f}°C • {escape(wx['wind_dir'])} {wx['wind_speed']:.0f} km/h"
        wx_now_sub = f"Ráfagas {wx['wind_gusts']:.0f} km/h"
        wx_rain_main = f"{_fmt_comma(wx['rain_24h'], 1)} mm / {_fmt_comma(wx['rain_72h'], 1)} mm"
        wx_rain_sub = f"Prob. máx. {max(wx['prob_24h'], wx['prob_72h'])}%"
    else:
        se_badge_cls = "bg-light-surface-container dark:bg-dark-surface-container text-light-on-surface-variant dark:text-dark-on-surface-variant"
        se_badge_txt = "Sin datos meteo"
        se_note = ""
        wx_now_main, wx_now_sub = "Sin datos", "Open-Meteo no disponible"
        wx_rain_main, wx_rain_sub = "—", "—"

    if siga and siga.get("available"):
        t_txt = f"{_fmt_comma(siga['temp'], 1)}°C" if siga["temp"] is not None else "—"
        h_txt = f"{siga['humidity']:.0f}%" if siga["humidity"] is not None else "—"
        siga_main = f"{t_txt} • {h_txt} HR"
        siga_sub = f"Lluvia hoy: {_fmt_comma(siga['rain_today'], 1)} mm"
    else:
        siga_main = "No disponible"
        siga_sub = "INTA SIGA (Cerro)"

    hid_block = ""
    if hid and hid.get("available"):
        max_mm = hid.get("max_mm")
        max_badge = f"Máx. hoy: {_fmt_comma(max_mm, 1)} mm" if max_mm is not None else "Máx. hoy: s/d"
        cleaned_hid = clean_hidraulica_names(hid["stations"])
        valid_hid = [(name, mm) for name, mm in cleaned_hid if mm is not None]
        display_hid = valid_hid if valid_hid else cleaned_hid
        rain_cards = "".join(
            f'<div class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low rounded p-gutter-sm flex flex-col gap-gutter-xs">'
            f'  <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">{escape(name)}</span>'
            f'  <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface tabular-nums">{f"{_fmt_comma(mm, 1)} mm" if mm is not None else "s/d"}</span>'
            f'</div>'
            for name, mm in display_hid
        )
        hid_block = (
            f'<div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-sm">'
            f'  <div class="flex flex-wrap items-center justify-between gap-gutter-sm">'
            f'    <div class="flex items-center gap-gutter-sm">'
            f'      <span class="material-symbols-outlined text-title-md text-info" aria-hidden="true">rainy</span>'
            f'      <span class="font-title text-title-md text-light-on-surface dark:text-dark-on-surface">Red Pluviométrica Hidráulica ER (Islas del Ibicuy)</span>'
            f'    </div>'
            f'    <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface tabular-nums">{escape(max_badge)}</span>'
            f'  </div>'
            f'  <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-gutter-sm">{rain_cards}</div>'
            f'</div>'
        )

    se_note_html = (
        f'<p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">{escape(se_note)}.</p>'
        if se_note
        else ""
    )

    delay_notice = build_service_delay_notice(main_obs, pna_ok, wx)
    service_delay_banner_html = (
        '<div role="status" class="bg-warning-container text-on-warning-container border border-warning/30 rounded-lg px-gutter-md py-gutter-sm flex items-center gap-gutter-sm mb-gutter-sm">'
        '  <span class="material-symbols-outlined text-title-md shrink-0" aria-hidden="true">schedule</span>'
        f'  <span class="font-body text-body-sm sm:text-body-md leading-relaxed">{escape(delay_notice)}</span>'
        '</div>'
        if delay_notice
        else ""
    )

    new_year_banner_html = (
        '<div id="newYearBanner" role="status" class="hidden bg-light-secondary-container dark:bg-dark-secondary-container text-light-on-secondary-container dark:text-dark-on-secondary-container border border-light-primary/30 dark:border-dark-primary/30 rounded-lg px-gutter-md py-gutter-md flex items-start justify-between gap-gutter-sm mb-gutter-sm">'
        f'  <span class="font-body text-body-sm sm:text-body-md leading-relaxed">{escape(NEW_YEAR_2027_WEB_MSG)}</span>'
        '  <button id="newYearBannerClose" type="button" aria-label="Cerrar mensaje de Año Nuevo" class="shrink-0 p-1 rounded-sm hover:bg-black/10 dark:hover:bg-white/10 transition-colors">'
        '    <span class="material-symbols-outlined text-title-md" aria-hidden="true">close</span>'
        '  </button>'
        '</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="strict-origin-when-cross-origin">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' https://cdn.tailwindcss.com https://unpkg.com; style-src 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com; font-src https://fonts.gstatic.com; img-src 'self' data: https://*.basemaps.cartocdn.com https://tile.openstreetmap.org; connect-src https://abacus.jasoncameron.dev; base-uri 'none'; form-action 'none';">
  <meta name="author" content="Fabricio Agustín Sosa Leonetti">
  <link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>🌊</text></svg>">
  <title>Alerta Río — Villa Paranacito</title>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" crossorigin="">
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" crossorigin=""></script>
  <script src="https://cdn.tailwindcss.com?plugins=forms,container-queries"></script>
  <script>
    tailwind.config = {{
      darkMode: 'class',
      theme: {{
        extend: {{
          colors: {{
            'accent': '#E11D48',
            'success': '#15803D',
            'on-success': '#FFFFFF',
            'success-container': '#DCFCE7',
            'on-success-container': '#14532D',
            'warning': '#B45309',
            'on-warning': '#FFFFFF',
            'warning-container': '#FEF3C7',
            'on-warning-container': '#78350F',
            'info': '#0369A1',
            'on-info': '#FFFFFF',
            'info-container': '#E0F2FE',
            'on-info-container': '#0C4A6E',
            'light-primary': '#003A3E',
            'light-on-primary': '#FFFFFF',
            'light-primary-container': '#0F5257',
            'light-on-primary-container': '#E0F7F8',
            'light-secondary': '#4D6264',
            'light-on-secondary': '#FFFFFF',
            'light-secondary-container': '#D0E7E9',
            'light-on-secondary-container': '#1F3436',
            'light-error': '#BA1A1A',
            'light-error-container': '#FFDAD6',
            'light-on-error-container': '#93000A',
            'light-surface': '#F4FAFA',
            'light-surface-container-lowest': '#FFFFFF',
            'light-surface-container-low': '#EFF5F5',
            'light-surface-container': '#E9EFEF',
            'light-surface-container-high': '#E3E9E9',
            'light-on-surface': '#161D1D',
            'light-on-surface-variant': '#404849',
            'light-outline': '#707979',
            'light-outline-variant': '#BFC8C9',
            'dark-primary': '#96D0D6',
            'dark-on-primary': '#00363A',
            'dark-primary-container': '#0F5257',
            'dark-on-primary-container': '#E0F7F8',
            'dark-secondary-container': '#384D4F',
            'dark-on-secondary-container': '#D0E7E9',
            'dark-error': '#FFB4AB',
            'dark-error-container': '#93000A',
            'dark-on-error-container': '#FFDAD6',
            'dark-surface': '#0E1415',
            'dark-surface-container-lowest': '#090F10',
            'dark-surface-container-low': '#161D1D',
            'dark-surface-container': '#1A2121',
            'dark-surface-container-high': '#252B2B',
            'dark-on-surface': '#DEE4E4',
            'dark-on-surface-variant': '#BFC8C9',
            'dark-outline': '#899293',
            'dark-outline-variant': '#404849'
          }},
          borderRadius: {{
            'sm': '4px', 'DEFAULT': '8px', 'md': '8px', 'lg': '12px', 'xl': '16px', 'full': '9999px'
          }},
          spacing: {{
            'gutter-xs': '4px', 'gutter-sm': '8px', 'gutter-md': '16px', 'gutter-lg': '24px', 'gutter-xl': '32px'
          }},
          fontFamily: {{
            'display': ['"Space Grotesk"', 'sans-serif'],
            'headline': ['"Space Grotesk"', 'sans-serif'],
            'title': ['"Space Grotesk"', 'sans-serif'],
            'body': ['"Instrument Sans"', 'sans-serif'],
            'label': ['"Instrument Sans"', 'sans-serif'],
            'mono': ['"Space Mono"', 'monospace']
          }},
          fontSize: {{
            'display-lg': ['56px', {{ lineHeight: '60px', letterSpacing: '-1.5px', fontWeight: '700' }}],
            'display-lg-mobile': ['32px', {{ lineHeight: '36px', letterSpacing: '-0.75px', fontWeight: '700' }}],
            'headline-lg': ['28px', {{ lineHeight: '34px', letterSpacing: '-0.5px', fontWeight: '700' }}],
            'headline-md': ['20px', {{ lineHeight: '26px', letterSpacing: '-0.25px', fontWeight: '600' }}],
            'title-md': ['16px', {{ lineHeight: '22px', letterSpacing: '0px', fontWeight: '600' }}],
            'body-md': ['15px', {{ lineHeight: '22px', letterSpacing: '0px', fontWeight: '400' }}],
            'body-sm': ['13px', {{ lineHeight: '19px', letterSpacing: '0px', fontWeight: '400' }}],
            'label-lg': ['14px', {{ lineHeight: '20px', letterSpacing: '0px', fontWeight: '600' }}],
            'label-sm': ['12px', {{ lineHeight: '16px', letterSpacing: '0.2px', fontWeight: '600' }}],
            'mono-md': ['15px', {{ lineHeight: '20px', letterSpacing: '0px', fontWeight: '700' }}],
            'mono-sm': ['12px', {{ lineHeight: '16px', letterSpacing: '0px', fontWeight: '400' }}]
          }},
          transitionDuration: {{ 'state-change': '120ms', 'surface-enter': '220ms' }},
          transitionTimingFunction: {{ 'state-change': 'ease-out', 'surface-enter': 'cubic-bezier(0.2, 0, 0, 1)' }}
        }}
      }}
    }};
  </script>
  <link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@600;700&display=swap" rel="stylesheet">
  <link href="https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;600&display=swap" rel="stylesheet">
  <link href="https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&display=swap" rel="stylesheet">
  <link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=block" rel="stylesheet">
  <style>
    .material-symbols-outlined {{ display: inline-block; width: 1em; height: 1em; line-height: 1 !important; box-sizing: content-box; overflow: hidden; white-space: nowrap; direction: ltr; vertical-align: middle; }}
    [hidden] {{ display: none !important; }}
  </style>
  <script>
    (function() {{
      try {{
        var saved = localStorage.getItem("theme");
        var prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
        if (saved === "dark" || (saved === null && prefersDark)) {{
          document.documentElement.classList.add("dark");
        }}
      }} catch (e) {{}}
    }})();
  </script>
</head>
<body class="bg-light-surface dark:bg-dark-surface text-light-on-surface dark:text-dark-on-surface font-body antialiased">
  <div class="min-h-screen w-full flex flex-col">

    <!-- Sticky Top Command Bar (solo fija en pantallas grandes para no quitar espacio en mobile) -->
    <header class="sm:sticky sm:top-0 z-30 bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest border-b border-light-outline-variant dark:border-dark-outline-variant">
      <div class="max-w-[1200px] mx-auto px-gutter-md lg:px-gutter-lg py-gutter-sm sm:py-gutter-md flex flex-wrap items-center justify-between gap-gutter-sm sm:gap-gutter-md">
        <div class="flex items-center gap-gutter-sm sm:gap-gutter-md min-w-0">
          <div class="w-9 h-9 sm:w-10 sm:h-10 rounded-sm bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary flex items-center justify-center shrink-0">
            <span class="material-symbols-outlined text-headline-md" aria-hidden="true">waves</span>
          </div>
          <div class="flex flex-col min-w-0">
            <div class="flex items-center gap-gutter-sm">
              <h1 class="font-headline text-title-md sm:text-headline-md text-light-on-surface dark:text-dark-on-surface truncate">Alerta Río — Villa Paranacito</h1>
            </div>
            <span class="font-mono text-[11px] sm:text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">Actualizado: {escape(now_arg)} (ARG)</span>
            <span class="font-body text-[12px] text-light-on-surface-variant dark:text-dark-on-surface-variant">Desarrollado por Fabricio Agustín Sosa Leonetti</span>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-gutter-xs sm:gap-gutter-sm">
          <span role="status" class="hidden sm:inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-full {badge_cls} font-label text-label-sm whitespace-nowrap">
            <span class="material-symbols-outlined text-label-lg" aria-hidden="true">{badge_icon}</span>
            <span>{escape(status_text)}</span>
          </span>
          <span class="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm sm:px-gutter-md py-gutter-xs sm:py-gutter-sm rounded-sm bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface dark:text-dark-on-surface font-label text-label-sm tabular-nums whitespace-nowrap">
            <span class="material-symbols-outlined text-title-md" aria-hidden="true">visibility</span>
            <span><span id="visitCount">...</span> visitas</span>
          </span>
          <a id="waShareBtn" data-wa-base="{escape(wa_text)}" href="{wa_share_url}" target="_blank" rel="noopener" class="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm sm:px-gutter-md py-gutter-xs sm:py-gutter-sm rounded-sm bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface dark:text-dark-on-surface font-label text-label-sm transition-colors duration-state-change ease-state-change hover:bg-light-surface-container-low dark:hover:bg-dark-surface-container whitespace-nowrap">
            <span class="material-symbols-outlined text-title-md" aria-hidden="true">share</span>
            <span>Compartir</span>
          </a>
          <button id="themeToggle" type="button" aria-label="Cambiar modo de color" aria-pressed="false" class="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm sm:px-gutter-md py-gutter-xs sm:py-gutter-sm rounded-sm bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface dark:text-dark-on-surface font-label text-label-sm transition-colors duration-state-change ease-state-change hover:bg-light-surface-container-low dark:hover:bg-dark-surface-container whitespace-nowrap">
            <span id="themeIcon" class="material-symbols-outlined text-title-md" aria-hidden="true">dark_mode</span>
            <span id="themeLabel">Modo oscuro</span>
          </button>
        </div>
      </div>
    </header>

    <div class="max-w-[1200px] w-full mx-auto px-gutter-md lg:px-gutter-lg pt-gutter-md empty:hidden">{new_year_banner_html}{service_delay_banner_html}{emergency_banner_html}</div>

    <!-- Main Two-Column Command Bento -->
    <main class="flex-1 w-full max-w-[1200px] mx-auto px-gutter-md lg:px-gutter-lg py-gutter-md sm:py-gutter-lg grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg sm:gap-gutter-xl items-start">

      <!-- Left Column (7 cols): Hero Gauge + History + Weather & Sensors -->
      <div class="lg:col-span-7 flex flex-col gap-gutter-lg sm:gap-gutter-xl">

        <!-- Hero Gauge Card -->
        <section class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant rounded p-gutter-md sm:p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
            <span role="status" class="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-full {badge_cls} font-label text-label-sm sm:text-label-lg shrink-0 whitespace-nowrap">
              <span class="material-symbols-outlined text-title-md" aria-hidden="true">{badge_icon}</span>
              <span>{escape(status_text)}</span>
            </span>
            <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">INA ID 43 • Prefectura en vivo</span>
          </div>

          <div class="flex flex-wrap items-start sm:items-end justify-between gap-gutter-sm sm:gap-gutter-md">
            <div>
              <span class="font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Altura actual en Villa Paranacito</span>
              <h2 class="font-display text-display-lg-mobile lg:text-display-lg text-light-on-surface dark:text-dark-on-surface tabular-nums">{_fmt_comma(current_val)} m</h2>
            </div>
            <div class="flex flex-col items-start sm:items-end gap-gutter-xs">
              <div class="flex items-center gap-gutter-xs {trend_cls} font-label text-label-lg whitespace-nowrap">
                <span class="material-symbols-outlined text-headline-md" aria-hidden="true">{trend_icon}</span>
                <span class="tabular-nums">{escape(trend_text)}</span>
              </div>
              <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">
                Dato oficial: {escape(latest_dt_str)} • <span class="{freshness_cls} font-semibold whitespace-nowrap">{escape(freshness_txt)}</span>
              </span>
            </div>
          </div>

          <!-- Threshold Progress Bar -->
          <div class="flex flex-col gap-gutter-xs">
            <div class="relative h-3 w-full rounded-full bg-light-surface-container dark:bg-dark-surface-container-high overflow-hidden">
              <div class="h-full rounded-full {bar_fill_cls}" style="width: {pct:.1f}%;"></div>
              <div class="absolute top-0 bottom-0 w-0.5 bg-warning" style="left: 57.5%;"></div>
              <div class="absolute top-0 bottom-0 w-0.5 bg-accent" style="left: 65.0%;"></div>
            </div>
            <div class="flex items-center justify-between gap-gutter-xs font-mono text-[11px] sm:text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">
              <span class="whitespace-nowrap">0,00 m</span>
              <span class="text-warning whitespace-nowrap">2,30 Alerta</span>
              <span class="text-light-error dark:text-dark-error whitespace-nowrap">2,60 Evac.</span>
              <span class="whitespace-nowrap">4,00 m</span>
            </div>
          </div>

          <!-- 24h / 48h / 72h Period Deltas -->
          <div class="flex flex-col gap-gutter-xs">
            <div class="grid grid-cols-3 gap-gutter-sm">{deltas_html}</div>
            <p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant text-center">Cuánto cambió el nivel en los últimos días.</p>
          </div>

          <!-- Surge Risk + Plain Summary -->
          <div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-xs">
            <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
              <span class="font-title text-title-md text-light-on-surface dark:text-dark-on-surface">Riesgo de repunte (24–72 hs)</span>
              <span class="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-full {risk_pill_cls} font-label text-label-sm shrink-0 whitespace-nowrap">
                <span class="material-symbols-outlined text-label-lg" aria-hidden="true">{risk_icon}</span>
                <span>{risk_label}</span>
              </span>
            </div>
            <p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">{escape(risk_detail[:1].upper() + risk_detail[1:]) if risk_detail else ""}.</p>
            <p class="font-body text-body-md text-light-on-surface dark:text-dark-on-surface max-w-prose text-pretty">{escape(summary)}</p>
          </div>

          <!-- Historical Evolution Chart (7D / 30D / 90D / 1Y) -->
          {evolution_svg}

          <!-- Last 4 Readings -->
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-gutter-sm">{history_html}</div>
        </section>

        <!-- Weather & Local Sensors -->
        <section class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant rounded-lg p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
            <div class="flex items-center gap-gutter-sm">
              <span class="material-symbols-outlined text-headline-md text-light-primary dark:text-dark-primary" aria-hidden="true">air</span>
              <h2 class="font-headline text-headline-md text-light-on-surface dark:text-dark-on-surface">Clima, Sudestada y Sensores Locales</h2>
            </div>
            <span class="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-full {se_badge_cls} font-label text-label-sm shrink-0">
              <span>{escape(se_badge_txt)}</span>
            </span>
          </div>

          {se_note_html}

          <div class="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm">
            <div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-xs">
              <span class="font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Open-Meteo Ahora</span>
              <span class="font-mono text-mono-md text-light-on-surface dark:text-dark-on-surface tabular-nums">{wx_now_main}</span>
              <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">{escape(wx_now_sub)}</span>
            </div>
            <div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-xs">
              <span class="font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Lluvia 24 hs / 72 hs</span>
              <span class="font-mono text-mono-md text-light-on-surface dark:text-dark-on-surface tabular-nums">{wx_rain_main}</span>
              <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">{escape(wx_rain_sub)}</span>
            </div>
            <div class="bg-light-surface-container-low dark:bg-dark-surface-container rounded-md p-gutter-md flex flex-col gap-gutter-xs">
              <span class="font-label text-label-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">INTA SIGA (Cerro)</span>
              <span class="font-mono text-mono-md text-light-on-surface dark:text-dark-on-surface tabular-nums">{escape(siga_main)}</span>
              <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">{escape(siga_sub)}</span>
            </div>
          </div>

          {hid_block}
        </section>

      </div>

      <!-- Right Column (5 cols): Basin Map + Tabbed Station Inspector + Telegram CTA -->
      <div class="lg:col-span-5 flex flex-col gap-gutter-xl">

        <!-- Basin Map Card -->
        <section class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant rounded p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-wrap items-center justify-between gap-gutter-sm">
            <div class="flex items-center gap-gutter-sm">
              <span class="material-symbols-outlined text-headline-md text-light-primary dark:text-dark-primary" aria-hidden="true">map</span>
              <h2 class="font-headline text-headline-md text-light-on-surface dark:text-dark-on-surface">Mapa de la cuenca</h2>
            </div>
            <div class="flex items-center gap-gutter-xs">
              <button id="mapZoomDelta" type="button" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary font-label text-label-sm transition-colors duration-state-change ease-state-change hover:bg-light-primary-container">Delta</button>
              <button id="mapZoomBasin" type="button" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-container-lowest dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface dark:text-dark-on-surface font-label text-label-sm transition-colors duration-state-change ease-state-change hover:bg-light-surface-container-low">Cuenca</button>
            </div>
          </div>
          <div id="basinMap" class="w-full h-64 rounded-sm overflow-hidden border border-light-outline-variant dark:border-dark-outline-variant z-0"></div>
          <p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Tocá cualquier estación para ver su altura, tendencia y hora oficial.</p>
        </section>

        <!-- Basin Stations Tabbed Inspector -->
        <section class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant rounded p-gutter-lg flex flex-col gap-gutter-md">
          <div class="flex flex-col gap-gutter-xs">
            <div class="flex items-center gap-gutter-sm">
              <span class="material-symbols-outlined text-headline-md text-light-primary dark:text-dark-primary" aria-hidden="true">water</span>
              <h2 class="font-headline text-headline-md text-light-on-surface dark:text-dark-on-surface">Estaciones de la cuenca</h2>
            </div>
            <div class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant flex flex-col gap-0.5">
              <span>Color de tarjeta:</span>
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span class="whitespace-nowrap">🟢 Normal</span>
                <span class="whitespace-nowrap">🟡 Alerta</span>
                <span class="whitespace-nowrap">🔴 Evacuación</span>
              </div>
            </div>
          </div>

          <div class="flex flex-col gap-gutter-md">
            <div role="tablist" aria-label="Cuencas monitoreadas" class="flex flex-wrap items-center gap-gutter-xs bg-light-surface-container-low dark:bg-dark-surface-container p-gutter-xs rounded-sm border border-light-outline-variant dark:border-dark-outline-variant">
              <button role="tab" id="tab-todos" data-basin-btn="todos" aria-selected="true" aria-controls="panel-todos" tabindex="0" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary font-label text-label-sm transition-colors duration-state-change ease-state-change">Todos</button>
              <button role="tab" id="tab-plata" data-basin-btn="plata" aria-selected="false" aria-controls="panel-plata" tabindex="-1" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-container-lowest/80 dark:bg-dark-surface-container-high text-light-on-surface dark:text-white/90 border border-light-outline-variant/60 dark:border-dark-outline font-label text-label-sm transition-colors duration-state-change ease-state-change">Río de la Plata</button>
              <button role="tab" id="tab-parana" data-basin-btn="parana" aria-selected="false" aria-controls="panel-parana" tabindex="-1" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-container-lowest/80 dark:bg-dark-surface-container-high text-light-on-surface dark:text-white/90 border border-light-outline-variant/60 dark:border-dark-outline font-label text-label-sm transition-colors duration-state-change ease-state-change">Paraná</button>
              <button role="tab" id="tab-uruguay" data-basin-btn="uruguay" aria-selected="false" aria-controls="panel-uruguay" tabindex="-1" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-container-lowest/80 dark:bg-dark-surface-container-high text-light-on-surface dark:text-white/90 border border-light-outline-variant/60 dark:border-dark-outline font-label text-label-sm transition-colors duration-state-change ease-state-change">Uruguay</button>
              <button role="tab" id="tab-otros" data-basin-btn="otros" aria-selected="false" aria-controls="panel-otros" tabindex="-1" class="px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-container-lowest/80 dark:bg-dark-surface-container-high text-light-on-surface dark:text-white/90 border border-light-outline-variant/60 dark:border-dark-outline font-label text-label-sm transition-colors duration-state-change ease-state-change">Iguazú / Afluente</button>
            </div>

            <div role="tabpanel" id="panel-todos" data-basin-panel="todos" aria-labelledby="tab-todos" tabindex="0" class="flex flex-col gap-gutter-md">
              <div class="flex flex-col gap-gutter-sm">
                <h3 class="px-gutter-md py-gutter-xs rounded-sm bg-light-surface-container dark:bg-dark-surface-container-high border border-light-outline-variant dark:border-dark-outline font-title text-label-lg text-light-primary dark:text-white text-center">🌊 Desembocadura / Río de la Plata</h3>
                {"".join(grouped_cards["plata"])}
              </div>
              <div class="flex flex-col gap-gutter-sm">
                <h3 class="px-gutter-md py-gutter-xs rounded-sm bg-light-surface-container dark:bg-dark-surface-container-high border border-light-outline-variant dark:border-dark-outline font-title text-label-lg text-light-primary dark:text-white text-center">🛰️ Río Paraná</h3>
                {"".join(grouped_cards["parana"])}
              </div>
              <div class="flex flex-col gap-gutter-sm">
                <h3 class="px-gutter-md py-gutter-xs rounded-sm bg-light-surface-container dark:bg-dark-surface-container-high border border-light-outline-variant dark:border-dark-outline font-title text-label-lg text-light-primary dark:text-white text-center">🏞️ Río Uruguay y Salto Grande</h3>
                {"".join(grouped_cards["uruguay"])}
              </div>
              <div class="flex flex-col gap-gutter-sm">
                <h3 class="px-gutter-md py-gutter-xs rounded-sm bg-light-surface-container dark:bg-dark-surface-container-high border border-light-outline-variant dark:border-dark-outline font-title text-label-lg text-light-primary dark:text-white text-center">🌿 Afluente cercano (Río Gualeguay)</h3>
                {"".join(grouped_cards["tributary"])}
              </div>
              <div class="flex flex-col gap-gutter-sm">
                <h3 class="px-gutter-md py-gutter-xs rounded-sm bg-light-surface-container dark:bg-dark-surface-container-high border border-light-outline-variant dark:border-dark-outline font-title text-label-lg text-light-primary dark:text-white text-center">🌲 Río Iguazú (cuenca alta)</h3>
                {"".join(grouped_cards["iguazu"])}
              </div>
            </div>
            <div role="tabpanel" id="panel-plata" data-basin-panel="plata" aria-labelledby="tab-plata" tabindex="0" hidden class="flex flex-col gap-gutter-sm">{"".join(grouped_cards["plata"])}</div>
            <div role="tabpanel" id="panel-parana" data-basin-panel="parana" aria-labelledby="tab-parana" tabindex="0" hidden class="flex flex-col gap-gutter-sm">{"".join(grouped_cards["parana"])}</div>
            <div role="tabpanel" id="panel-uruguay" data-basin-panel="uruguay" aria-labelledby="tab-uruguay" tabindex="0" hidden class="flex flex-col gap-gutter-sm">{"".join(grouped_cards["uruguay"])}</div>
            <div role="tabpanel" id="panel-otros" data-basin-panel="otros" aria-labelledby="tab-otros" tabindex="0" hidden class="flex flex-col gap-gutter-sm">{"".join(grouped_cards["tributary"]) + "".join(grouped_cards["iguazu"])}</div>
          </div>
        </section>

        <!-- WhatsApp Share Card -->
        <article class="bg-light-surface-container-lowest dark:bg-dark-surface-container-low border border-light-outline-variant dark:border-dark-outline-variant rounded p-gutter-lg flex flex-col gap-gutter-md">
          <header class="flex flex-col gap-gutter-xs">
            <h2 class="font-headline text-title-md text-light-on-surface dark:text-dark-on-surface">¿Te sirve esta información? Compartila</h2>
            <p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant text-pretty">
              Ayudá a otros vecinos e isleños enviando el enlace de esta web por WhatsApp.
            </p>
          </header>
          <footer>
            <a id="waShareBtnBottom" data-wa-base="{escape(wa_text)}" href="{wa_share_url}" target="_blank" rel="noopener" class="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-sm bg-success-container text-on-success-container font-label text-label-lg transition-opacity duration-state-change ease-state-change hover:opacity-90">
              <span class="material-symbols-outlined text-title-md" aria-hidden="true">share</span>
              <span>Compartir web por WhatsApp</span>
            </a>
          </footer>
        </article>

        <!-- Telegram CTA Card -->
        <article class="bg-light-primary-container dark:bg-dark-primary-container text-light-on-primary-container dark:text-dark-on-primary-container rounded p-gutter-lg flex flex-col gap-gutter-md">
          <header class="flex flex-col gap-gutter-xs">
            <h2 class="font-headline text-title-md text-light-on-primary-container dark:text-dark-on-primary-container">Alertas automáticas en tu celular</h2>
            <p class="font-body text-body-sm text-light-on-primary-container dark:text-dark-on-primary-container opacity-90 text-pretty">
              Canal gratuito en Telegram con reportes cada 30 min (08:00 a 00:00 hs) y avisos urgentes.
            </p>
          </header>
          <footer>
            <a href="{TELEGRAM_CHANNEL_URL}" target="_blank" rel="noopener" class="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-sm bg-light-surface-container-lowest dark:bg-dark-surface text-light-primary dark:text-dark-primary font-label text-label-lg transition-opacity duration-state-change ease-state-change hover:opacity-90">
              <span class="material-symbols-outlined text-title-md" aria-hidden="true">send</span>
              <span>Unirse a @Alertas_Villa_Paranacito</span>
            </a>
          </footer>
        </article>

      </div>

    </main>

    <!-- Footer -->
    <footer class="border-t border-light-outline-variant dark:border-dark-outline-variant bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest">
      <div class="max-w-[1200px] mx-auto px-gutter-md lg:px-gutter-lg py-gutter-lg flex flex-col items-center text-center gap-gutter-xs font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">
        <p>Fuentes oficiales: Prefectura Naval Argentina (en vivo) • Instituto Nacional del Agua (INA) • INTA SIGA (Estación Cerro) • Hidráulica de Entre Ríos • AFE / DNOyL (tiempos de onda) • Open-Meteo.</p>
        <p class="mt-gutter-xs font-semibold text-light-on-surface dark:text-dark-on-surface">Desarrollado por Fabricio Agustín Sosa Leonetti • © 2026 Todos los derechos reservados.</p>
        <p class="max-w-3xl">Uso exclusivamente informativo. Ante emergencias hídricas, seguir siempre las indicaciones oficiales de Prefectura Naval Argentina y Defensa Civil. Prohibida la copia, reproducción o redistribución no autorizada de este sitio o su diseño. Consultas o sugerencias: escribir por privado.</p>
      </div>
    </footer>

  </div>

  <script>
    (function() {{
      var root = document.documentElement;
      var btn = document.getElementById("themeToggle");
      var icon = document.getElementById("themeIcon");
      var label = document.getElementById("themeLabel");
      function sync() {{
        var dark = root.classList.contains("dark");
        if (icon) icon.textContent = dark ? "light_mode" : "dark_mode";
        if (label) label.textContent = dark ? "Modo claro" : "Modo oscuro";
        if (btn) btn.setAttribute("aria-pressed", String(dark));
      }}
      if (btn) {{
        btn.addEventListener("click", function() {{
          var dark = root.classList.contains("dark");
          if (dark) {{
            root.classList.remove("dark");
            try {{ localStorage.setItem("theme", "light"); }} catch (e) {{}}
          }} else {{
            root.classList.add("dark");
            try {{ localStorage.setItem("theme", "dark"); }} catch (e) {{}}
          }}
          sync();
        }});
      }}
      sync();

      ["waShareBtn", "waShareBtnBottom"].forEach(function(id) {{
        var waBtn = document.getElementById(id);
        if (waBtn) {{
          var baseMsg = waBtn.getAttribute("data-wa-base") || "";
          waBtn.setAttribute("href", "https://wa.me/?text=" + encodeURIComponent(baseMsg + " " + window.location.href));
        }}
      }});

      var histBtns = document.querySelectorAll("[data-hist-btn]");
      var histPanels = document.querySelectorAll("[data-hist-panel]");
      var activeHist = ["bg-light-primary", "text-light-on-primary", "dark:bg-dark-primary", "dark:text-dark-on-primary"];
      var idleHist = ["bg-light-surface-container-lowest", "dark:bg-dark-surface-container-low", "text-light-on-surface-variant", "dark:text-dark-on-surface-variant", "border", "border-light-outline-variant", "dark:border-dark-outline-variant"];
      histBtns.forEach(function(b) {{
        b.addEventListener("click", function() {{
          var target = b.getAttribute("data-hist-btn");
          histBtns.forEach(function(other) {{
            var isTarget = other.getAttribute("data-hist-btn") === target;
            other.setAttribute("aria-pressed", String(isTarget));
            activeHist.forEach(function(c) {{ other.classList.toggle(c, isTarget); }});
            idleHist.forEach(function(c) {{ other.classList.toggle(c, !isTarget); }});
          }});
          histPanels.forEach(function(p) {{
            p.hidden = p.getAttribute("data-hist-panel") !== target;
          }});
        }});
      }});

      var basinBtns = document.querySelectorAll("[data-basin-btn]");
      var basinPanels = document.querySelectorAll("[data-basin-panel]");
      var activeBasin = ["bg-light-primary", "dark:bg-dark-primary", "text-light-on-primary", "dark:text-dark-on-primary"];
      var idleBasin = ["bg-light-surface-container-lowest/80", "dark:bg-dark-surface-container-high", "text-light-on-surface", "dark:text-white/90", "border", "border-light-outline-variant/60", "dark:border-dark-outline"];
      basinBtns.forEach(function(b) {{
        b.addEventListener("click", function() {{
          var target = b.getAttribute("data-basin-btn");
          basinBtns.forEach(function(other) {{
            var isTarget = other.getAttribute("data-basin-btn") === target;
            other.setAttribute("aria-selected", String(isTarget));
            other.setAttribute("tabindex", isTarget ? "0" : "-1");
            activeBasin.forEach(function(c) {{ other.classList.toggle(c, isTarget); }});
            idleBasin.forEach(function(c) {{ other.classList.toggle(c, !isTarget); }});
          }});
          basinPanels.forEach(function(p) {{
            p.hidden = p.getAttribute("data-basin-panel") !== target;
          }});
        }});
      }});

      var ctrl = window.AbortController ? new AbortController() : null;
      var tid = ctrl ? setTimeout(function() {{ ctrl.abort(); }}, 4000) : null;
      fetch("https://abacus.jasoncameron.dev/hit/fsosaleonetti-alerta-rio-v1/visitas", ctrl ? {{ signal: ctrl.signal }} : undefined)
        .then(function(r) {{
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.json();
        }})
        .then(function(d) {{
          document.getElementById("visitCount").textContent = (d && typeof d.value === "number") ? String(50 + d.value) : "51+";
        }})
        .catch(function() {{
          document.getElementById("visitCount").textContent = "51+";
        }})
        .finally(function() {{
          if (tid) clearTimeout(tid);
        }});

      var mapEl = document.getElementById("basinMap");
      if (mapEl && window.L) {{
        var markers = {map_markers_json};
        var map = L.map("basinMap", {{ scrollWheelZoom: true }}).setView([-33.75, -58.75], 8);
        L.tileLayer("{tile_url}", {{
          attribution: "{tile_attr}",
          maxZoom: 18
        }}).addTo(map);

        var allPts = [];
        markers.forEach(function(m) {{
          allPts.push([m.lat, m.lon]);
          var cm = L.circleMarker([m.lat, m.lon], {{
            radius: m.main ? 10 : 7,
            color: "#ffffff",
            weight: m.main ? 2.5 : 2,
            fillColor: m.color,
            fillOpacity: 0.92
          }}).addTo(map);
          var html = "<strong>" + m.name + "</strong><br>"
            + "Altura: <b>" + m.val + "</b>" + (m.trend ? " (" + m.trend + ")" : "") + "<br>"
            + (m.status ? m.status + "<br>" : "")
            + (m.dt ? "<small>" + m.dt + "</small>" : "");
          cm.bindPopup(html);
        }});

        var deltaBtn = document.getElementById("mapZoomDelta");
        var basinBtn = document.getElementById("mapZoomBasin");
        if (deltaBtn) {{
          deltaBtn.addEventListener("click", function() {{
            map.setView([-33.75, -58.75], 8);
          }});
        }}
        if (basinBtn && allPts.length) {{
          basinBtn.addEventListener("click", function() {{
            map.fitBounds(allPts, {{ padding: [24, 24] }});
          }});
        }}
      }}

      var nyBanner = document.getElementById("newYearBanner");
      var nyClose = document.getElementById("newYearBannerClose");
      if (nyBanner) {{
        var nyDismissed = false;
        try {{
          nyDismissed = localStorage.getItem("paranacito_ny2027_dismissed") === "1";
        }} catch (e) {{}}
        var nyStart = Date.parse("2026-12-31T23:50:00-03:00");
        var nyEnd = Date.parse("2027-01-03T00:00:00-03:00");
        var showNyBanner = function() {{
          var nowMs = Date.now();
          if (!nyDismissed && nowMs >= nyStart && nowMs < nyEnd) {{
            nyBanner.classList.remove("hidden");
          }} else {{
            nyBanner.classList.add("hidden");
          }}
        }};
        showNyBanner();
        var msUntilStart = nyStart - Date.now();
        if (!nyDismissed && msUntilStart > 0 && msUntilStart < 86400000) {{
          setTimeout(showNyBanner, msUntilStart + 500);
        }}
        if (nyClose) {{
          nyClose.addEventListener("click", function() {{
            nyBanner.classList.add("hidden");
            try {{
              localStorage.setItem("paranacito_ny2027_dismissed", "1");
            }} catch (e) {{}}
          }});
        }}
      }}
    }})();
  </script>
</body>
</html>
"""


def write_html_output(path_str: str, html_content: str) -> None:
    """Guarda el HTML generado creando el directorio destino si no existe."""
    out_path = Path(path_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_content, encoding="utf-8")
    print(f"Página web actualizada en {out_path}.")


def _check_single_ssl_host(host: str) -> tuple[str, str] | None:
    """Verifica el certificado TLS de un host; devuelve (key, detalle) si venció o está por vencer."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, 443), timeout=5) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert()
    except ssl.SSLCertVerificationError as exc:
        return f"ssl:{host}", f"❌ <b>{escape(host)}</b>: certificado SSL vencido o inválido (<code>{escape(str(exc))}</code>)"
    except (OSError, ssl.SSLError, TimeoutError):
        return None

    not_after = cert.get("notAfter") if cert else None
    if not not_after:
        return None
    exp_ts = ssl.cert_time_to_seconds(not_after)
    days_left = (exp_ts - datetime.now(timezone.utc).timestamp()) / 86400.0
    if days_left <= 0:
        return f"ssl:{host}", f"❌ <b>{escape(host)}</b>: certificado SSL vencido"
    if days_left <= SSL_WARN_DAYS:
        return f"ssl:{host}", f"⚠️ <b>{escape(host)}</b>: certificado SSL vence en <b>{int(days_left)} días</b>"
    return None


def collect_admin_health_alerts(
    main_obs: list[dict],
    pna_ok: bool,
    state: dict,
) -> tuple[list[str], list[str]]:
    """Detecta fallos técnicos (SSL por vencer/vencido, PNA caída, datos viejos) respetando cooldown."""
    issues: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=len(MONITORED_SSL_HOSTS)) as executor:
        for res in executor.map(_check_single_ssl_host, MONITORED_SSL_HOSTS):
            if res:
                issues.append(res)

    if not pna_ok:
        issues.append(("pna:down", "⚠️ <b>Prefectura en vivo</b>: no respondió ni por proxy ni directo."))

    if not main_obs:
        issues.append(("data:empty", "❌ <b>Villa Paranacito</b>: sin datos recientes (ni INA ni PNA)."))
    else:
        try:
            last_dt = datetime.fromisoformat(main_obs[-1]["timestart"].replace("Z", "+00:00"))
            age_hours = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
            if age_hours > DATA_STALE_HOURS:
                issues.append((
                    "data:stale",
                    f"⚠️ <b>Villa Paranacito</b>: último registro oficial tiene <b>{age_hours:.1f} h</b> de antigüedad.",
                ))
        except (ValueError, KeyError):
            pass

    now_utc = datetime.now(timezone.utc)
    admin_map = state.get("admin_alerts") or {}
    pending_keys: list[str] = []
    pending_msgs: list[str] = []
    for key, msg in issues:
        last_iso = admin_map.get(key)
        if last_iso:
            try:
                elapsed_h = (now_utc - datetime.fromisoformat(last_iso)).total_seconds() / 3600.0
                if elapsed_h < ADMIN_ALERT_COOLDOWN_HOURS:
                    continue
            except ValueError:
                pass
        pending_keys.append(key)
        pending_msgs.append(msg)

    return pending_keys, pending_msgs


def main() -> int:
    main_obs, all_obs, pna_ok = fetch_all_stations()
    wx = analyze_weather(fetch_weather())
    siga = fetch_siga_inta()
    hid = fetch_hidraulica_rain()

    if OUTPUT_HTML_PATH:
        history_obs: list[dict] = []
        try:
            history_obs = merge_observations(fetch_observations(PNA_PORT_TO_SERIES_ID["PARANACITO"], days=30), main_obs)
        except Exception as exc:
            print(f"Aviso: no se pudo leer histórico anual ({exc}); se usan los últimos 7 días.", file=sys.stderr)
        write_html_output(
            OUTPUT_HTML_PATH,
            build_html_page(main_obs, all_obs, wx, siga=siga, hid=hid, history_obs=history_obs, pna_ok=pna_ok),
        )

    state = load_alert_state()
    force = (
        "--force" in sys.argv
        or "--dry-run" in sys.argv
        or os.environ.get("FORCE_SEND", "").lower() == "true"
    )
    send_new_year = should_send_new_year_greeting(state)
    send_pna_notice = should_send_window_notice(
        state, PNA_CERT_NOTICE_KEY, PNA_CERT_NOTICE_START, PNA_CERT_NOTICE_END
    )
    send_now, reason, is_urgent, sent_slot = should_send_now(main_obs, all_obs, wx, force=force, state=state)
    message = build_message(main_obs, all_obs, wx, siga=siga, hid=hid, reason=reason, pna_ok=pna_ok)

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    admin_chat_ids = parse_chat_ids(os.environ.get("ADMIN_TELEGRAM_CHAT_ID", ""))
    admin_set = set(admin_chat_ids)
    chat_ids = [
        cid for cid in parse_chat_ids(os.environ.get("TELEGRAM_CHAT_ID", "")) if cid not in admin_set
    ]
    admin_keys, admin_msgs = collect_admin_health_alerts(main_obs, pna_ok, state)
    admin_alert_text = (
        "🛠️ <b>Alerta técnica — Monitor Villa Paranacito</b>\n\n" + "\n".join(admin_msgs)
        if admin_msgs
        else ""
    )

    if "--dry-run" in sys.argv or not token or not chat_ids:
        if send_new_year:
            print("--- MODO PRUEBA (Saludo Año Nuevo 2027) ---")
            print(NEW_YEAR_2027_TELEGRAM_MSG)
        if send_pna_notice:
            print("--- MODO PRUEBA (Aviso certificado PNA) ---")
            print(PNA_CERT_NOTICE_MSG)
        if admin_alert_text:
            print("--- MODO PRUEBA (Aviso técnico Admin) ---")
            print(admin_alert_text)
        print(f"--- MODO PRUEBA ({reason}) ---")
        print(message)
        if not token or not chat_ids:
            print("\nFaltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID para enviar.", file=sys.stderr)
        return 0

    if admin_alert_text:
        if admin_chat_ids:
            admin_errors = []
            for cid in admin_chat_ids:
                try:
                    send_telegram_message(token, cid, admin_alert_text, silent=False)
                    print(f"Alerta técnica enviada a admin (chat {cid}).")
                except (urllib.error.URLError, TimeoutError, http.client.HTTPException, json.JSONDecodeError, RuntimeError) as exc:
                    admin_errors.append(f"chat {cid}: {exc}")
            if admin_errors:
                print("Errores al enviar alerta técnica: " + "; ".join(admin_errors), file=sys.stderr)
            else:
                state = save_alert_state(state, admin_alert_keys=admin_keys)
        else:
            print("Alerta técnica detectada (sin ADMIN_TELEGRAM_CHAT_ID configurado): " + " | ".join(admin_keys), file=sys.stderr)

    for should_send, flag_key, notice_msg, label in (
        (send_new_year, NEW_YEAR_2027_STATE_KEY, NEW_YEAR_2027_TELEGRAM_MSG, "saludo de Año Nuevo 2027"),
        (send_pna_notice, PNA_CERT_NOTICE_KEY, PNA_CERT_NOTICE_MSG, "aviso de certificado PNA"),
    ):
        if not should_send:
            continue
        notice_errors = []
        for cid in chat_ids:
            try:
                send_telegram_message(token, cid, notice_msg, silent=False)
                print(f"Aviso ({label}) enviado a Telegram (chat {cid}).")
            except (urllib.error.URLError, TimeoutError, http.client.HTTPException, json.JSONDecodeError, RuntimeError) as exc:
                notice_errors.append(f"chat {cid}: {exc}")
        if notice_errors:
            print(f"Errores al enviar {label}: " + "; ".join(notice_errors), file=sys.stderr)
        else:
            state = save_alert_state(state, sent_flag_key=flag_key)

    if not send_now:
        print(f"Sin envío de reporte en este horario ({reason}).")
        return 0

    silent = not is_urgent
    errors = []
    for cid in chat_ids:
        try:
            send_telegram_message(token, cid, message, silent=silent)
            print(f"Alerta enviada correctamente a Telegram (chat {cid}, silent={silent}).")
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, json.JSONDecodeError, RuntimeError) as exc:
            errors.append(f"chat {cid}: {exc}")

    if errors:
        print("Errores al enviar a Telegram: " + "; ".join(errors), file=sys.stderr)
        return 1

    if sent_slot or is_urgent:
        save_alert_state(
            state,
            urgent_reason=reason if is_urgent else None,
            main_val=(float(main_obs[-1]["valor"]) if main_obs else 0.0) if is_urgent else None,
            slot=sent_slot,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
