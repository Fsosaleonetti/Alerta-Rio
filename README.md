# Monitor Hidrometeorológico — Villa Paranacito

Bot automático en Python (sin dependencias externas, solo librería estándar) que monitorea **Villa Paranacito**, los ríos **Paraná** y **Uruguay**, la represa **Salto Grande**, el afluente **Río Gualeguay**, el **Río de la Plata** (en vivo), la estación automática **INTA SIGA (Cerro)**, la **Red Pluviométrica de Hidráulica de Entre Ríos** y el pronóstico de **viento/sudestada y lluvia** (Open-Meteo). Publica una web estática en **GitHub Pages** y envía reportes por **Telegram** vía **GitHub Actions** (con apoyo de `api/prefectura.js` en Vercel para consultar Prefectura en vivo).

## Qué informa cada reporte
- **Resumen en lenguaje cotidiano:** Estado general, distancia al umbral de alerta/evacuación, tendencia y situación aguas arriba / sudestada.
- **Estación principal (Villa Paranacito — INA ID `43` + Prefectura en vivo):**
  - Altura actual, fecha/hora oficial, últimos 4 registros y tendencia (`CRECE`, `BAJA`, `ESTABLE`).
  - Umbrales Prefectura: Normal (`< 2,30 m`), Alerta (`≥ 2,30 m`), Evacuación (`≥ 2,60 m`), Aguas bajas (`≤ 1,10 m`).
- **Clima, lluvia local y riesgo de sudestada:**
  - Open-Meteo: temperatura, viento actual, ráfagas y lluvia acumulada en 24 hs / 72 hs.
  - Estación Automática INTA (Cerro) y Red Pluviométrica de Hidráulica de Entre Ríos (Islas del Ibicuy).
  - Detección de viento del cuadrante E/SE/S (`90°–200°`) con intensidad `≥ 25 km/h` o ráfagas `≥ 40 km/h` (fuerte si `≥ 35 / 50 km/h`).
- **Contexto de cuenca (priorizando desembocadura y tramos cercanos):**
  - **Desembocadura / Río de la Plata (en vivo):** San Fernando (`52`), Buenos Aires (`85`).
  - **Río Paraná:** Santa Fe (`30`), Rosario (`34`), San Pedro (`38`), Ibicuy (`45`).
  - **Afluente cercano:** Puerto Ruiz / Río Gualeguay (`46`).
  - **Río Uruguay y Salto Grande:** Paso de los Libres (`72`), Monte Caseros (`74`), Embalse (`77`), Abajo (`78`), Concordia (`79`), Concepción del Uruguay (`81`), Gualeguaychú (`99`), Boca Gualeguaychú (`84`), Nueva Palmira (`3280` — dato horario).
  - **Río Iguazú (cuenca alta):** Andresito (`8`), Puerto Iguazú (`9`).

## Frecuencia y Modos de Ejecución
- **Actualización continua (cada 30 min, cron `*/30 * * * *`):** Regenera la web de GitHub Pages en cada corrida.
- **Reportes en Telegram (08:00 a 00:00 hs ARG):** Envía actualizaciones cada **30 minutos** en silencio (`disable_notification=True`).
- **Avisos urgentes (con sonido, cooldown de 6 hs, incluso de noche si aplica):** Se disparan si:
  - Villa Paranacito está en evacuación (`+0.02 m`), en alerta (`+0.03 m`), o sube rápido (`+0.10 m`).
  - Nueva Palmira, San Fernando o Buenos Aires suben `≥ 0.25 m` en ~3 hs.
  - Hay pronóstico de **sudestada fuerte** (`≥ 35 km/h` o ráfagas `≥ 50 km/h` del E/SE/S).
- **Bajo demanda:** Desde GitHub Actions (`Run workflow` / `workflow_dispatch`, opcional `force_send`) o pasando `--force` / `FORCE_SEND=true`.

## Prueba local (Sin enviar a Telegram)
```bash
python bot.py --dry-run
```

## Prueba local con Docker (Web)
Para levantar la página web con datos reales en `http://localhost:8080` sin enviar mensajes a Telegram:
```bash
docker compose up --build
```
Para refrescar los datos con el contenedor corriendo:
```bash
docker compose exec alerta-rio python bot.py --dry-run
```
