# Bot de Alerta de Inundaciones — Villa Paranacito

Bot automático que monitorea **Villa Paranacito**, los ríos **Paraná** y **Uruguay**, la represa **Salto Grande**, el afluente **Río Gualeguay**, la desembocadura en el **Río de la Plata** (en vivo) y el pronóstico de **viento/sudestada y lluvia** (Open-Meteo), enviando reportes claros por **Telegram**.

## Qué informa cada alerta
- **Resumen en lenguaje simple** para leer rápido cómo está la situación.
- **Altura actual en Villa Paranacito**, fecha/hora del último registro, tendencia (`CRECE`, `BAJA` o `ESTABLE`) y estado frente a umbrales oficiales:
  - Normal: `< 2,30 m`
  - Alerta: `≥ 2,30 m`
  - Evacuación: `≥ 2,60 m`
- **Clima y riesgo de sudestada (próximas 24 hs):** temperatura, viento, ráfagas, aviso si hay viento del cuadrante SE/S capaz de frenar el desagüe, y lluvia esperada.
- **Estaciones aguas arriba y represas (alerta temprana):**
  - **Río Paraná:** Santa Fe, Rosario, San Pedro, Ibicuy.
  - **Río Uruguay y Represa Salto Grande:** Salto Grande (Embalse y Abajo), Concordia, Concepción del Uruguay, Boca Gualeguaychú, Nueva Palmira (dato horario).
  - **Afluente cercano:** Puerto Ruiz (Río Gualeguay).
  - **Desembocadura / Río de la Plata (en vivo):** San Fernando y Buenos Aires.

## Frecuencia de avisos
- **Reportes diarios fijos:** todos los días a las **08:00** y **20:00 hs (ARG)**.
- **Chequeos silenciosos cada 3 horas:** si no hay novedades urgentes, no molesta; solo envía un **aviso anticipado** si el río crece rápido, sigue subiendo en alerta/evacuación, sube fuerte la desembocadura o hay pronóstico de sudestada fuerte.
- **En cualquier momento:** desde GitHub Actions con **Run workflow**.

---

## Cómo configurarlo en 5 minutos (gratis en GitHub Actions)

### 1. Crear el bot en Telegram
1. En Telegram, buscá a **@BotFather** y enviale `/newbot`.
2. Elegí un nombre (ej. `Alerta Paranacito`) y un usuario terminado en `bot`.
3. Copiá el **Token** que te devuelve.

### 2. Obtener los Chat IDs (para vos, tu mamá y tu papá)
1. Cada persona que quiera recibir las alertas tiene que:
   - Buscar a **@userinfobot** en Telegram y enviarle `/start` para obtener su `Id` numérico.
   - Abrir el chat con tu bot y tocar **Iniciar / Start** (si no, Telegram no le deja enviarle mensajes).
2. También podés crear un **grupo familiar de Telegram**, agregar el bot al grupo y usar el ID del grupo.

### 3. Configurar los Secrets en GitHub
1. En tu repositorio de GitHub, andá a **Settings → Secrets and variables → Actions**.
2. Creá estos dos secretos:
   - `TELEGRAM_BOT_TOKEN` → el token de `@BotFather`.
   - `TELEGRAM_CHAT_ID` → uno o varios IDs separados por coma (ej. `1389925265,987654321`).

### 4. Probarlo al instante
1. En GitHub, andá a la pestaña **Actions**.
2. Seleccioná **Alerta Río Villa Paranacito** a la izquierda.
3. Tocá **Run workflow** para recibir el reporte completo en segundos.
