// Ponto de acesso no Brasil para a API pública do DataJud (CNJ), que não responde a buscas de fora do país.
// Só repassa a busca de UM processo por número: POST {alias, numeroProcesso}. Exige o PROXY_TOKEN do ERP.
const ALIAS = /^[a-z]{2,5}(-[a-z]{2})?[0-9]{0,2}$/;

module.exports = async (req, res) => {
  const token = process.env.PROXY_TOKEN || "";
  if (!token || req.headers["x-proxy-token"] !== token) {
    res.status(401).json({ message: "Token inválido." });
    return;
  }
  if (req.method !== "POST") {
    res.status(405).json({ message: "Use POST." });
    return;
  }
  const corpo = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};
  const alias = String(corpo.alias || "");
  const numero = String(corpo.numeroProcesso || "");
  if (!ALIAS.test(alias) || !/^[0-9]{20}$/.test(numero)) {
    res.status(400).json({ message: "Informe alias do tribunal e numeroProcesso com 20 dígitos." });
    return;
  }
  const chave = String(req.headers["x-datajud-key"] || process.env.DATAJUD_API_KEY || "");
  try {
    const resposta = await fetch(`https://api-publica.datajud.cnj.jus.br/api_publica_${alias}/_search`, {
      method: "POST",
      headers: { Authorization: `APIKey ${chave}`, "Content-Type": "application/json", "User-Agent": "ERP-Vity-ADV/1.0" },
      body: JSON.stringify({ query: { match: { numeroProcesso: numero } }, size: 10 }),
    });
    res.setHeader("Content-Type", resposta.headers.get("content-type") || "application/json");
    res.status(resposta.status).send(Buffer.from(await resposta.arrayBuffer()));
  } catch (erro) {
    res.status(502).json({ message: "Falha ao consultar o DataJud." });
  }
};
