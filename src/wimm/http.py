"""Cliente HTTP com retry/backoff e leitura parcial de ZIP remoto (HTTP Range)."""

from __future__ import annotations

import io
import time
import zipfile

import httpx

USER_AGENT = "whereismymoney-coletor/0.1 (transparencia; uso local)"


def cliente(transport: httpx.BaseTransport | None = None, timeout: float = 120.0) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        follow_redirects=True,
        transport=transport,
    )


def requisitar(
    http: httpx.Client, metodo: str, url: str, tentativas: int = 4, **kwargs
) -> httpx.Response:
    """Requisição com retry exponencial para erros de rede e respostas 429/5xx."""
    espera = 2.0
    for tentativa in range(1, tentativas + 1):
        try:
            resp = http.request(metodo, url, **kwargs)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
            resp.raise_for_status()
            return resp
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            definitivo = isinstance(exc, httpx.HTTPStatusError) and (
                exc.response.status_code < 500 and exc.response.status_code != 429
            )
            if definitivo or tentativa == tentativas:
                raise
            time.sleep(espera)
            espera *= 2
    raise AssertionError("inalcançável")


def versao_remota(resp: httpx.Response) -> str:
    """Identifica a versão de um arquivo remoto pelos cabeçalhos (para pular downloads iguais)."""
    h = resp.headers
    return "|".join([h.get("etag", ""), h.get("last-modified", ""), h.get("content-length", "")])


class ArquivoRemoto(io.RawIOBase):
    """Arquivo somente leitura e com ``seek`` sobre HTTP Range.

    Permite abrir com ``zipfile.ZipFile`` um ZIP de centenas de MB e extrair só um membro:
    são lidos apenas o diretório central (fim do arquivo) e os bytes do membro escolhido.
    """

    def __init__(self, http: httpx.Client, url: str, bloco: int = 1 << 20):
        super().__init__()
        self.http = http
        self.url = url
        self.bloco = bloco
        head = requisitar(http, "HEAD", url)
        if head.headers.get("accept-ranges", "").lower() != "bytes":
            raise RuntimeError(f"servidor não aceita leitura parcial: {url}")
        self.tamanho = int(head.headers["content-length"])
        self.versao = versao_remota(head)
        self.pos = 0
        self.bytes_baixados = 0
        self._cache_ini = -1
        self._cache = b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        else:
            self.pos = self.tamanho + offset
        return self.pos

    def _baixar(self, inicio: int, fim: int) -> bytes:
        resp = requisitar(self.http, "GET", self.url, headers={"Range": f"bytes={inicio}-{fim}"})
        if resp.status_code != 206:
            raise RuntimeError(f"esperava 206 Partial Content, veio {resp.status_code}")
        self.bytes_baixados += len(resp.content)
        return resp.content

    def readinto(self, buffer) -> int:
        if self.pos >= self.tamanho or len(buffer) == 0:
            return 0
        n = min(len(buffer), self.tamanho - self.pos)
        ini_cache, fim_cache = self._cache_ini, self._cache_ini + len(self._cache)
        if not (ini_cache <= self.pos and self.pos + n <= fim_cache):
            fim = min(self.pos + max(n, self.bloco), self.tamanho) - 1
            self._cache = self._baixar(self.pos, fim)
            self._cache_ini = self.pos
        desloc = self.pos - self._cache_ini
        dados = self._cache[desloc : desloc + n]
        buffer[: len(dados)] = dados
        self.pos += len(dados)
        return len(dados)


def extrair_membro_zip_remoto(
    http: httpx.Client, url: str, escolher
) -> tuple[str, bytes, ArquivoRemoto]:
    """Abre o ZIP remoto e devolve (nome, conteúdo) do primeiro membro em que ``escolher(nome)``."""
    remoto = ArquivoRemoto(http, url)
    with zipfile.ZipFile(remoto) as z:
        nomes = [n for n in z.namelist() if escolher(n)]
        if not nomes:
            raise FileNotFoundError(f"nenhum membro aceito em {url}: {z.namelist()[:10]}")
        return nomes[0], z.read(nomes[0]), remoto
