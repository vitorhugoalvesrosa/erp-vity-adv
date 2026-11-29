"""Assinatura digital ICP-Brasil (PAdES) de PDFs com o certificado A1 do escritório.

Usa o certificado salvo em Administração → Certificado A1. A assinatura tem validade jurídica
(MP 2.200-2/2001) e pode ser conferida no validar.iti.gov.br.
"""

from io import BytesIO

from asn1crypto import keys as asn1_keys
from asn1crypto import x509 as asn1_x509
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
from django.utils import timezone
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers
from pyhanko_certvalidator.registry import SimpleCertificateStore


class AssinaturaErro(Exception):
    pass


def _assinante(pfx, senha):
    try:
        chave, certificado, cadeia = pkcs12.load_key_and_certificates(pfx, senha.encode() if senha else None)
    except (ValueError, TypeError) as exc:
        raise AssinaturaErro("Não foi possível abrir o certificado A1 (senha incorreta ou arquivo inválido).") from exc
    if chave is None or certificado is None:
        raise AssinaturaErro("O arquivo do certificado não contém a chave privada.")
    if certificado.not_valid_after_utc < timezone.now():
        raise AssinaturaErro(f"O certificado A1 venceu em {certificado.not_valid_after_utc:%d/%m/%Y}. Envie um certificado válido.")
    cert = asn1_x509.Certificate.load(certificado.public_bytes(Encoding.DER))
    outros = [asn1_x509.Certificate.load(c.public_bytes(Encoding.DER)) for c in (cadeia or [])]
    chave_asn1 = asn1_keys.PrivateKeyInfo.load(chave.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption()))
    return signers.SimpleSigner(
        signing_cert=cert, signing_key=chave_asn1, cert_registry=SimpleCertificateStore.from_certs([cert, *outros])
    ), certificado


def certificado_do_escritorio():
    from core.models import A1Certificate
    from core.secure_storage import decrypt_bytes, decrypt_text

    registro = A1Certificate.objects.first()
    if not registro:
        raise AssinaturaErro("Nenhum certificado A1 cadastrado. Envie em Administração → Integrações e APIs → Certificado A1.")
    try:
        return decrypt_bytes(registro.encrypted_file), decrypt_text(registro.encrypted_password)
    except Exception as exc:  # noqa: BLE001
        raise AssinaturaErro("Não foi possível ler o certificado salvo. Verifique CONFIG_ENCRYPTION_KEY.") from exc


def assinar_pdf(pdf, *, motivo="Assinado digitalmente pelo escritório", local="Brasil", pfx=None, senha=None):
    """Devolve (pdf_assinado: bytes, nome_do_titular: str). Mantém assinaturas anteriores (assinatura incremental)."""
    if pfx is None:
        pfx, senha = certificado_do_escritorio()
    assinante, certificado = _assinante(pfx, senha)
    try:
        escritor = IncrementalPdfFileWriter(BytesIO(bytes(pdf)), strict=False)
    except Exception as exc:  # noqa: BLE001 - PDF corrompido ou protegido
        raise AssinaturaErro("O arquivo não é um PDF válido ou está protegido por senha.") from exc
    existentes = len([1 for _ in fields.enumerate_sig_fields(escritor)])
    metadados = signers.PdfSignatureMetadata(
        field_name=f"AssinaturaICP{existentes + 1}",
        reason=motivo[:200],
        location=local[:100],
        md_algorithm="sha256",
        subfilter=fields.SigSeedSubFilter.PADES,
    )
    saida = BytesIO()
    signers.PdfSigner(metadados, signer=assinante).sign_pdf(escritor, output=saida)
    titular = certificado.subject.rfc4514_string()
    for atributo in certificado.subject:
        if atributo.oid.dotted_string == "2.5.4.3":  # CN
            titular = atributo.value
    return saida.getvalue(), titular
