import json
import os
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
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
STATE_FILE = Path(os.environ.get("ALERT_STATE_FILE", ".alert_state.json"))
URGENT_COOLDOWN_HOURS = 6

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


UPSTREAM_STATIONS: tuple[StationConfig, ...] = (
    # Río Paraná (bajada desde el norte)
    StationConfig(30, "Santa Fe", "parana", alert=5.30, evacuation=5.70),
    StationConfig(34, "Rosario", "parana", alert=5.00, evacuation=5.25),
    StationConfig(38, "San Pedro", "parana", alert=3.40, evacuation=3.60),
    StationConfig(45, "Ibicuy", "parana", alert=2.00, evacuation=2.30),
    # Río Uruguay y Represa Salto Grande
    StationConfig(72, "Paso de los Libres", "uruguay", alert=7.50, evacuation=8.50),
    StationConfig(74, "Monte Caseros", "uruguay", alert=7.50, evacuation=8.50),
    StationConfig(77, "Salto Grande (Embalse)", "uruguay", alert=35.50, evacuation=36.00),
    StationConfig(78, "Salto Grande (Abajo)", "uruguay", alert=17.30, evacuation=17.80),
    StationConfig(79, "Concordia", "uruguay", alert=11.00, evacuation=12.50),
    StationConfig(81, "Concepción del Uruguay", "uruguay", alert=5.30, evacuation=6.30),
    StationConfig(99, "Gualeguaychú", "uruguay", alert=3.50, evacuation=3.80),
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


def fetch_all_stations() -> tuple[list[dict], dict[int, list[dict]]]:
    """Descarga en paralelo la estación principal y todas las estaciones de contexto."""
    all_ids = [MAIN_STATION_ID, *[s.series_id for s in UPSTREAM_STATIONS]]
    results: dict[int, list[dict]] = {}

    with ThreadPoolExecutor(max_workers=6) as executor:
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

    return results.get(MAIN_STATION_ID, []), results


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
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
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


def format_station_line(cfg: StationConfig, obs: list[dict]) -> tuple[str, str]:
    """Formatea una estación en renglones limpios: primero estado/nombre/altura, abajo umbral y fecha."""
    if not obs:
        return f"⚪ <b>{escape(cfg.name)}</b>: sin datos recientes", "nodata"

    latest = obs[-1]
    val = float(latest["valor"])
    diff = get_station_diff(obs)

    # Flecha y variación
    if diff is not None and diff > 0.02:
        trend_arrow = "⬆️"
        diff_str = f" (+{diff:.2f})"
    elif diff is not None and diff < -0.02:
        trend_arrow = "⬇️"
        diff_str = f" ({diff:.2f})"
    else:
        trend_arrow = "➡️"
        diff_str = " (=)"

    # Color según impacto para Villa Paranacito: rojo = malo, amarillo = precaución (sube), verde = bueno
    state = "normal"
    threshold_line = ""
    if cfg.evacuation is not None and val >= cfg.evacuation:
        color = "🔴"
        state = "evac"
        threshold_line = f"   <i>↳ 🚨 En evacuación (≥ {cfg.evacuation:.2f} m)</i>"
    elif cfg.alert is not None and val >= cfg.alert:
        color = "🔴"
        state = "alert"
        threshold_line = f"   <i>↳ ⚠️ En alerta (≥ {cfg.alert:.2f} m)</i>"
    elif diff is not None and diff > 0.02:
        color = "🟡"
        if cfg.alert is not None:
            threshold_line = f"   <i>↳ Alerta desde {cfg.alert:.2f} m</i>"
    else:
        color = "🟢"
        if cfg.alert is not None:
            threshold_line = f"   <i>↳ Alerta desde {cfg.alert:.2f} m</i>"

    dt_str = parse_iso_to_arg(latest["timestart"]).strftime("%d/%m %H:%M")
    note = f" • {escape(cfg.note)}" if cfg.note else ""

    lines = [f"{color}{trend_arrow} <b>{escape(cfg.name)}</b>: <code>{val:.2f} m</code>{diff_str}"]
    if threshold_line:
        lines.append(threshold_line)
    lines.append(f"   <i>↳ {dt_str} hs{note}</i>")
    return "\n".join(lines), state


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
    else:
        faltan = ALERT_LEVEL - main_val
        parts.append(f"El nivel en Villa Paranacito está normal (a {faltan:.2f} m del nivel de alerta).")

    if main_diff is not None and main_diff >= 0.05:
        parts.append("Viene subiendo respecto al registro anterior.")
    elif main_diff is not None and main_diff <= -0.05:
        parts.append("Viene bajando respecto al registro anterior.")

    high_up = len(upstream_states["evac"]) + len(upstream_states["alert"])
    if high_up > 0:
        parts.append(
            f"Aguas arriba hay {high_up} estaciones en alerta/evacuación (Paraná/Uruguay): esa agua tarda días en bajar hacia el Delta."
        )
    else:
        parts.append("Las estaciones de arriba (Paraná, Uruguay y Salto Grande) están en valores normales.")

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


def save_alert_state(reason: str, main_val: float) -> None:
    """Guarda el último aviso urgente enviado con su timestamp y nivel."""
    payload = {
        "last_urgent_at": datetime.now(timezone.utc).isoformat(),
        "last_reason": reason,
        "last_level": main_val,
    }
    try:
        STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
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

    return state.get("last_reason") == reason or elapsed < timedelta(hours=URGENT_COOLDOWN_HOURS)


def should_send_now(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
    force: bool,
) -> tuple[bool, str, bool]:
    """Devuelve (enviar, motivo, es_urgente)."""
    if force:
        return True, "envío manual o forzado", False

    if os.environ.get("GITHUB_EVENT_NAME", "") == "workflow_dispatch":
        return True, "ejecución manual desde GitHub", False

    now_arg = datetime.now(ARG_TZ)
    if now_arg.hour in (8, 9, 20, 21):
        return True, "reporte diario programado", False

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

    if not urgent_reason:
        for sid, label in ((3280, "Nueva Palmira"), (52, "San Fernando"), (85, "Buenos Aires")):
            jump = get_station_diff(all_obs.get(sid, []))
            if jump is not None and jump >= 0.25:
                urgent_reason = f"subida rápida en {label} (+{jump:.2f} m)"
                break

    if not urgent_reason and wx.get("strong_sudestada"):
        urgent_reason = "pronóstico de sudestada fuerte"

    if not urgent_reason:
        return False, "chequeo intermedio sin novedades urgentes", False

    state = load_alert_state()
    if is_in_urgent_cooldown(urgent_reason, main_val, state):
        return False, f"aviso urgente silenciado por cooldown ({urgent_reason})", False

    return True, f"alerta urgente: {urgent_reason}", True


def build_message(
    main_obs: list[dict],
    all_obs: dict[int, list[dict]],
    wx: dict,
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

    grouped_lines: dict[str, list[str]] = {"parana": [], "uruguay": [], "tributary": [], "plata": []}
    upstream_states: dict[str, list[str]] = {"evac": [], "alert": [], "normal": [], "nodata": []}

    for cfg in UPSTREAM_STATIONS:
        line, st = format_station_line(cfg, all_obs.get(cfg.series_id, []))
        grouped_lines[cfg.group].append(line)
        upstream_states[st].append(cfg.name)

    risk_badge, risk_detail = estimate_surge_risk(current_val, main_diff, all_obs, upstream_states, wx)
    summary = build_plain_summary(current_val, main_diff, upstream_states, wx)

    if wx.get("available"):
        if wx["sudestada_risk"]:
            se_note = "⚠️ <b>Con riesgo de sudestada hoy</b> (viento SE/S)"
        elif wx["sudestada_72h"]:
            se_note = "🟡 <b>Posible viento SE/S en 48–72 hs</b>"
        else:
            se_note = "🟢 Sin sudestada prevista en los próximos 3 días"

        rain_24 = f"<b>{wx['rain_24h']:.1f} mm</b> (prob. {wx['prob_24h']}%)"
        rain_72 = f"<b>{wx['rain_72h']:.1f} mm</b> (prob. {wx['prob_72h']}%)"
        weather_block = [
            "🌬️ <b>Clima y Sudestada (Villa Paranacito)</b>",
            f"  • Ahora: <b>{wx['temp']:.0f}°C</b> | Viento <b>{wx['wind_dir']} {wx['wind_speed']:.0f} km/h</b> (ráfagas {wx['wind_gusts']:.0f} km/h)",
            f"  • {se_note}",
            f"  • 🌧️ Lluvia 24 hs: {rain_24} | Próximos 3 días: {rain_72}",
        ]
    else:
        weather_block = ["🌬️ <b>Clima:</b> sin datos meteorológicos disponibles en este momento."]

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
        "🛰️ <b>Río Paraná (bajada desde el norte):</b>",
        *grouped_lines["parana"],
        "",
        "🏞️ <b>Río Uruguay y Represa Salto Grande:</b>",
        *grouped_lines["uruguay"],
        "",
        "🌿 <b>Afluente cercano (Río Gualeguay):</b>",
        *grouped_lines["tributary"],
        "",
        "🌊 <b>Desembocadura / Río de la Plata (en vivo):</b>",
        *grouped_lines["plata"],
        "",
        f"<i>Reporte automático: {now_arg} hs (ARG) • Fuente: INA / Prefectura / Open-Meteo</i>",
    ]
    return "\n".join(lines)


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    """Envía el mensaje a un chat de Telegram usando la Bot API."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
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


def main() -> int:
    main_obs, all_obs = fetch_all_stations()
    wx = analyze_weather(fetch_weather())

    force = "--force" in sys.argv or "--dry-run" in sys.argv
    send_now, reason, is_urgent = should_send_now(main_obs, all_obs, wx, force=force)
    message = build_message(main_obs, all_obs, wx, reason=reason)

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

    errors = []
    for cid in chat_ids:
        try:
            send_telegram_message(token, cid, message)
            print(f"Alerta enviada correctamente a Telegram (chat {cid}).")
        except (urllib.error.URLError, RuntimeError) as exc:
            errors.append(f"chat {cid}: {exc}")

    if errors:
        print("Errores al enviar a Telegram: " + "; ".join(errors), file=sys.stderr)
        return 1

    if is_urgent and main_obs:
        save_alert_state(reason, float(main_obs[-1]["valor"]))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
