import http.client
import json
import os
import re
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
PNA_ALTURAS_URL = os.environ.get(
    "PNA_ALTURAS_URL",
    "https://contenidosweb.prefecturanaval.gob.ar/alturas/",
).strip()
SIGA_INTA_URL = "https://siga.inta.gob.ar/iFFDPi6xS1YPoheV.php?param_type=datohorario&param_value=694"
SIGA_URLSERVER_JS = "https://siga.inta.gob.ar/js/urlserver.js"
SIGA_STATION_ID = "694"
HIDRAULICA_RAIN_URL = "https://www.hidraulica.gob.ar/redpluv/ajax.get.precipitaciones.json.php"
HIDRAULICA_STATION_CODES = ("163", "183", "160", "161", "162")
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
STATE_FILE = Path(os.environ.get("ALERT_STATE_FILE", ".alert_state.json"))
OUTPUT_HTML_PATH = os.environ.get("OUTPUT_HTML_PATH", "").strip()
TELEGRAM_CHANNEL_URL = "https://t.me/Alertas_Villa_Paranacito"
URGENT_COOLDOWN_HOURS = 6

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
    StationConfig(45, "Ibicuy", "parana", alert=2.00, evacuation=2.30),
    # Río Uruguay y Represa Salto Grande
    StationConfig(72, "Paso de los Libres", "uruguay", alert=7.50, evacuation=8.50, travel_days="~7–8 días al Delta"),
    StationConfig(74, "Monte Caseros", "uruguay", alert=7.50, evacuation=8.50, travel_days="~5–6 días al Delta"),
    StationConfig(77, "Salto Grande (Embalse)", "uruguay", alert=35.50, evacuation=36.00),
    StationConfig(78, "Salto Grande (Abajo)", "uruguay", alert=17.30, evacuation=17.80, travel_days="~2–3 días al Delta"),
    StationConfig(79, "Concordia", "uruguay", alert=11.00, evacuation=12.50, travel_days="~2–3 días al Delta"),
    StationConfig(81, "Concepción del Uruguay", "uruguay", alert=5.30, evacuation=6.30, travel_days="~1–2 días al Delta"),
    StationConfig(99, "Gualeguaychú", "uruguay", alert=3.50, evacuation=3.80, travel_days="~1 día al Delta"),
    StationConfig(84, "Boca Gualeguaychú", "uruguay", alert=2.90, evacuation=3.10),
    StationConfig(3280, "Nueva Palmira", "uruguay", note="dato horario"),
    # Afluente cercano
    StationConfig(46, "Puerto Ruiz (Río Gualeguay)", "tributary", alert=4.50, evacuation=5.00),
    # Río de la Plata / Desembocadura (en vivo, refleja sudestadas)
    StationConfig(52, "San Fernando", "plata", alert=3.00, evacuation=3.50),
    StationConfig(85, "Buenos Aires (Río de la Plata)", "plata", alert=3.30, evacuation=3.90),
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
    req = urllib.request.Request(
        PNA_ALTURAS_URL,
        headers={"User-Agent": "ParanacitoAlertBot/2.2"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
        print(f"Aviso: no se pudo leer Prefectura en vivo: {exc}", file=sys.stderr)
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


def fetch_all_stations() -> tuple[list[dict], dict[int, list[dict]]]:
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

    return results.get(MAIN_STATION_ID, []), results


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


def format_station_line(cfg: StationConfig, obs: list[dict]) -> tuple[str, str]:
    """Formatea una estación para Telegram en renglones aireados con ↳."""
    info = get_station_summary(cfg, obs)
    if not info["available"]:
        return f"⚪ <b>{escape(cfg.name)}</b>: sin datos", "nodata"

    diff_paren = f" ({info['diff_str'].replace(' m', '')})"
    lines = [f"{info['color']}{info['arrow']} <b>{escape(info['name'])}</b>: <code>{info['val_str']}</code>{diff_paren}"]
    if info["threshold_text"]:
        lines.append(f"   <i>↳ {escape(info['threshold_text'])}</i>")

    dt_parts = [p.strip() for p in info["dt_str"].split("•") if p.strip()]
    for part in dt_parts:
        lines.append(f"   <i>↳ {escape(part)}</i>")
    return "\n".join(lines), info["state"]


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
) -> None:
    """Actualiza el archivo de estado con el último envío programado y/o urgente."""
    updated = dict(state)
    if urgent_reason is not None and main_val is not None:
        updated["last_urgent_at"] = datetime.now(timezone.utc).isoformat()
        updated["last_reason"] = urgent_reason
        updated["last_level"] = main_val
    if slot is not None:
        updated["last_sent_slot"] = slot
    try:
        STATE_FILE.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"Aviso: no se pudo guardar {STATE_FILE}: {exc}", file=sys.stderr)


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


