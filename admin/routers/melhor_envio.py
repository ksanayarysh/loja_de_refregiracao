"""
Etiqueta do Melhor Envio para pedidos do site com envio por transportadora (delivery_type = 'correios').

Fluxo (cada passo é um botão na página do pedido):
  1) Criar envio   -> POST /api/v2/me/cart                (fica no carrinho do Melhor Envio, não cobra nada)
  2) Pagar         -> POST /api/v2/me/shipment/checkout   (desconta do SALDO da carteira do Melhor Envio)
  3) Gerar/Imprimir-> POST /api/v2/me/shipment/generate + /print  (PDF da etiqueta)
  4) Rastreio      -> POST /api/v2/me/shipment/tracking

A loja envia como PESSOA FÍSICA, com declaração de conteúdo (non_commercial = true, sem NF-e).

Variáveis (serviço da ADMIN no Railway — as mesmas do catálogo + remetente):
  MELHOR_ENVIO_TOKEN, MTF_CEP, MELHOR_ENVIO_BASE (opcional), MELHOR_ENVIO_CONTATO (e-mail)
  MTF_PHONE                 telefone do remetente
  ME_REMETENTE_NOME         nome de quem envia (pessoa física)
  ME_REMETENTE_CPF          CPF de quem envia
  ME_REMETENTE_NUMERO       número do endereço da loja (padrão 6818)
  ME_REMETENTE_COMPLEMENTO  opcional
"""
import logging
import os
import re

import httpx

try:
    from routers import correios
except ImportError:
    import correios

log = logging.getLogger("uvicorn.error")


class MEError(Exception):
    pass


def _env(k, d=""):
    return (os.environ.get(k) or d).strip()


def configurado() -> str:
    """'' se está tudo certo, senão o que falta."""
    falta = [k for k in ("MELHOR_ENVIO_TOKEN", "MTF_CEP", "ME_REMETENTE_NOME", "ME_REMETENTE_CPF", "MTF_PHONE")
             if not _env(k)]
    return ", ".join(falta)


async def _api(method: str, path: str, json=None):
    contato = _env("MELHOR_ENVIO_CONTATO", "contato@mtfrefrigeracao.com.br")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.request(method, f"{correios._base()}/api/v2/me{path}", json=json, headers={
            "Accept": "application/json", "Content-Type": "application/json",
            "Authorization": f"Bearer {correios._token()}", "User-Agent": f"MTF Refrigeracao ({contato})",
        })
    try:
        data = r.json()
    except Exception:
        data = {"message": r.text[:300]}
    if r.status_code >= 400:
        log.warning("melhor envio %s %s: %s %s", method, path, r.status_code, str(data)[:500])
        raise MEError(_msg(data) or f"erro {r.status_code}")
    return data


def _msg(d) -> str:
    """Mensagem de erro legível do Melhor Envio (vem em formatos diferentes)."""
    if not isinstance(d, dict):
        return str(d)[:300]
    if d.get("errors"):
        partes = []
        for k, v in d["errors"].items():
            partes.append(f"{k}: {'; '.join(v) if isinstance(v, list) else v}")
        return " | ".join(partes)[:400]
    return str(d.get("message") or d.get("error") or "")[:400]


def _so_dig(x) -> str:
    return re.sub(r"\D", "", str(x or ""))


async def saldo() -> float | None:
    try:
        d = await _api("GET", "/balance")
        return float(d.get("balance"))
    except Exception:
        return None


