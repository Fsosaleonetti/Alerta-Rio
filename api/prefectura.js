const https = require("node:https");

const TARGET_URL = "https://contenidosweb.prefecturanaval.gob.ar/alturas/";
const REQUEST_HEADERS = {
  "User-Agent": "Mozilla/5.0 (compatible; AlertaRioParanacito/1.0)",
  Accept: "text/html,application/xhtml+xml",
};

function fetchInsecure(url, timeoutMs = 12000) {
  return new Promise((resolve, reject) => {
    const req = https.get(
      url,
      { headers: REQUEST_HEADERS, rejectUnauthorized: false, timeout: timeoutMs },
      (resp) => {
        const chunks = [];
        resp.on("data", (chunk) => chunks.push(chunk));
        resp.on("end", () => {
          resolve({
            status: resp.statusCode || 502,
            body: Buffer.concat(chunks).toString("utf8"),
          });
        });
      }
    );
    req.on("timeout", () => req.destroy(new Error("Upstream timeout")));
    req.on("error", reject);
  });
}

module.exports = async function handler(req, res) {
  try {
    const upstream = await fetch(TARGET_URL, {
      headers: REQUEST_HEADERS,
      signal: AbortSignal.timeout(12000),
    });

    if (!upstream.ok) {
      res.status(502).json({ error: `Upstream HTTP ${upstream.status}` });
      return;
    }

    const html = await upstream.text();
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    res.setHeader("Cache-Control", "s-maxage=300, stale-while-revalidate=600");
    res.status(200).send(html);
  } catch (err) {
    try {
      const fallback = await fetchInsecure(TARGET_URL);
      if (fallback.status < 200 || fallback.status >= 300) {
        res.status(502).json({ error: `Upstream HTTP ${fallback.status}` });
        return;
      }
      res.setHeader("Content-Type", "text/html; charset=utf-8");
      res.setHeader("Cache-Control", "s-maxage=300, stale-while-revalidate=600");
      res.status(200).send(fallback.body);
    } catch (fallbackErr) {
      res.status(504).json({ error: `${err}; fallback: ${fallbackErr}` });
    }
  }
};
