"""Integração com o Autentique (API v2, GraphQL): envio de PDFs para assinatura e acompanhamento.

A chave fica em Administração → Integrações e APIs → Autentique.
"""

import json
import secrets
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.utils import timezone

from .models import DocumentoAssinatura

URL = "https://api.autentique.com.br/v2/graphql"
TIMEOUT = 60

CRIAR = """
mutation CreateDocumentMutation($document: DocumentInput!, $signers: [SignerInput!]!, $file: Upload!) {
  createDocument(document: $document, signers: $signers, file: $file) {
    id name
    signatures { public_id name email action { name } link { short_link } }
  }
}
"""
CONSULTAR = """
query Documento($id: UUID!) {
  document(id: $id) {
    id name
    files { original signed }
    signatures {
      public_id name email action { name } link { short_link }
      viewed { created_at } signed { created_at } rejected { created_at reason }
    }
  }
}
"""
EXCLUIR = "mutation Excluir($id: UUID!) { deleteDocument(id: $id) }"
TESTE = "query { me { id name email } }"


class AutentiqueErro(Exception):
    pass


def _token():
    from core.models import IntegracaoAPI, integracao

    config = integracao(IntegracaoAPI.Servico.AUTENTIQUE)
    if not config or not config.tem_chave:
        raise AutentiqueErro(
            "O Autentique não está configurado. Cadastre o token em Administração → Integrações e APIs → Autentique."
        )
    try:
        return config.chave()
    except Exception as exc:  # noqa: BLE001
        raise AutentiqueErro("Não foi possível ler o token do Autentique. Verifique CONFIG_ENCRYPTION_KEY.") from exc


def _enviar(corpo, content_type, token=None):
    request = Request(
        URL, data=corpo, method="POST",
        headers={"Authorization": f"Bearer {token or _token()}", "Content-Type": content_type, "User-Agent": "ERP-Vity-ADV/1.0"},
    )
    try:
        with urlopen(request, timeout=TIMEOUT) as resposta:
            dados = json.loads(resposta.read() or b"{}")
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise AutentiqueErro("O Autentique recusou o token. Gere um novo em autentique.com.br → Configurações → API.") from exc
        raise AutentiqueErro(f"O Autentique respondeu com erro {exc.code}.") from exc
    except (URLError, TimeoutError, OSError, HTTPException, ValueError) as exc:
        raise AutentiqueErro(f"Não foi possível conectar ao Autentique ({type(exc).__name__}).") from exc
    if dados.get("errors"):
        mensagens = "; ".join(str(e.get("message")) for e in dados["errors"] if isinstance(e, dict))
        raise AutentiqueErro(f"O Autentique recusou o pedido: {mensagens or 'erro desconhecido'}.")
    return dados.get("data") or {}


def _graphql(query, variaveis=None, token=None):
    return _enviar(json.dumps({"query": query, "variables": variaveis or {}}).encode(), "application/json", token)


def testar(token=None):
    try:
        eu = _graphql(TESTE, token=token).get("me") or {}
    except AutentiqueErro as exc:
        return False, str(exc)
    return True, f"Conectado ao Autentique como {eu.get('name') or eu.get('email') or 'conta da API'}."


def _signer_input(signatario):
    entrada = {"action": "SIGN"}
    email = (signatario.get("email") or "").strip()
    telefone = "".join(ch for ch in signatario.get("telefone") or "" if ch.isdigit())
    if email:
        entrada["email"] = email
    elif telefone and signatario.get("via") == "whatsapp":
        entrada["phone"] = f"+{telefone if telefone.startswith('55') else '55' + telefone}"
        entrada["delivery_method"] = "DELIVERY_METHOD_WHATSAPP"
    else:
        entrada["name"] = (signatario.get("nome") or "Signatário")[:100]  # gera link para enviar manualmente
    return entrada


