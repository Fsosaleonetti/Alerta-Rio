# Bot de Alerta de Inundaciones — Villa Paranacito

Bot automático que consulta dos veces por día (08:00 y 20:00 hs de Argentina) la altura del río en **Villa Paranacito** desde la API oficial del **Instituto Nacional del Agua (INA / Prefectura Naval Argentina)** y envía un reporte por **Telegram**.

## Qué informa cada alerta
- **Altura actual** en metros y fecha/hora del último registro.
- **Tendencia** (`CRECE`, `BAJA` o `ESTABLE`) comparada con el registro anterior.
- **Estado frente a umbrales oficiales:**
  - Normal: `< 2,30 m`
  - Alerta: `≥ 2,30 m`
  - Evacuación: `≥ 2,60 m`
- **Historial reciente** de los últimos 4 registros.

---

## Cómo configurarlo en 5 minutos (gratis en GitHub Actions)

### 1. Crear el bot en Telegram
1. En Telegram, buscá a **@BotFather** y enviale `/newbot`.
2. Elegí un nombre (ej. `Alerta Paranacito`) y un usuario terminado en `bot` (ej. `paranacito_alerta_bot`).
3. Copiá el **Token** que te devuelve (tiene un formato como `123456789:ABCdef...`).

### 2. Obtener tu Chat ID
1. Buscá a **@userinfobot** en Telegram y enviale `/start` (o cualquier mensaje).
2. Te va a responder con tu `Id` numérico (ej. `987654321`).
3. **Importante:** abrí el chat con tu bot nuevo y tocale **Iniciar / Start** (si no, Telegram no le deja enviarte mensajes).

### 3. Subir a GitHub y configurar los Secrets
1. Creá un repositorio nuevo en GitHub (puede ser **privado** o público) y subí el contenido de esta carpeta (`bot.py` y `.github/workflows/alerta_paranacito.yml`).
2. En tu repositorio de GitHub, andá a **Settings → Secrets and variables → Actions**.
3. Tocá **New repository secret** y creá estos dos secretos:
   - `TELEGRAM_BOT_TOKEN` → pegá el token de `@BotFather`.
   - `TELEGRAM_CHAT_ID` → pegá tu ID numérico.

### 4. Probarlo al instante
1. En GitHub, andá a la pestaña **Actions**.
2. Seleccioná **Alerta Río Villa Paranacito** a la izquierda.
3. Tocá **Run workflow** para recibir tu primera alerta en segundos.

A partir de ahí, se ejecutará automáticamente todos los días a las **08:00** y **20:00 hs (ARG)**.
