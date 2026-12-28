import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# Configuración de la estación: Villa Paranacito (Prefectura Naval Argentina - Red INA)
STATION_NAME = "Villa Paranacito"
RIVER_NAME = "Río La Tinta / Delta"
SERIES_ID = 43
ALERT_LEVEL = 2.30
EVACUATION_LEVEL = 2.60
LOW_WATER_LEVEL = 1.10

ARG_TZ = timezone(timedelta(hours=-3))
INA_API_URL = f"https://alerta.ina.gob.ar/a5/obs/puntual/series/{SERIES_ID}/observaciones"


def fetch_observations(days: int = 7) -> list[dict]:
    """Descarga las observaciones recientes desde la API del INA."""
    now_utc = datetime.now(timezone.utc)
    timestart = (now_utc - timedelta(days=days)).strftime("%Y-%m-%d")
    timeend = (now_utc + timedelta(days=1)).strftime("%Y-%m-%d")

    params = urllib.parse.urlencode({"timestart": timestart, "timeend": timeend})
    url = f"{INA_API_URL}?{params}"

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ParanacitoAlertBot/1.0"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    # Ordenar cronológicamente por timestart
    valid = [row for row in data if row.get("valor") is not None and row.get("timestart")]
    valid.sort(key=lambda r: r["timestart"])
    return valid


def parse_iso_to_arg(iso_str: str) -> datetime:
    """Convierte un timestamp ISO UTC a hora local de Argentina (UTC-3)."""
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    return dt.astimezone(ARG_TZ)


def get_status_label(level: float) -> str:
    """Devuelve el estado según los umbrales oficiales de Prefectura."""
    if level >= EVACUATION_LEVEL:
        return f"🚨 EVACUACIÓN (supera {EVACUATION_LEVEL:.2f} m)"
    if level >= ALERT_LEVEL:
        return f"⚠️ ALERTA (supera {ALERT_LEVEL:.2f} m)"
    if level <= LOW_WATER_LEVEL:
        return f"⬇️ AGUAS BAJAS (≤ {LOW_WATER_LEVEL:.2f} m)"
    return f"🟢 NORMAL (alerta desde {ALERT_LEVEL:.2f} m)"


def get_trend_label(current: float, previous: float | None) -> str:
    """Calcula la tendencia comparando con la medición anterior."""
    if previous is None:
        return "ℹ️ Sin dato previo para comparar"

    diff = current - previous
    if diff > 0.005:
        return f"📈 CRECE (+{diff:.2f} m respecto al registro anterior)"
    if diff < -0.005:
        return f"📉 BAJA ({diff:.2f} m respecto al registro anterior)"
    return "➡️ ESTABLE (sin cambios respecto al registro anterior)"


def build_message(observations: list[dict]) -> str:
    """Arma el mensaje formateado para Telegram."""
    if not observations:
        return (
            f"🌊 *Reporte {STATION_NAME}*\n\n"
            "❌ No se recibieron mediciones recientes desde la API del INA.\n"
            "Podés consultar manualmente en: https://alerta.ina.gob.ar/"
        )

    latest = observations[-1]
    previous = observations[-2] if len(observations) >= 2 else None

    current_val = float(latest["valor"])
    prev_val = float(previous["valor"]) if previous else None
    latest_dt = parse_iso_to_arg(latest["timestart"])

    status = get_status_label(current_val)
    trend = get_trend_label(current_val, prev_val)

    # Distancia a umbrales relevantes
    if current_val < ALERT_LEVEL:
        margin_text = f"Faltan *{ALERT_LEVEL - current_val:.2f} m* para nivel de alerta ({ALERT_LEVEL:.2f} m)."
    elif current_val < EVACUATION_LEVEL:
        margin_text = f"Faltan *{EVACUATION_LEVEL - current_val:.2f} m* para nivel de evacuación ({EVACUATION_LEVEL:.2f} m)."
    else:
        margin_text = f"Supera el nivel de evacuación por *{current_val - EVACUATION_LEVEL:.2f} m*."

    # Últimos registros (hasta 4)
    recent = observations[-4:]
    history_lines = []
    for obs in recent:
        dt = parse_iso_to_arg(obs["timestart"]).strftime("%d/%m %H:%M")
        val = float(obs["valor"])
        history_lines.append(f"  • {dt}: *{val:.2f} m*")

    now_arg = datetime.now(ARG_TZ).strftime("%d/%m/%Y %H:%M")

    lines = [
        f"🌊 *Estado del agua — {STATION_NAME}*",
        f"📍 _{RIVER_NAME} (Prefectura / INA)_",
        "",
        f"📏 *Altura actual:* `{current_val:.2f} m`",
        f"🕒 *Dato de:* {latest_dt.strftime('%d/%m/%Y %H:%M')} hs",
        f"📊 *Tendencia:* {trend}",
        f"🚦 *Estado:* {status}",
        f"ℹ️ {margin_text}",
        "",
        "📅 *Últimos registros:*",
        *history_lines,
        "",
        f"_Reporte automático: {now_arg} hs (ARG)_",
    ]
    return "\n".join(lines)


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    """Envía el mensaje al chat de Telegram usando la Bot API."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "Markdown",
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
            raise RuntimeError(f"Error de Telegram API: {result}")


def main() -> int:
    try:
        observations = fetch_observations(days=7)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print(f"Error al consultar la API del INA: {exc}", file=sys.stderr)
        return 1

    message = build_message(observations)

    # Modo prueba local si no hay credenciales configuradas
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    if "--dry-run" in sys.argv or not token or not chat_id:
        print("--- MODO PRUEBA (no se envió a Telegram) ---")
        print(message)
        if not token or not chat_id:
            print("\nFaltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID para enviar.", file=sys.stderr)
        return 0

    try:
        send_telegram_message(token, chat_id, message)
        print("Alerta enviada correctamente a Telegram.")
    except (urllib.error.URLError, RuntimeError) as exc:
        print(f"Error al enviar mensaje a Telegram: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
