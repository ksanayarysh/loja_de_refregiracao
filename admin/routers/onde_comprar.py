"""Compras → 🔎 Onde comprar: digita a peça, o admin procura nos sites dos fornecedores ao mesmo tempo
e mostra os preços lado a lado + recomendação (mais barato / mais rápido) e a margem com o nosso preço.

Como lê cada site (sem API paga): baixa a página de busca e tenta, nesta ordem,
  1) dados estruturados (JSON-LD Product / ItemList),
  2) JSON embutido na página (__NEXT_DATA__, __PRELOADED_STATE__, application/json),
  3) os "cards" do HTML (link do produto + "R$ 00,00" logo depois).
Se achar o produto mas sem preço, abre a página do produto (JSON-LD) — a Frigelar funciona assim.
Site que bloqueia robô (Shopee) aparece só com o link para abrir a busca.

O Google não entra: a API de busca do Google (Custom Search JSON API) foi desligada em 01/01/2027.
"""
import asyncio
import html as _html
import os
import json
import re
import time
import urllib.parse

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from dependencies import engine, templates, basic_auth
from routers.importar_pedido import (candidatos, _produtos, _codigos, _palavras, _tensao, _peso, _tipo)

router = APIRouter()

# frete/pix: estimativa para a recomendação (o preço exato do frete só aparece no carrinho de cada site)
SITES = [
    {"nome": "Eletrofrigor", "dom": "eletrofrigor.com.br", "pix": 0.03, "frete": 0,
     "nota": "retirada grátis na loja ~1h após pagar (RJ)", "rapido": True,
     "busca": ["https://www.eletrofrigor.com.br/search/?q={q}",
               "https://www.eletrofrigor.com.br/busca?q={q}",
               "https://www.eletrofrigor.com.br/catalogsearch/result/?q={q}"]},
    {"nome": "Frigelar", "dom": "frigelar.com.br", "pix": 0.07, "frete": 40,
     "nota": "frete ~R$ 25–40 por entrega, até 7 dias úteis",
     "busca": ["https://www.frigelar.com.br/search?text={q}",
               "https://www.frigelar.com.br/search/?text={q}",
               "https://www.frigelar.com.br/busca?q={q}"]},
    {"nome": "Refritron", "dom": "refritron.com.br", "pix": 0, "frete": None, "nota": "",
     "busca": ["https://www.refritron.com.br/busca?q={q}",
               "https://www.refritron.com.br/search?q={q}",
               "https://www.refritron.com.br/loja/busca.php?palavra_busca={q}",
               "https://www.refritron.com.br/?s={q}&post_type=product"]},
    {"nome": "Mercado Livre", "dom": "mercadolivre.com.br", "pix": 0, "frete": None,
     "nota": "frete varia por vendedor",
     "busca": ["https://lista.mercadolivre.com.br/{slug}"]},
    {"nome": "Magalu", "dom": "magazineluiza.com.br", "pix": 0, "frete": None,
     "nota": "vendedor Dufrio: frete caro por item",
     "busca": ["https://www.magazineluiza.com.br/busca/{plus}/"]},
    {"nome": "Impacto Refrigeração", "dom": "impactorefrigeracao.com.br", "pix": 0.03, "frete": 0, "rapido": True,
     "nota": "loja perto da MTF — dá para buscar",
     "busca": ["https://www.impactorefrigeracao.com.br/buscar?q={q}",
               "https://www.impactorefrigeracao.com.br/busca?q={q}"]},
    {"nome": "Cata Vento", "dom": "refrigeracaocatavento.com.br", "pix": 0.03, "frete": None,
     "nota": "Nova Iguaçu; sem frete grátis",
     "busca": ["https://www.refrigeracaocatavento.com.br/loja/busca.php?loja=602916&palavra_busca={q}",
               "https://www.refrigeracaocatavento.com.br/busca?q={q}"]},
    {"nome": "Friopeças", "dom": "friopecas.com.br", "pix": 0.05, "frete": None, "nota": "", "vtex": True,
     "busca": ["https://www.friopecas.com.br/api/catalog_system/pub/products/search/?ft={q}&_from=0&_to=29",
               "https://www.friopecas.com.br/{q}?_q={q}&map=ft"]},
    {"nome": "WebContinental", "dom": "webcontinental.com.br", "pix": 0, "frete": None, "nota": "", "vtex": True,
     "busca": ["https://www.webcontinental.com.br/api/catalog_system/pub/products/search/?ft={q}&_from=0&_to=29",
               "https://www.webcontinental.com.br/{q}?_q={q}&map=ft",
               "https://www.webcontinental.com.br/busca?q={q}"]},
    {"nome": "Distriar", "dom": "distriar.com.br", "pix": 0.05, "frete": None, "nota": "",
     "busca": ["https://www.distriar.com.br/buscar?q={q}",
               "https://www.distriar.com.br/busca?q={q}",
               "https://www.distriar.com.br/catalogsearch/result/?q={q}"]},
    {"nome": "Totalar", "dom": "totalar.net", "pix": 0, "frete": None, "nota": "",
     "busca": ["https://www.totalar.net/?s={q}&post_type=product",
               "https://www.totalar.net/busca?q={q}",
               "https://www.totalar.net/search?q={q}"]},
    {"nome": "Dufrio", "dom": "dufrio.com.br", "pix": 0, "frete": None,
     "nota": "só referência de preço: entrega demora muito (site e ML)",
     "busca": ["https://www.dufrio.com.br/catalogsearch/result/?q={q}",
               "https://www.dufrio.com.br/busca?q={q}"]},
    {"nome": "Shopee", "dom": "shopee.com.br", "pix": 0, "frete": None, "nota": "", "so_link": True,
     "busca": ["https://shopee.com.br/search?keyword={q}"]},
]