def build_message(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    siga: dict | None = None,
    hid: dict | None = None,
    reason: str = "",
) -> str:
    """Arma el mensaje completo formateado en HTML para Telegram."""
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

    history_lines = []
    for obs in main_obs[-4:]:
        dt = parse_iso_to_arg(obs["timestart"]).strftime("%d/%m (%H hs)")
        val = float(obs["valor"])
        history_lines.append(f"  • {dt}: <b>{val:.2f} m</b>")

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
            motivo = f"viento {wx['wind_dir']} hasta {peak_spd:.0f} km/h, ráf. {peak_gst:.0f} km/h"
            if plata_rising:
                motivo += " + Río de la Plata en alza"
            se_note = f"⚠️ <b>Con riesgo de sudestada</b> ({escape(motivo)})"
        elif wx["sudestada_72h"]:
            se_note = f"🟡 <b>Posible viento SE/S en 48–72 hs</b> (ráf. hasta {wx['max_se_gusts']:.0f} km/h)"
        else:
            se_note = "🟢 Sin sudestada prevista en los próximos 3 días"

        rain_24 = f"<b>{wx['rain_24h']:.1f} mm</b> (prob. {wx['prob_24h']}%)"
        rain_72 = f"<b>{wx['rain_72h']:.1f} mm</b> (prob. {wx['prob_72h']}%)"
        weather_block = [
            "🌬️ <b>Clima y Sudestada (Villa Paranacito)</b>",
            f"  • Ahora: <b>{wx['temp']:.0f}°C</b> | Viento <b>{wx['wind_dir']} {wx['wind_speed']:.0f} km/h</b> (ráfagas {wx['wind_gusts']:.0f} km/h)",
            f"  • {se_note}",
            "  • 🌧️ <b>Pronóstico lluvia 24 hs:</b>",
            f"    ↳ {rain_24}",
            "    ↳ <b>Próximos 3 días:</b>",
            f"    ↳ {rain_72}",
        ]
    else:
        weather_block = ["🌬️ <b>Clima:</b> sin datos meteorológicos disponibles en este momento."]

    if siga and siga.get("available"):
        t_txt = f"{siga['temp']:.1f}°C" if siga["temp"] is not None else "—"
        h_txt = f"{siga['humidity']:.0f}%" if siga["humidity"] is not None else "—"
        weather_block.extend([
            "  • 📡 <b>Estación INTA (Cerro):</b>",
            f"    ↳ <b>{t_txt}</b>",
            f"    ↳ Humedad <b>{h_txt}</b>",
            f"    ↳ Lluvia hoy: <b>{siga['rain_today']:.1f} mm</b>",
            f"    ↳ <i>({escape(siga['time_label'])})</i>",
        ])
    if hid and hid.get("available"):
        cleaned_hid = clean_hidraulica_names(hid["stations"])
        valid_hid = [(name, mm) for name, mm in cleaned_hid if mm is not None]
        if valid_hid:
            weather_block.append("  • 💧 <b>Hidráulica Entre Ríos (hoy):</b>")
            for name, mm in valid_hid:
                weather_block.append(f"    ↳ {escape(name)}: <b>{mm:.1f} mm</b>")
        else:
            weather_block.append("  • 💧 <b>Hidráulica Entre Ríos (hoy):</b> sin datos cargados")

    now_arg = datetime.now(ARG_TZ).strftime("%d/%m/%Y %H:%M")
    header_extra = f"\n⚡ <i>Aviso anticipado ({escape(reason)})</i>" if "urgente" in reason else ""

    lines = [
        f"🌊 <b>Villa Paranacito</b> — <code>{current_val:.2f} m</code>{header_extra}",
        f"🚦 {status}",
        f"📊 {trend}",
        f"🧭 <b>Riesgo de repunte (24–72 hs):</b> {risk_badge}",
        f"   <i>↳ {escape(risk_detail)}</i>",
        f"   <i>↳ Dato oficial: {latest_dt.strftime('%d/%m/%Y %H:%M')} hs</i>",
        "",
        f"💬 <b>En resumen:</b> {escape(summary)}",
        "",
        "📅 <b>Últimos registros en Villa Paranacito:</b>",
        *history_lines,
        "",
        *weather_block,
        "",
        "🌲 <b>Río Iguazú (cuenca alta):</b>",
        "\n\n".join(grouped_lines["iguazu"]),
        "",
        "🛰️ <b>Río Paraná (bajada desde el norte):</b>",
        "\n\n".join(grouped_lines["parana"]),
        "",
        "🏞️ <b>Río Uruguay y Represa Salto Grande:</b>",
        "\n\n".join(grouped_lines["uruguay"]),
        "",
        "🌿 <b>Afluente cercano (Río Gualeguay):</b>",
        "\n\n".join(grouped_lines["tributary"]),
        "",
        "🌊 <b>Desembocadura / Río de la Plata (en vivo):</b>",
        "\n\n".join(grouped_lines["plata"]),
        "",
        "<i>Colores: 🔴 Alerta/Evac. • 🟡 Subiendo • 🟢 Normal • ⚪ Sin datos</i>",
        f"<i>Reporte automático: {now_arg} hs (ARG) • Fuentes: Prefectura / INA / INTA SIGA / Hidráulica ER / AFE / DNOyL / Open-Meteo\n© 2026 Fabricio Agustín Sosa Leonetti — Consultas o sugerencias por privado.</i>",
    ]
    return "\n".join(lines)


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
    for part in split_telegram_message(text):
        payload = json.dumps(
            {
                "chat_id": chat_id,
                "text": part,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "disable_notification": silent,
            }
        ).encode("utf-8")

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


