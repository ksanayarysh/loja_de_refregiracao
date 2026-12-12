"""Sob encomenda: produto que a loja não tem, mas busca sob pedido. O cliente deixa WhatsApp + modelo do
aparelho; o pedido cai na tabela pedidos_faltantes (admin: ❓ Pediram e não tinha) e no Telegram.
Sem prazo e sem pagamento: a equipe retorna pelo WhatsApp com preço e prazo."""
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from dependencies import engine
from router import _send_tg, _client_ip, _is_bot, _is_owner, _blog_log, log_product_events

router = APIRouter()
_ok = False
_por_ip: dict = {}          # ip -> [timestamps] (no máximo 5 por hora por pessoa)


async def _ensure():
    """Mesma tabela do admin (routers/faltas.py)."""
    global _ok
    if _ok:
        return
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS pedidos_faltantes (
                id SERIAL PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                tipo TEXT,
                peca TEXT NOT NULL,
                codigo TEXT,
                aparelho TEXT,
                telefone TEXT,
                note TEXT
            )"""))
    _ok = True


@router.post("/api/encomenda")
async def criar_encomenda(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Dados inválidos."}, status_code=400)
    from checkout import _norm_cel   # import tardio: checkout importa router
    name = str(body.get("name") or "").strip()[:120]
    phone = _norm_cel(body.get("phone", ""))
    aparelho = str(body.get("aparelho") or "").strip()[:120]
    if not phone:
        return JSONResponse({"error": "Informe um WhatsApp válido com DDD, ex.: (21) 99999-9999."}, status_code=400)
    ip = _client_ip(request)
    if _is_bot(request.headers.get("user-agent", "")):
        return JSONResponse({"ok": True})
    agora = time.time()
    hist = [t for t in _por_ip.get(ip, []) if agora - t < 3600]
    if len(hist) >= 5:
        return JSONResponse({"error": "Muitos pedidos seguidos. Fale com a gente no WhatsApp."}, status_code=429)
    try:
        pid = int(body.get("product_id"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "Produto não encontrado."}, status_code=404)
    async with engine.connect() as conn:
        p = (await conn.execute(text("SELECT id, name, sku FROM products WHERE id = :id AND active = TRUE"),
                                {"id": pid})).mappings().first()
    if not p:
        return JSONResponse({"error": "Produto não encontrado."}, status_code=404)
    src = str(body.get("src") or "")[:80] or None
    owner = _is_owner(request)
    await _ensure()
    if not owner:   # teste da loja não suja o ranking
        async with engine.begin() as conn:
            await conn.execute(text("""
                INSERT INTO pedidos_faltantes (tipo, peca, codigo, aparelho, telefone, note)
                VALUES ('Site', :peca, :cod, :ap, :tel, :note)"""),
                {"peca": p["name"][:200], "cod": (p["sku"] or None), "ap": aparelho or None, "tel": phone,
                 "note": ("Site: sob encomenda" + (f" · {name}" if name else "") + (f" · veio de {src}" if src else ""))[:300]})
        try:
            await log_product_events([p["id"]], "encomenda", ip, None, src)
        except Exception:
            pass
    hist.append(agora)
    _por_ip[ip] = hist
    from urllib.parse import quote
    primeiro = name.split(" ")[0].title() if name else ""
    msg_cliente = (f"Olá{', ' + primeiro if primeiro else ''}! Aqui é da MTF Refrigeração 😊 Recebemos seu pedido de "
                   f"encomenda: {p['name']}" + (f" (aparelho {aparelho})" if aparelho else "") + ". ")
    tel = f"({phone[:2]}) {phone[2:7]}-{phone[7:]}"
    try:
        await _send_tg(
            f"📦 <b>PEDIDO SOB ENCOMENDA</b> (site)\n{p['name']}"
            + (f"\nAparelho: {aparelho}" if aparelho else "")
            + f"\nCliente: {name or '—'} · {tel}"
            + (f"\nVeio de: {src}" if src else "")
            + ("\n(teste: navegador da loja)" if owner else "")
            + f"\n\n👉 Veja preço/prazo e responda: <a href=\"https://wa.me/55{phone}?text={quote(msg_cliente)}\">abrir WhatsApp</a>")
    except Exception:
        _blog_log.exception("encomenda: falha ao avisar")
    return JSONResponse({"ok": True})