# lojas sem site de busca: aparecem como lembrete (ligar / ir lá). Preencha "contato" quando tiver.
LOCAIS = [
]

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/131.0 Safari/537.36")
_HEAD = {"User-Agent": _UA, "Accept-Language": "pt-BR,pt;q=0.9", "Accept": "text/html,application/xhtml+xml,*/*"}
_CACHE: dict = {}
_CACHE_S = 6 * 3600


def _urls(site, q):
    qq = urllib.parse.quote_plus(q)
    slug = urllib.parse.quote(re.sub(r"\s+", "-", q.strip().lower()))
    plus = urllib.parse.quote_plus(q.strip().lower())
    return [u.format(q=qq, slug=slug, plus=plus) for u in site["busca"]]


def _preco(v):
    """'R$ 1.234,56' / '34.41' / 34.41 -> float."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    else:
        s = str(v).replace("R$", "").strip()
        m = re.search(r"\d[\d.,]*", s)
        if not m:
            return None
        s = m.group(0)
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif s.count(".") > 1:
            s = s.replace(".", "")
        try:
            f = float(s)
        except ValueError:
            return None
    return f if 0.5 < f < 100000 else None


def _abs(base, href):
    return urllib.parse.urljoin(base, _html.unescape(href or ""))


# ── 1) JSON-LD ────────────────────────────────────────────────────────────
def _ld(html, base):
    out = []
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("@type")
            t = " ".join(t) if isinstance(t, list) else str(t or "")
            if "Product" in t and d.get("name"):
                of = d.get("offers") or {}
                if isinstance(of, list):
                    of = of[0] if of else {}
                pr = _preco(of.get("price") or of.get("lowPrice")) if isinstance(of, dict) else None
                if isinstance(of, dict) and re.search(r"OutOfStock|SoldOut|Discontinued", str(of.get("availability") or "")):
                    pr = None                                           # esgotado: não entra
                    continue
                out.append({"titulo": _html.unescape(str(d["name"])), "preco": pr,
                            "url": _abs(base, d.get("url") or (of.get("url") if isinstance(of, dict) else "") or base)})
            for k in ("itemListElement", "item", "@graph", "mainEntity"):
                if k in d:
                    stack.append(d[k])
            if "ListItem" in t and d.get("url") and d.get("name") and not d.get("item"):
                out.append({"titulo": _html.unescape(str(d["name"])), "preco": None, "url": _abs(base, d["url"])})
    return out


# ── 2) JSON embutido (Next.js, VTEX, ML…) ────────────────────────────────
_PKEYS = ("price", "bestPrice", "salePrice", "sellingPrice", "finalPrice", "priceValue", "current_price",
          "preco", "valor", "value", "amount")


def _achar_preco(d, prof=0):
    if prof > 3:
        return None
    if isinstance(d, dict):
        for k in _PKEYS:
            if k in d:
                v = d[k]
                p = _achar_preco(v, prof + 1) if isinstance(v, (dict, list)) else _preco(v)
                if p:
                    return p
        for k, v in d.items():
            if "price" in str(k).lower() and isinstance(v, (dict, list)):
                p = _achar_preco(v, prof + 1)
                if p:
                    return p
    elif isinstance(d, list) and d:
        return _achar_preco(d[0], prof + 1)
    return None


def _txt(v):
    if isinstance(v, dict):
        v = v.get("text") or v.get("title") or v.get("name")
    return v if isinstance(v, str) else None


def _json_blobs(html, base):
    out = []
    blobs = re.findall(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    blobs += re.findall(r'<script[^>]+type="application/json"[^>]*>(.*?)</script>', html, re.S)
    for m in re.finditer(r'(?:__PRELOADED_STATE__|__INITIAL_STATE__|__STATE__)\s*=\s*(\{.*?\})\s*;?\s*</script>', html, re.S):
        blobs.append(m.group(1))
    for b in blobs:
        try:
            data = json.loads(b)
        except Exception:
            continue
        stack, n = [data], 0
        while stack and n < 60000:
            n += 1
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d[:400])
                continue
            if not isinstance(d, dict):
                continue
            tit = _txt(d.get("title")) or _txt(d.get("name")) or _txt(d.get("productName"))
            url = d.get("permalink") or d.get("url") or d.get("link") or d.get("linkText") or d.get("path")
            if tit and len(tit) > 12 and isinstance(url, str) and url:
                pr = _achar_preco(d)
                if pr:
                    u = url if url.startswith("http") or url.startswith("/") else "/" + url + ("/p" if d.get("linkText") else "")
                    out.append({"titulo": _html.unescape(tit), "preco": pr, "url": _abs(base, u)})
            stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return out


# ── 3) cards do HTML ──────────────────────────────────────────────────────
_A = re.compile(r'<a\b[^>]*href="([^"#][^"]*)"[^>]*>(.*?)</a>', re.S | re.I)   # ML põe #polycard... no fim do link
_RS = re.compile(r"R\$\s*(?:&nbsp;|\s)*([\d.]+,\d{2})")
_ANDES = re.compile(r'andes-money-amount__fraction[^>]*>([\d.]+)</span>(?:\s*<span[^>]*andes-money-amount__cents[^>]*>(\d{2})</span>)?')


def _limpa(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


_ESGOT = re.compile(r"esgotad|indispon[ií]vel|fora de estoque|sem estoque|avise-?me|out ?of ?stock|produto acabou", re.I)


def esgotado(txt):
    return bool(_ESGOT.search(_limpa(txt or "")))


def _cards(html, base):
    out, ancoras = [], []
    for m in _A.finditer(html):
        href, inner = m.group(1).split("#")[0], m.group(2)
        tit = _limpa(inner)
        if len(tit) < 15:
            tm = re.search(r'title="([^"]{15,})"', m.group(0))
            tit = _html.unescape(tm.group(1)) if tm else tit
        if len(tit) < 15 or len(tit) > 220:
            continue
        ancoras.append((m, href, tit))
    for i, (m, href, tit) in enumerate(ancoras):
        # o "card" deste produto: do link anterior até o próximo (não pega o texto do vizinho)
        fim = ancoras[i + 1][0].start() if i + 1 < len(ancoras) else m.end() + 2500
        depois = html[m.end(): min(fim, m.end() + 2500)]
        if esgotado(depois):
            continue
        pr = None
        am = _ANDES.search(depois)
        rm = _RS.search(depois)
        if am and (not rm or am.start() < rm.start()):
            pr = _preco(am.group(1).replace(".", "") + "." + (am.group(2) or "00"))
        elif rm:
            pr = _preco(rm.group(1))
        out.append({"titulo": tit, "preco": pr, "url": _abs(base, href)})
    return out


def _vtex(txt, base):
    """Resposta JSON da API de busca VTEX (/api/catalog_system/pub/products/search)."""
    try:
        data = json.loads(txt)
    except Exception:
        return []
    out = []
    for p in data if isinstance(data, list) else []:
        try:
            of = p["items"][0]["sellers"][0]["commertialOffer"]
            pr = _preco(of.get("Price"))
            if pr and of.get("AvailableQuantity", 1) != 0:
                out.append({"titulo": p.get("productName") or p.get("productTitle") or "", "preco": pr,
                            "url": _abs(base, p.get("link") or ""),
                            "vtex_sku": p["items"][0].get("itemId"), "vtex_seller": p["items"][0]["sellers"][0].get("sellerId", "1")})
        except (KeyError, IndexError, TypeError):
            continue
    return out


def _extrair(html, base):
    if html.lstrip()[:1] in "[{":
        return _vtex(html, base)
    itens = _ld(html, base) + _json_blobs(html, base) + _cards(html, base)
    vistos, out = set(), []
    for it in itens:
        k = (it["url"].split("?")[0], it["titulo"][:60].lower())
        if k in vistos:
            continue
        vistos.add(k)
        out.append(it)
    return out


def _como_produto(it):
    n = it["titulo"]
    return {**it, "name": n, "active": True, "_cod": _codigos(n), "_pal": _palavras(n),
            "_ten": _tensao(n), "_peso": _peso(n), "_tipo": _tipo(n)}


def _relevantes(q, itens):
    """Mesma régua do 📋 importar pedido: medida de capacitor / gás / código precisa bater."""
    cod_q = {c for c in _codigos(q)}
    fortes = {c for c in cod_q if not c.startswith("gas:")}
    prods = [_como_produto(i) for i in itens]
    out = []
    for s, p in candidatos(q, prods, n=40):
        if fortes and not (fortes & p["_cod"]):
            continue
        p["score"] = round(s, 1)
        tq, tp = _tensao(q), p["_ten"]
        if tq and tp and tq != tp:
            p["aviso"] = f"⚠️ {tp}V (pediu {tq}V)"
        elif tq and not tp:
            p["aviso"] = "tensão não informada"
        out.append(p)
    return out


async def _get(client, url):
    try:
        r = await client.get(url)
        return r.status_code, r.text if r.status_code == 200 else ""
    except Exception as e:
        return 0, str(e)[:80]


async def _site(client, site, q):
    res = {"site": site, "links": _urls(site, q), "itens": [], "status": ""}
    if site.get("so_link"):
        res["status"] = "abrir no site (bloqueia busca automática)"
        return res
    for url in res["links"]:
        st, html = await _get(client, url)
        if st != 200 or not html:
            res["status"] = f"sem resposta ({st or html})"
            continue
        dom = site["dom"].split(".")[0]                  # só links do próprio site (não anúncios/menus de fora)
        achados = _relevantes(q, [i for i in _extrair(html, url) if dom in urllib.parse.urlparse(i["url"]).netloc])
        # achou o produto mas sem preço (ex.: Frigelar): abre a página do produto e lê o JSON-LD
        sem = [a for a in achados if not a.get("preco")][:4]
        if sem:
            paginas = await asyncio.gather(*[_get(client, a["url"]) for a in sem])
            for a, (st2, h2) in zip(sem, paginas):
                if st2 == 200 and not re.search(r">\s*(Esgotado|Indispon[ií]vel|Produto esgotado)\s*<", h2, re.I):
                    for p in _ld(h2, a["url"]):
                        if p.get("preco"):
                            a["preco"] = p["preco"]
                            break
        achados = [a for a in achados if a.get("preco")]
        if achados:
            achados.sort(key=lambda a: (-a["score"], a["preco"]))
            res["itens"] = achados[:6]
            res["status"] = f"{len(achados)} encontrado(s)"
            res["url_ok"] = url
            return res
        res["status"] = "página abriu, mas não achei este produto com preço"
    return res


CEP = os.environ.get("ONDE_COMPRAR_CEP", "21040113")      # para onde calcular o frete (1 unidade)


async def _frete(client, site, it):
    """Frete de 1 unidade até o CEP, quando o site tem API pública: VTEX (simulação do carrinho) e Mercado Livre.
    Devolve (valor, prazo) ou None. Os outros sites: só a estimativa da nota."""
    try:
        if it.get("vtex_sku"):
            base = "https://" + urllib.parse.urlparse(it["url"]).netloc
            r = await client.post(f"{base}/api/checkout/pub/orderForms/simulation?sc=1", json={
                "items": [{"id": str(it["vtex_sku"]), "quantity": 1, "seller": str(it.get("vtex_seller") or "1")}],
                "postalCode": CEP, "country": "BRA"})
            if r.status_code == 200:
                slas = [s for li in r.json().get("logisticsInfo", []) for s in li.get("slas", [])]
                if slas:
                    s = min(slas, key=lambda x: x.get("price", 0))
                    return round(s.get("price", 0) / 100, 2), str(s.get("shippingEstimate") or "").replace("bd", " dias úteis")
        m = re.search(r"MLB-?(\d{6,})", it["url"])
        if m and "mercadolivre" in it["url"]:
            r = await client.get(f"https://api.mercadolibre.com/items/MLB{m.group(1)}/shipping_options",
                                 params={"zip_code": CEP})
            if r.status_code == 200:
                ops = r.json().get("options") or []
                if ops:
                    o = min(ops, key=lambda x: x.get("cost", 0) or 0)
                    prazo = ((o.get("estimated_delivery_time") or {}).get("date") or "")[:10]
                    return round(float(o.get("cost") or 0), 2), prazo
    except Exception:
        return None
    return None


async def pesquisar(q: str):
    chave = q.strip().lower()
    if chave in _CACHE and time.time() - _CACHE[chave][0] < _CACHE_S:
        return _CACHE[chave][1]
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers=_HEAD) as client:
        sites = await asyncio.gather(*[_site(client, s, q) for s in SITES])
        tarefas = [(r["site"], it) for r in sites for it in r["itens"][:3]]
        fretes = await asyncio.gather(*[_frete(client, s, it) for s, it in tarefas])
    ofertas = []
    for (s, it), fr in zip(tarefas, fretes):
        pix = it["preco"] * (1 - (s.get("pix") or 0))
        if fr:
            frete, prazo, estim = fr[0], fr[1], False
        elif s.get("frete") is not None:
            frete, prazo, estim = float(s["frete"]), "", True
        else:
            frete, prazo, estim = None, "", True
        ofertas.append({"site": s["nome"], "titulo": it["titulo"], "url": it["url"], "preco": it["preco"],
                        "pix": round(pix, 2), "aviso": it.get("aviso", ""), "nota": s.get("nota", ""),
                        "rapido": s.get("rapido", False), "score": it["score"],
                        "frete": frete, "prazo": prazo, "frete_estim": estim,
                        "total": round(pix + (frete or 0), 2) if frete is not None else None})
    # ordena pelo total com frete quando sabe; sem frete conhecido vai pelo preço
    ofertas.sort(key=lambda o: (o["total"] if o["total"] is not None else o["pix"] + 15))
    boas = [o for o in ofertas if not o["aviso"].startswith("⚠️")] or ofertas
    rec = {}
    if boas:
        rec["barato"] = boas[0]
        rap = [o for o in boas if o["rapido"]]
        if rap and rap[0] is not boas[0]:
            rec["rapido"] = rap[0]
    out = {"sites": sites, "ofertas": ofertas, "rec": rec, "quando": time.strftime("%d/%m %H:%M")}
    if ofertas:
        _CACHE[chave] = (time.time(), out)
    return out


@router.get("/compras/onde-comprar", response_class=HTMLResponse)
async def onde_comprar(request: Request, q: str = "", novo: int = 0, _=Depends(basic_auth)):
    q = (q or "").strip()[:120]
    res, nosso = None, []
    if q:
        if novo:
            _CACHE.pop(q.lower(), None)
        res = await pesquisar(q)
        async with engine.connect() as conn:
            prods = await _produtos(conn)
        for s, p in candidatos(q, prods, n=3):
            if s >= 2.6:
                nosso.append(p)
        if nosso and res["rec"].get("barato"):
            pv = float(nosso[0]["sale_price"] or 0)
            c = res["rec"]["barato"]["pix"]
            res["margem"] = round((1 - c / pv) * 100) if pv else None
    return templates.TemplateResponse("onde_comprar.html", {
        "request": request, "q": q, "res": res, "nosso": nosso, "locais": LOCAIS, "active_page": "stock"})