def build_html_page(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    siga: dict | None = None,
    hid: dict | None = None,
) -> str:
    """Genera una página web liviana y fácil de leer desde el celular para GitHub Pages."""
    now_arg = datetime.now(ARG_TZ).strftime("%d/%m/%Y %H:%M hs")

    if main_obs:
        latest = main_obs[-1]
        previous = main_obs[-2] if len(main_obs) >= 2 else None
        current_val = float(latest["valor"])
        prev_val = float(previous["valor"]) if previous else None
        main_diff = (current_val - prev_val) if prev_val is not None else None
        latest_dt_str = parse_iso_to_arg(latest["timestart"]).strftime("%d/%m/%Y %H:%M hs")

        if current_val >= EVACUATION_LEVEL:
            status_class, status_text = "bad", f"🚨 EVACUACIÓN (≥ {EVACUATION_LEVEL:.2f} m)"
        elif current_val >= ALERT_LEVEL:
            status_class, status_text = "warn", f"⚠️ ALERTA (desde {ALERT_LEVEL:.2f} m)"
        elif current_val <= LOW_WATER_LEVEL:
            status_class, status_text = "info", f"⬇️ AGUAS BAJAS (≤ {LOW_WATER_LEVEL:.2f} m)"
        else:
            status_class, status_text = "good", f"🟢 NORMAL (alerta desde {ALERT_LEVEL:.2f} m)"

        if main_diff is None:
            trend_text = "Sin dato previo"
        elif main_diff > 0.005:
            trend_text = f"⬆️ CRECE (+{main_diff:.2f} m)"
        elif main_diff < -0.005:
            trend_text = f"⬇️ BAJA ({main_diff:.2f} m)"
        else:
            trend_text = "➡️ ESTABLE"

        pct = max(0, min(100, round((current_val / 3.0) * 100)))
        history_html = "".join(
            f'<div class="chip"><span>{parse_iso_to_arg(o["timestart"]).strftime("%d/%m • %H:%M")}</span>'
            f'<strong>{float(o["valor"]):.2f} m</strong></div>'
            for o in main_obs[-4:]
        )
    else:
        current_val = 0.0
        main_diff = None
        latest_dt_str = "Sin datos recientes"
        status_class, status_text = "nodata", "Sin datos del INA"
        trend_text = "—"
        pct = 0
        history_html = '<div class="muted" style="grid-column:1/-1">Sin registros recientes</div>'

    grouped_cards: dict[str, list[str]] = {"iguazu": [], "parana": [], "uruguay": [], "tributary": [], "plata": []}
    upstream_states: dict[str, list[str]] = {"evac": [], "alert": [], "normal": [], "nodata": []}

    for cfg in UPSTREAM_STATIONS:
        info = get_station_summary(cfg, all_obs.get(cfg.series_id, []))
        upstream_states[info["state"]].append(cfg.name)
        sub_threshold = f'<div class="sub">{escape(info["threshold_text"])}</div>' if info["threshold_text"] else ""
        sub_dt = f'<div class="sub muted">{escape(info["dt_str"])}</div>' if info["dt_str"] else ""
        diff_badge = f'<span class="diff">{escape(info["diff_str"])}</span>' if info["diff_str"] else ""
        card_html = (
            f'<div class="station {info["color_class"]}">'
            f'  <div class="station-top">'
            f'    <span class="station-name">{info["color"]}{info["arrow"]} {escape(info["name"])}</span>'
            f'    <span class="station-val">{escape(info["val_str"])} {diff_badge}</span>'
            f'  </div>'
            f'  {sub_threshold}'
            f'  {sub_dt}'
            f'</div>'
        )
        grouped_cards[cfg.group].append(card_html)

    risk_badge, risk_detail = estimate_surge_risk(current_val, main_diff, all_obs, upstream_states, wx)
    summary = build_plain_summary(current_val, main_diff, upstream_states, wx) if main_obs else "Sin datos oficiales del INA en este momento."

    if wx.get("available"):
        plata_rising = any(
            (get_station_diff(all_obs.get(sid, [])) or 0.0) >= 0.08
            for sid in (52, 85)
        )
        se_reason_html = ""
        if wx["sudestada_risk"]:
            se_html = '<span class="pill bad">⚠️ Con riesgo de sudestada hoy (viento SE/S)</span>'
            peak_spd = max(wx["wind_speed"], wx["max_se_speed"])
            peak_gst = max(wx["wind_gusts"], wx["max_se_gusts"])
            motivo = f"Viento del {escape(wx['wind_dir'])} hasta {peak_spd:.0f} km/h (ráf. {peak_gst:.0f} km/h)"
            if plata_rising:
                motivo += " + Río de la Plata en alza"
            se_reason_html = f'<div class="sub muted" style="padding-left:0;margin-top:4px">{motivo}.</div>'
        elif wx["sudestada_72h"]:
            se_html = '<span class="pill warn">🟡 Posible viento SE/S en 48–72 hs</span>'
            motivo = f"Ráfagas previstas del SE/S de hasta {wx['max_se_gusts']:.0f} km/h en 48–72 hs"
            se_reason_html = f'<div class="sub muted" style="padding-left:0;margin-top:4px">{motivo}.</div>'
        else:
            se_html = '<span class="pill good">🟢 Sin sudestada prevista (3 días)</span>'

        weather_html = (
            f'<div class="sub muted" style="padding-left:0;margin-bottom:8px">Modelo meteorológico (Open-Meteo) — referencia zonal</div>'
            f'<div class="wx-grid">'
            f'  <div><span class="label">Ahora</span><strong>{wx["temp"]:.0f}°C</strong> • Viento {escape(wx["wind_dir"])} {wx["wind_speed"]:.0f} km/h (ráf. {wx["wind_gusts"]:.0f})</div>'
            f'  <div><span class="label">Pronóstico lluvia 24 hs</span><strong>{wx["rain_24h"]:.1f} mm</strong> (prob. {wx["prob_24h"]}%)</div>'
            f'  <div><span class="label">Próximos 3 días</span><strong>{wx["rain_72h"]:.1f} mm</strong> (prob. {wx["prob_72h"]}%)</div>'
            f'</div>'
            f'<div style="margin-top:10px">{se_html}{se_reason_html}</div>'
        )
    else:
        weather_html = '<p class="muted">Sin datos meteorológicos disponibles en este momento.</p>'

    local_sensors = []
    if siga and siga.get("available"):
        t_txt = f"{siga['temp']:.1f}°C" if siga["temp"] is not None else "—"
        h_txt = f"{siga['humidity']:.0f}%" if siga["humidity"] is not None else "—"
        local_sensors.append(
            f'<div class="station good">'
            f'  <div class="station-top"><span class="station-name">📡 Estación Automática INTA (Cerro)</span>'
            f'  <span class="station-val">{escape(t_txt)} • {escape(h_txt)} HR</span></div>'
            f'  <div class="sub">Lluvia caída hoy: <strong>{siga["rain_today"]:.1f} mm</strong></div>'
            f'  <div class="sub muted">Coop. Agrícola Productores del Delta • {escape(siga["time_label"])}</div>'
            f'</div>'
        )
    if hid and hid.get("available"):
        max_mm = hid.get("max_mm")
        if max_mm is None:
            rain_cls = ""
            max_badge = "s/d"
        elif max_mm >= 60:
            rain_cls = "bad"
            max_badge = f"Máx. {max_mm:.1f} mm"
        elif max_mm >= 25:
            rain_cls = "warn"
            max_badge = f"Máx. {max_mm:.1f} mm"
        else:
            rain_cls = "good"
            max_badge = f"Máx. {max_mm:.1f} mm" if max_mm > 0 else "0.0 mm"

        cleaned_hid = clean_hidraulica_names(hid["stations"])
        valid_hid = [(name, mm) for name, mm in cleaned_hid if mm is not None]
        display_hid = valid_hid if valid_hid else cleaned_hid
        rain_items = "".join(
            f'<div class="rain-item"><span>{escape(name)}</span>'
            f'<strong>{f"{mm:.1f} mm" if mm is not None else "s/d"}</strong></div>'
            for name, mm in display_hid
        )
        local_sensors.append(
            f'<div class="station {rain_cls}">'
            f'  <div class="station-top"><span class="station-name">💧 Red Pluviométrica (Hidráulica ER)</span>'
            f'  <span class="station-val">{escape(max_badge)}</span></div>'
            f'  <div class="rain-grid">{rain_items}</div>'
            f'  <div class="sub muted">Registros diarios de Islas del Ibicuy (Prefectura / Comisaría / Destacamento)</div>'
            f'</div>'
        )
    if local_sensors:
        weather_html += '<div style="margin-top:12px">' + "".join(local_sensors) + "</div>"

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; connect-src https://abacus.jasoncameron.dev; base-uri 'none'; form-action 'none';">
  <meta name="author" content="Fabricio Agustín Sosa Leonetti">
  <link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>🌊</text></svg>">
  <title>Alerta Río — Villa Paranacito</title>
  <style>
    :root {{
      --bg: #f1f5f9; --card: #ffffff; --surface: #f8fafc; --text: #0f172a; --muted: #475569;
      --border: #cbd5e1; --good: #16a34a; --warn: #d97706; --bad: #dc2626; --accent: #0369a1;
      --pill-bg: #e2e8f0;
      --good-bg: #dcfce7; --good-fg: #166534;
      --warn-bg: #fef3c7; --warn-fg: #92400e;
      --bad-bg: #fee2e2; --bad-fg: #991b1b;
      --info-bg: #e0f2fe; --info-fg: #075985;
    }}
    [data-theme="dark"] {{
      --bg: #0f172a; --card: #1e293b; --surface: #0f172a; --text: #f1f5f9; --muted: #94a3b8;
      --border: #334155; --good: #22c55e; --warn: #f59e0b; --bad: #ef4444; --accent: #38bdf8;
      --pill-bg: #334155;
      --good-bg: rgba(34,197,94,.18); --good-fg: #86efac;
      --warn-bg: rgba(245,158,11,.2); --warn-fg: #fcd34d;
      --bad-bg: rgba(239,68,68,.22); --bad-fg: #fca5a5;
      --info-bg: rgba(56,189,248,.2); --info-fg: #7dd3fc;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg); color: var(--text); line-height: 1.45; padding: 16px;
      transition: background .2s, color .2s;
    }}
    .wrap {{ max-width: 680px; margin: 0 auto; }}
    header {{ text-align: center; margin-bottom: 16px; }}
    header h1 {{ margin: 0; font-size: 1.4rem; }}
    header p {{ margin: 4px 0 0; color: var(--muted); font-size: 0.9rem; }}
    .header-meta {{
      margin-top: 10px; display: flex; align-items: center; justify-content: center;
      gap: 10px; flex-wrap: wrap;
    }}
    .dev-badge {{
      font-size: 0.84rem; font-weight: 600; color: var(--muted);
      background: var(--card); border: 1px solid var(--border);
      padding: 6px 12px; border-radius: 999px;
    }}
    .theme-btn {{
      border: 1px solid var(--border); background: var(--card); color: var(--text);
      padding: 6px 12px; border-radius: 999px; font-size: 0.84rem; font-weight: 600; cursor: pointer;
    }}
    .theme-btn:focus-visible, .cta:focus-visible {{
      outline: 2px solid var(--accent); outline-offset: 2px;
    }}
    .card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: 14px; padding: 16px; margin-bottom: 14px;
    }}
    .hero-val {{ font-size: 2.6rem; font-weight: 800; letter-spacing: -1px; line-height: 1.1; margin: 4px 0; }}
    .pill {{
      display: inline-block; padding: 4px 10px; border-radius: 999px;
      font-weight: 600; font-size: 0.88rem; background: var(--pill-bg);
    }}
    .pill.good {{ background: var(--good-bg); color: var(--good-fg); }}
    .pill.warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .pill.bad {{ background: var(--bad-bg); color: var(--bad-fg); }}
    .pill.info {{ background: var(--info-bg); color: var(--info-fg); }}
    .bar {{ height: 10px; background: var(--surface); border: 1px solid var(--border); border-radius: 999px; overflow: hidden; margin: 12px 0 6px; }}
    .bar-fill {{ width: 100%; height: 100%; background: linear-gradient(90deg, var(--good) 0%, var(--good) 76.67%, var(--warn) 76.67%, var(--warn) 86.67%, var(--bad) 86.67%, var(--bad) 100%); transition: clip-path .3s; }}
    .bar-labels {{ position: relative; height: 18px; font-size: 0.76rem; color: var(--muted); }}
    .bar-labels span {{ position: absolute; top: 0; white-space: nowrap; }}
    .bar-labels .lbl-0 {{ left: 0; }}
    .bar-labels .lbl-alert {{ left: 76.67%; transform: translateX(-50%); }}
    .bar-labels .lbl-evac {{ left: 86.67%; transform: translateX(-50%); }}
    .bar-labels .lbl-max {{ right: 0; }}
    .summary {{ margin: 12px 0 0; font-size: 0.96rem; }}
    .chips {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 10px; }}
    .chip {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 8px; text-align: center; }}
    .chip span {{ display: block; font-size: 0.75rem; color: var(--muted); }}
    .chip strong {{ font-size: 0.98rem; }}
    h2 {{ margin: 0 0 10px; font-size: 1.05rem; color: var(--accent); }}
    .station {{
      padding: 10px 12px; border-radius: 10px; background: var(--surface);
      border: 1px solid var(--border); border-left: 4px solid var(--border); margin-bottom: 8px;
    }}
    .station.good {{ border-left-color: var(--good); }}
    .station.warn {{ border-left-color: var(--warn); }}
    .station.bad {{ border-left-color: var(--bad); }}
    .station-top {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }}
    .station-name {{ font-weight: 700; font-size: 0.96rem; }}
    .station-val {{ font-family: ui-monospace, SFMono-Regular, monospace; font-weight: 700; font-size: 0.98rem; }}
    .diff {{ font-weight: 500; color: var(--muted); font-size: 0.85rem; }}
    .sub {{ font-size: 0.83rem; margin-top: 2px; padding-left: 4px; }}
    .muted {{ color: var(--muted); }}
    .wx-grid {{ display: grid; gap: 6px; font-size: 0.93rem; }}
    .rain-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 6px 10px; margin-top: 8px; font-size: 0.85rem; }}
    .rain-item {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; padding: 4px 8px; border-radius: 6px; background: var(--card); }}
    .rain-item span {{ color: var(--muted); }}
    .rain-item strong {{ white-space: nowrap; }}
    .label {{ color: var(--muted); margin-right: 6px; }}
    .cta {{
      display: block; text-align: center; text-decoration: none; font-weight: 700;
      background: #0369a1; color: #fff; padding: 12px 16px; border-radius: 12px; margin-top: 8px;
    }}
    .cta:hover {{ filter: brightness(1.08); }}
    footer {{ text-align: center; color: var(--muted); font-size: 0.8rem; margin: 16px 0 8px; }}
    @media (max-width: 480px) {{
      body {{ padding: 10px; }}
      .card {{ padding: 12px; }}
      .chips {{ grid-template-columns: repeat(2, 1fr); }}
    }}
  </style>
  <script>
    (function() {{
      try {{
        var saved = localStorage.getItem("theme");
        var prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
        if (saved === "dark" || (saved === null && prefersDark)) {{
          document.documentElement.setAttribute("data-theme", "dark");
        }}
      }} catch (e) {{}}
    }})();
  </script>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>🌊 Alerta Río — Villa Paranacito</h1>
      <p>Actualizado: {escape(now_arg)} (ARG)</p>
      <div class="header-meta">
        <span class="dev-badge">👁️ Visitas: <span id="visitCount">...</span></span>
        <button type="button" id="themeToggle" class="theme-btn" aria-pressed="false">🌙 Modo oscuro</button>
        <span class="dev-badge">Desarrollado por Fabricio Agustín Sosa Leonetti</span>
      </div>
    </header>

    <section class="card">
      <div class="pill {status_class}">{escape(status_text)}</div>
      <div class="hero-val">{current_val:.2f} m</div>
      <div><strong>{escape(trend_text)}</strong> • <span class="muted">Dato oficial: {escape(latest_dt_str)}</span></div>
      <div class="bar"><div class="bar-fill" style="clip-path:inset(0 {100 - pct}% 0 0 round 999px)"></div></div>
      <div class="bar-labels"><span class="lbl-0">0 m</span><span class="lbl-alert">2,30</span><span class="lbl-evac">2,60</span><span class="lbl-max">3 m</span></div>
      <div style="margin-top:12px">
        <strong>🧭 Riesgo de repunte (24–72 hs):</strong> {risk_badge}
        <div class="sub muted">{escape(risk_detail)}</div>
      </div>
      <p class="summary">{escape(summary)}</p>
      <div class="chips">{history_html}</div>
    </section>

    <section class="card">
      <h2>🌬️ Clima y Sudestada (Villa Paranacito)</h2>
      {weather_html}
    </section>

    <section class="card">
      <h2>🌲 Río Iguazú (cuenca alta)</h2>
      {"".join(grouped_cards["iguazu"])}
    </section>

    <section class="card">
      <h2>🛰️ Río Paraná (bajada desde el norte)</h2>
      {"".join(grouped_cards["parana"])}
    </section>

    <section class="card">
      <h2>🏞️ Río Uruguay y Represa Salto Grande</h2>
      {"".join(grouped_cards["uruguay"])}
    </section>

    <section class="card">
      <h2>🌿 Afluente cercano (Río Gualeguay)</h2>
      {"".join(grouped_cards["tributary"])}
    </section>

    <section class="card">
      <h2>🌊 Desembocadura / Río de la Plata (en vivo)</h2>
      {"".join(grouped_cards["plata"])}
    </section>

    <section class="card" style="text-align:center">
      <div><strong>¿Querés recibir las alertas automáticas en tu celular?</strong></div>
      <div class="muted" style="font-size:0.88rem;margin:4px 0 8px">Canal gratuito y de solo lectura en Telegram (reportes cada 30 min de 08:00 a 00:00 hs + avisos urgentes).</div>
      <a class="cta" href="{TELEGRAM_CHANNEL_URL}" target="_blank" rel="noopener">📲 Unirse al canal @Alertas_Villa_Paranacito</a>
    </section>

    <footer>
      Fuentes oficiales: Prefectura Naval Argentina (en vivo) • Instituto Nacional del Agua (INA) • INTA SIGA (Estación Cerro) • Hidráulica de Entre Ríos • AFE / DNOyL (tiempos de onda) • Open-Meteo.<br>
      Colores: 🔴 Alerta o Evacuación • 🟡 Precaución (subiendo) • 🟢 Normal.<br><br>
      <strong>© 2026 Fabricio Agustín Sosa Leonetti. Todos los derechos reservados.</strong><br>
      <span>Uso exclusivamente informativo. Ante emergencias hídricas, seguir siempre las indicaciones oficiales de Prefectura Naval Argentina y Defensa Civil. Prohibida la copia, reproducción o redistribución no autorizada de este sitio o su diseño. Consultas o sugerencias: escribir por privado.</span>
    </footer>
  </div>
  <script>
    (function() {{
      var btn = document.getElementById("themeToggle");
      function sync() {{
        var dark = document.documentElement.getAttribute("data-theme") === "dark";
        btn.textContent = dark ? "☀️ Modo claro" : "🌙 Modo oscuro";
        btn.setAttribute("aria-pressed", String(dark));
      }}
      btn.addEventListener("click", function() {{
        var dark = document.documentElement.getAttribute("data-theme") === "dark";
        if (dark) {{
          document.documentElement.removeAttribute("data-theme");
          try {{ localStorage.setItem("theme", "light"); }} catch (e) {{}}
        }} else {{
          document.documentElement.setAttribute("data-theme", "dark");
          try {{ localStorage.setItem("theme", "dark"); }} catch (e) {{}}
        }}
        sync();
      }});
      sync();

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


def main() -> int:
    main_obs, all_obs = fetch_all_stations()
    wx = analyze_weather(fetch_weather())
    siga = fetch_siga_inta()
    hid = fetch_hidraulica_rain()

    if OUTPUT_HTML_PATH:
        write_html_output(OUTPUT_HTML_PATH, build_html_page(main_obs, all_obs, wx, siga=siga, hid=hid))

    state = load_alert_state()
    force = (
        "--force" in sys.argv
        or "--dry-run" in sys.argv
        or os.environ.get("FORCE_SEND", "").lower() == "true"
    )
    send_now, reason, is_urgent, sent_slot = should_send_now(main_obs, all_obs, wx, force=force, state=state)
    message = build_message(main_obs, all_obs, wx, siga=siga, hid=hid, reason=reason)

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = parse_chat_ids(os.environ.get("TELEGRAM_CHAT_ID", ""))

    if "--dry-run" in sys.argv or not token or not chat_ids:
        print(f"--- MODO PRUEBA ({reason}) ---")
        print(message)
        if not token or not chat_ids:
            print("\nFaltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID para enviar.", file=sys.stderr)
        return 0

    if not send_now:
        print(f"Sin envío en este horario ({reason}).")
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
