"""Leitura de planilhas ODS (OpenDocument) só com a biblioteca padrão (zipfile + XML).

A ALPB publica verba indenizatória, folha e contratos em ODS. Cada célula devolve o valor tipado
quando a planilha o tem (``office:value`` para números, ``office:date-value`` para datas) e o
texto exibido nos outros casos.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

_TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
T = f"{{{_TABLE}}}"
TX = f"{{{_TEXT}}}"
OF = f"{{{_OFFICE}}}"
# repetições enormes (células vazias até o fim da linha) não são expandidas
MAX_REPETIR = 64


def _texto(celula: ET.Element) -> str:
    partes = []
    for p in celula.findall(f"{TX}p"):
        partes.append("".join(p.itertext()))
    return "\n".join(partes).strip()


def _valor(celula: ET.Element):
    tipo = celula.get(f"{OF}value-type")
    if tipo in ("float", "currency", "percentage"):
        bruto = celula.get(f"{OF}value")
        try:
            return Decimal(bruto).quantize(Decimal("0.01")) if bruto is not None else None
        except InvalidOperation:
            return None
    if tipo == "date":
        bruto = celula.get(f"{OF}date-value") or ""
        try:
            return date.fromisoformat(bruto[:10])
        except ValueError:
            return _texto(celula) or None
    texto = _texto(celula)
    return texto or None


def ler_ods(conteudo: bytes) -> dict[str, list[list]]:
    """Devolve ``{nome_da_aba: [linhas]}``; cada linha é uma lista de valores (None = vazio).

    Linhas vazias são descartadas e as células vazias do fim de cada linha são cortadas.
    """
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        raiz = ET.fromstring(z.read("content.xml"))
    abas: dict[str, list[list]] = {}
    for tabela in raiz.iter(f"{T}table"):
        linhas = []
        for linha in tabela.iter(f"{T}table-row"):
            celulas: list = []
            for c in linha:
                if c.tag not in (f"{T}table-cell", f"{T}covered-table-cell"):
                    continue
                rep = min(int(c.get(f"{T}number-columns-repeated", "1")), MAX_REPETIR)
                celulas.extend([_valor(c)] * rep)
            while celulas and celulas[-1] is None:
                celulas.pop()
            if celulas:
                rep_linha = min(int(linha.get(f"{T}number-rows-repeated", "1")), MAX_REPETIR)
                linhas.extend([celulas] * rep_linha)
        abas[tabela.get(f"{T}name") or f"aba{len(abas) + 1}"] = linhas
    return abas


def achar_cabecalho(linhas: list[list], obrigatorias: set[str]) -> int | None:
    """Índice da primeira linha que contém todas as colunas ``obrigatorias`` (comparação sem
    acento e sem caixa). ``None`` se o layout mudou."""
    from wimm.normaliza import normalizar_nome

    alvo = {normalizar_nome(o) for o in obrigatorias}
    for i, linha in enumerate(linhas):
        nomes = {normalizar_nome(str(c)) for c in linha if c is not None}
        if alvo <= nomes:
            return i
    return None


def montar_ods(abas: dict[str, list[list]]) -> bytes:
    """Gera um ODS mínimo (usado nos testes e em fixtures)."""
    from xml.sax.saxutils import escape

    corpo = []
    for nome, linhas in abas.items():
        corpo.append(f'<table:table table:name="{escape(nome)}">')
        for linha in linhas:
            corpo.append("<table:table-row>")
            for v in linha:
                if v is None:
                    corpo.append("<table:table-cell/>")
                elif isinstance(v, (int, float, Decimal)):
                    corpo.append(
                        f'<table:table-cell office:value-type="float" office:value="{v}">'
                        f"<text:p>{v}</text:p></table:table-cell>"
                    )
                elif isinstance(v, date):
                    corpo.append(
                        f'<table:table-cell office:value-type="date" '
                        f'office:date-value="{v.isoformat()}T00:00:00">'
                        f"<text:p>{v.strftime('%d/%m/%Y')}</text:p></table:table-cell>"
                    )
                else:
                    corpo.append(
                        '<table:table-cell office:value-type="string">'
                        f"<text:p>{escape(str(v))}</text:p></table:table-cell>"
                    )
            corpo.append("</table:table-row>")
        corpo.append("</table:table>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content xmlns:office="{_OFFICE}" xmlns:table="{_TABLE}" '
        f'xmlns:text="{_TEXT}"><office:body><office:spreadsheet>'
        + "".join(corpo)
        + "</office:spreadsheet></office:body></office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", xml)
    return buf.getvalue()
