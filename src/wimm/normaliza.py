"""Normalização de nomes e identificadores (CPF, CNPJ, título de eleitor).

Regra de privacidade: o CPF completo só existe em memória durante a transformação e no arquivo
bruto local. O que é gravado em staging/núcleo é:

- ``cpf_hash``      SHA-256 de (sal local + CPF) — para cruzar fontes que têm CPF completo;
- ``cpf_meio6``     os 6 dígitos centrais — para casar com fontes que mascaram o CPF
                    (Receita, folha do Estado, TCE-PB);
- ``cpf_mascarado`` ``***.456.789-**`` — único formato que pode ir para o site.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

_NAO_LETRA = re.compile(r"[^A-Z ]+")
_ESPACOS = re.compile(r"\s+")
_NAO_DIGITO = re.compile(r"\D+")
# valores que as fontes usam para "sem informação"
_NULOS = {"", "#NULO", "#NULO#", "#NE", "#NE#", "-1", "-3", "-4", "NAO DIVULGAVEL"}


def _vazio(valor: object) -> bool:
    return valor is None or str(valor).strip().upper() in _NULOS


def remover_acentos(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")


def normalizar_nome(nome: str | None) -> str | None:
    """Maiúsculo, sem acento, só letras e um espaço entre palavras.

    >>> normalizar_nome("  José   d'Ávila-Neto ")
    'JOSE D AVILA NETO'
    """
    if _vazio(nome):
        return None
    texto = remover_acentos(str(nome)).upper()
    texto = _NAO_LETRA.sub(" ", texto)
    texto = _ESPACOS.sub(" ", texto).strip()
    return texto or None


def apenas_digitos(valor: object) -> str:
    return "" if valor is None else _NAO_DIGITO.sub("", str(valor))


# ---------------------------------------------------------------- CPF


def _dv_cpf(base: str) -> str:
    digitos = ""
    for tamanho in (9, 10):
        numeros = base + digitos
        soma = sum(
            int(d) * peso for d, peso in zip(numeros, range(tamanho + 1, 1, -1), strict=True)
        )
        resto = (soma * 10) % 11
        digitos += str(0 if resto == 10 else resto)
    return digitos


def cpf_valido(cpf: str | None) -> bool:
    d = apenas_digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    return _dv_cpf(d[:9]) == d[9:]


def normalizar_cpf(valor: object) -> str | None:
    """Devolve o CPF com 11 dígitos (completa zeros à esquerda) ou ``None`` se inválido/ausente.

    Fontes como o TSE às vezes gravam o CPF como número, perdendo zeros à esquerda.
    """
    if _vazio(valor):
        return None
    d = apenas_digitos(valor)
    if not 1 <= len(d) <= 11:
        return None
    d = d.zfill(11)
    return d if cpf_valido(d) else None


def cpf_hash(cpf: str | None, sal: str) -> str | None:
    cpf = normalizar_cpf(cpf)
    if cpf is None:
        return None
    if not sal:
        raise ValueError("sal vazio: hash de CPF sem sal é reversível por força bruta")
    return hashlib.sha256(f"{sal}:cpf:{cpf}".encode()).hexdigest()


def cpf_meio6(cpf: str | None) -> str | None:
    cpf = normalizar_cpf(cpf)
    return cpf[3:9] if cpf else None


def cpf_mascarado(cpf: str | None) -> str | None:
    """Formato de exibição usado pelos portais oficiais: ``***.456.789-**``."""
    cpf = normalizar_cpf(cpf)
    return f"***.{cpf[3:6]}.{cpf[6:9]}-**" if cpf else None


def meio6_de_mascarado(valor: str | None) -> str | None:
    """Extrai os 6 dígitos centrais de um CPF já mascarado pela fonte.

    Aceita ``***.456.789-**`` (portais/TCE) e ``***456789**`` (Receita, sócios).
    """
    if _vazio(valor):
        return None
    texto = str(valor).strip()
    m = re.fullmatch(r"\*{3}\.?(\d{3})\.?(\d{3})-?\*{2}", texto)
    return m.group(1) + m.group(2) if m else None


# ---------------------------------------------------------------- CNPJ


def _dv_cnpj(base: str) -> str:
    digitos = ""
    for pesos in ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]):
        numeros = base + digitos
        soma = sum(int(d) * p for d, p in zip(numeros, pesos, strict=True))
        resto = soma % 11
        digitos += str(0 if resto < 2 else 11 - resto)
    return digitos


def cnpj_valido(cnpj: str | None) -> bool:
    d = apenas_digitos(cnpj)
    if len(d) != 14 or d == d[0] * 14:
        return False
    return _dv_cnpj(d[:12]) == d[12:]


def normalizar_cnpj(valor: object) -> str | None:
    """CNPJ com 14 dígitos (completa zeros à esquerda) ou ``None`` se inválido/ausente."""
    if _vazio(valor):
        return None
    d = apenas_digitos(valor)
    if not 1 <= len(d) <= 14:
        return None
    d = d.zfill(14)
    return d if cnpj_valido(d) else None


def cnpj_basico(cnpj: str | None) -> str | None:
    """Raiz de 8 dígitos (identifica a empresa; os 6 restantes identificam o estabelecimento)."""
    c = normalizar_cnpj(cnpj)
    return c[:8] if c else None


def formatar_cnpj(cnpj: str | None) -> str | None:
    c = normalizar_cnpj(cnpj)
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if c else None


def normalizar_documento(valor: object) -> tuple[str | None, str | None]:
    """Classifica um documento de fornecedor/doador: ``("cpf"|"cnpj", digitos)`` ou ``(None, None)``."""
    d = apenas_digitos(valor)
    if len(d) > 11:
        c = normalizar_cnpj(d)
        return ("cnpj", c) if c else (None, None)
    c = normalizar_cpf(d)
    if c:
        return "cpf", c
    c = normalizar_cnpj(d)
    return ("cnpj", c) if c else (None, None)


# ---------------------------------------------------------------- título de eleitor


def normalizar_titulo(valor: object) -> str | None:
    """Título de eleitor com 12 dígitos, ou ``None``. Usado só para gerar hash de identidade."""
    if _vazio(valor):
        return None
    d = apenas_digitos(valor)
    if not 1 <= len(d) <= 12 or set(d) == {"0"}:
        return None
    return d.zfill(12)


def titulo_hash(titulo: object, sal: str) -> str | None:
    t = normalizar_titulo(titulo)
    if t is None:
        return None
    if not sal:
        raise ValueError("sal vazio")
    return hashlib.sha256(f"{sal}:titulo:{t}".encode()).hexdigest()


def hash_linha(*valores: object) -> str:
    """Hash estável de uma linha (detecta mudança entre coletas)."""
    texto = "\x1f".join("" if v is None else str(v) for v in valores)
    return hashlib.sha256(texto.encode()).hexdigest()[:32]
