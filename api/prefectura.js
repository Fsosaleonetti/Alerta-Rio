module.exports = async function handler(req, res) {
  const target = "https://contenidosweb.prefecturanaval.gob.ar/alturas/";
  try {
    const upstream = await fetch(target, {
      headers: {
        "User-Agent": "Mozilla/5.0 (compatible; AlertaRioParanacito/1.0)",
        Accept: "text/html,application/xhtml+xml",
      },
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
    res.status(504).json({ error: String(err) });
  }
}
