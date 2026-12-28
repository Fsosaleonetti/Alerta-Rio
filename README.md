# Monitor Hidrometeorológico — Villa Paranacito

Bot automático en Python (sin dependencias externas, solo librería estándar) que monitorea **Villa Paranacito**, los ríos **Paraná** y **Uruguay**, la represa **Salto Grande**, el afluente **Río Gualeguay**, el **Río de la Plata** (en vivo) y el pronóstico de **viento/sudestada y lluvia** (Open-Meteo), enviando reportes por **Telegram** vía **GitHub Actions**.

## Qué informa cada reporte
- **Resumen en lenguaje cotidiano:** Estado general, distancia al umbral de alerta/evacuación, tendencia y situación aguas arriba / sudestada.
- **Estación principal (Villa Paranacito — INA ID `43`):**
  - Altura actual, fecha/hora oficial, últimos 4 registros y tendencia (`CRECE`, `BAJA`, `ESTABLE`).
  - Umbrales Prefectura: Normal (`< 2,30 m`), Alerta (`≥ 2,30 m`), Evacuación (`≥ 2,60 m`), Aguas bajas (`≤ 1,10 m`).
- **Clima y riesgo de sudestada (Open-Meteo, próximas 24 hs):**
  - Temperatura, viento actual, ráfagas y lluvia acumulada en 24 hs.
  - Detección de viento del cuadrante E/SE/S (`90°–200°`) con intensidad `≥ 25 km/h` o ráfagas `≥ 40 km/h` (fuerte si `≥ 35 / 50 km/h`).
- **Contexto de cuenca (alerta temprana):**
  - **Río Iguazú (cuenca alta):** Andresito (`8`), Puerto Iguazú (`9`).
  - **Río Paraná:** Santa Fe (`30`), Rosario (`34`), San Pedro (`38`), Ibicuy (`45`).
  - **Río Uruguay y Salto Grande:** Paso de los Libres (`72`), Monte Caseros (`74`), Embalse (`77`), Abajo (`78`), Concordia (`79`), Concepción del Uruguay (`81`), Gualeguaychú (`99`), Boca Gualeguaychú (`84`), Nueva Palmira (`3280` — dato horario).
  - **Afluente cercano:** Puerto Ruiz / Río Gualeguay (`46`).
  - **Desembocadura / Río de la Plata (en vivo):** San Fernando (`52`), Buenos Aires (`85`).

## Frecuencia y Modos de Ejecución
- **Reportes diarios fijos:** todos los días a las **08:00 y 20:00 hs ARG** (cron `0 2,5,8,11,14,17,20,23 * * *` en UTC).
- **Chequeos silenciosos cada 3 hs:** solo disparan **aviso anticipado** si:
  - Villa Paranacito está en evacuación (`+0.02 m`), en alerta (`+0.03 m`), o sube rápido (`+0.10 m`).
  - Nueva Palmira, San Fernando o Buenos Aires suben `≥ 0.25 m` en ~3 hs.
  - Hay pronóstico de **sudestada fuerte** (`≥ 35 km/h` o ráfagas `≥ 50 km/h` del E/SE/S).
- **Bajo demanda:** Desde GitHub Actions (`Run workflow` / `workflow_dispatch`).

## Prueba local (Sin enviar a Telegram)
```bash
python bot.py --dry-run