def enviar_documento(documento: DocumentoAssinatura, signatarios):
    """Cria o documento no Autentique. `signatarios`: [{nome, email, telefone, via}]."""
    if not signatarios:
        raise AutentiqueErro("Informe pelo menos um signatário.")
    if documento.id_autentique:
        raise AutentiqueErro("Este documento já foi enviado ao Autentique.")
    limite = "----erpvity" + secrets.token_hex(12)
    operations = json.dumps({
        "query": CRIAR,
        "variables": {
            "document": {"name": documento.titulo[:200]},
            "signers": [_signer_input(s) for s in signatarios],
            "file": None,
        },
    })
    partes = [
        f'--{limite}\r\nContent-Disposition: form-data; name="operations"\r\n\r\n{operations}\r\n'.encode(),
        f'--{limite}\r\nContent-Disposition: form-data; name="map"\r\n\r\n{{"file": ["variables.file"]}}\r\n'.encode(),
        (
            f'--{limite}\r\nContent-Disposition: form-data; name="file"; filename="{documento.nome_arquivo.replace(chr(34), "")}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + documento.pdf_atual + b"\r\n",
        f"--{limite}--\r\n".encode(),
    ]
    dados = _enviar(b"".join(partes), f"multipart/form-data; boundary={limite}")
    criado = dados.get("createDocument") or {}
    if not criado.get("id"):
        raise AutentiqueErro("O Autentique não devolveu o documento criado.")
    documento.id_autentique = criado["id"]
    documento.signatarios = _mesclar(signatarios, criado.get("signatures") or [])
    documento.status = DocumentoAssinatura.Status.ENVIADO
    documento.mensagem = "Enviado para assinatura."
    documento.save()
    return documento


def _mesclar(locais, remotos):
    resultado = []
    for i, remoto in enumerate(r for r in remotos if (r.get("action") or {}).get("name", "SIGN") == "SIGN"):
        base = dict(locais[i]) if i < len(locais) else {}
        base.update({
            "nome": remoto.get("name") or base.get("nome") or "",
            "email": remoto.get("email") or base.get("email") or "",
            "public_id": remoto.get("public_id") or "",
            "link": ((remoto.get("link") or {}).get("short_link")) or base.get("link", ""),
            "visualizado_em": (remoto.get("viewed") or {}).get("created_at") if remoto.get("viewed") else base.get("visualizado_em"),
            "assinado_em": (remoto.get("signed") or {}).get("created_at") if remoto.get("signed") else None,
            "recusado_em": (remoto.get("rejected") or {}).get("created_at") if remoto.get("rejected") else None,
            "motivo_recusa": (remoto.get("rejected") or {}).get("reason") if remoto.get("rejected") else "",
        })
        resultado.append(base)
    return resultado or locais


def _baixar(url, token):
    try:
        with urlopen(Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "ERP-Vity-ADV/1.0"}), timeout=TIMEOUT) as r:
            return r.read()
    except (HTTPError, URLError, TimeoutError, OSError, HTTPException):
        return None


def atualizar(documento: DocumentoAssinatura):
    if not documento.id_autentique:
        raise AutentiqueErro("Este documento ainda não foi enviado ao Autentique.")
    token = _token()
    remoto = (_graphql(CONSULTAR, {"id": documento.id_autentique}, token=token) or {}).get("document")
    if not remoto:
        documento.status = DocumentoAssinatura.Status.CANCELADO
        documento.mensagem = "O documento não existe mais no Autentique."
        documento.save()
        return documento
    documento.signatarios = _mesclar(documento.signatarios or [], remoto.get("signatures") or [])
    assinados = [s for s in documento.signatarios if s.get("assinado_em")]
    if any(s.get("recusado_em") for s in documento.signatarios):
        documento.status = DocumentoAssinatura.Status.RECUSADO
    elif documento.signatarios and len(assinados) == len(documento.signatarios):
        documento.status = DocumentoAssinatura.Status.ASSINADO
        url = (remoto.get("files") or {}).get("signed")
        if url and str(url).startswith("https://"):
            conteudo = _baixar(url, token)
            if conteudo and conteudo[:4] == b"%PDF":
                documento.arquivo_assinado = conteudo
    elif assinados:
        documento.status = DocumentoAssinatura.Status.PARCIAL
    else:
        documento.status = DocumentoAssinatura.Status.ENVIADO
    documento.mensagem = f"Atualizado em {timezone.localtime():%d/%m/%Y %H:%M}."
    documento.save()
    return documento


def cancelar(documento: DocumentoAssinatura):
    if documento.id_autentique and documento.status != DocumentoAssinatura.Status.ASSINADO:
        _graphql(EXCLUIR, {"id": documento.id_autentique})
    documento.status = DocumentoAssinatura.Status.CANCELADO
    documento.mensagem = "Cancelado no ERP."
    documento.save()
    return documento