async def criar_envio(o: dict) -> dict:
    """Coloca o envio no carrinho do Melhor Envio. -> {"id", "price"}"""
    falta = configurado()
    if falta:
        raise MEError(f"Faltam variáveis na admin (Railway): {falta}")
    sid = _so_dig((o.get("delivery_service") or "").split("|")[0])
    if not sid:
        raise MEError("Pedido sem serviço do Melhor Envio")
    cep = _so_dig(o.get("cep"))
    dest = await correios.cep_info(cep) or {}
    orig = await correios.cep_info(correios._origem()) or {}
    # rua = começo do endereço salvo ("Rua X, Bairro, Cidade - UF, CEP")
    rua = (o.get("address") or "").split(",")[0].strip() or dest.get("rua", "")

    items = o["items"]
    linhas = correios._linhas(items)
    extras = await correios._extras([p.get("id") for p, _ in linhas])
    caixas, produtos = [], []
    for p, q in linhas:
        full = dict(p, **extras.get(int(p.get("id") or 0), {}))
        cx = correios._caixa(full, q)
        caixas.append(cx)
        produtos.append({"name": (p.get("name") or "Peça")[:100], "quantity": int(max(1, round(q))),
                         "unitary_value": round(float(p.get("price") or 0), 2)})
    seguro = round(sum(float(x["unitary_value"]) * x["quantity"] for x in produtos), 2)

    body = {
        "service": int(sid),
        "from": {
            "name": _env("ME_REMETENTE_NOME"), "phone": _so_dig(_env("MTF_PHONE"))[-11:],
            "email": _env("MELHOR_ENVIO_CONTATO", "contato@mtfrefrigeracao.com.br"),
            "document": _so_dig(_env("ME_REMETENTE_CPF")),
            "address": orig.get("rua") or "Avenida Brasil", "number": _env("ME_REMETENTE_NUMERO", "6818"),
            "complement": _env("ME_REMETENTE_COMPLEMENTO"),
            "district": orig.get("bairro") or "Bonsucesso", "city": orig.get("cidade") or "Rio de Janeiro",
            "state_abbr": orig.get("uf") or "RJ", "country_id": "BR", "postal_code": correios._origem(),
        },
        "to": {
            "name": (o.get("customer_name") or "")[:100], "phone": _so_dig(o.get("customer_phone"))[-11:],
            "email": o.get("customer_email") or "",
            "address": rua, "number": o.get("numero") or "s/n", "complement": o.get("complemento") or "",
            "district": dest.get("bairro") or "-", "city": dest.get("cidade") or "", "state_abbr": dest.get("uf") or "",
            "country_id": "BR", "postal_code": cep,
        },
        "products": produtos,
        "options": {
            "insurance_value": seguro, "receipt": False, "own_hand": False, "reverse": False,
            "non_commercial": True,          # pessoa física: declaração de conteúdo, sem NF-e
            "platform": "MTF Refrigeração",
            "tags": [{"tag": f"Pedido #{o.get('num') or o.get('id')}", "url": None}],
        },
    }
    doc = _so_dig(o.get("customer_doc"))
    if len(doc) == 14:
        body["to"]["company_document"] = doc
    else:
        body["to"]["document"] = doc
    # Correios (PAC/SEDEX/Mini): um volume só com a soma; outras transportadoras: um volume por caixa
    peso = round(sum(c["weight"] * c["quantity"] for c in caixas), 3)
    if int(sid) in (1, 2, 17):
        body["volumes"] = [{"height": min(100, sum(c["height"] * c["quantity"] for c in caixas)), "width": max(c["width"] for c in caixas),
                            "length": max(c["length"] for c in caixas), "weight": peso}]
    else:
        body["volumes"] = [{"height": c["height"], "width": c["width"], "length": c["length"],
                            "weight": c["weight"]} for c in caixas for _ in range(c["quantity"])]
    d = await _api("POST", "/cart", body)
    return {"id": d.get("id"), "price": float(d.get("price") or 0)}


async def pagar(me_id: str) -> dict:
    return await _api("POST", "/shipment/checkout", {"orders": [me_id]})


async def gerar_e_imprimir(me_id: str) -> str:
    await _api("POST", "/shipment/generate", {"orders": [me_id]})
    d = await _api("POST", "/shipment/print", {"mode": "public", "orders": [me_id]})
    return d.get("url") or ""


async def rastreio(me_id: str) -> dict:
    d = await _api("POST", "/shipment/tracking", {"orders": [me_id]})
    x = d.get(me_id) or (next(iter(d.values())) if isinstance(d, dict) and d else {}) or {}
    return {"codigo": x.get("tracking") or "", "status": x.get("status") or "",
            "link": x.get("melhorenvio_tracking") or ""}


async def remover_do_carrinho(me_id: str):
    await _api("DELETE", f"/cart/{me_id}")
