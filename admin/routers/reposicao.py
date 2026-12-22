"""Página /reports/reposicao: o que pedir (pelo ritmo de venda e prazo de entrega) e o que está parado."""
import math
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth
from routers.reposicao_core import (calcular_reposicao, calcular_encalhados, brl,
                                    PRAZO_PADRAO, COBERTURA_PADRAO, _garantir)

router = APIRouter()


@router.get("/reports/reposicao", response_class=HTMLResponse)
async def reposicao_page(request: Request, prazo: int = Query(PRAZO_PADRAO), cobertura: int = Query(COBERTURA_PADRAO),
                         ok: str = "", _=Depends(basic_auth)):
    prazo = min(max(prazo, 1), 90)
    cobertura = min(max(cobertura, 7), 120)
    async with engine.begin() as conn:
        rep = await calcular_reposicao(conn, prazo, cobertura)
        enc = await calcular_encalhados(conn)
        ignorados = (await conn.execute(text(
            "SELECT p.id, p.name FROM reposicao_ignorar i JOIN products p ON p.id = i.product_id ORDER BY p.name"
        ))).all()
    return templates.TemplateResponse("reposicao.html", {
        "request": request, "rep": rep, "enc": enc, "ignorados": ignorados, "brl": brl, "ok": ok,
        "active_page": "reports",
    })


@router.post("/reports/reposicao/ignorar/{pid}")
async def reposicao_ignorar(pid: int, desfazer: int = 0, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await _garantir(conn)
        if desfazer:
            await conn.execute(text("DELETE FROM reposicao_ignorar WHERE product_id = :p"), {"p": pid})
        else:
            await conn.execute(text("INSERT INTO reposicao_ignorar (product_id) VALUES (:p) ON CONFLICT DO NOTHING"), {"p": pid})
    return RedirectResponse("/reports/reposicao?ok=" + ("Voltou para a lista" if desfazer else "Não vai mais aparecer na reposição"), 303)


@router.post("/reports/reposicao/promo/{pid}")
async def reposicao_promo(pid: int, pct: int = 15, _=Depends(basic_auth)):
    """Promoção de 30 dias para produto parado; nunca abaixo do custo + 10%."""
    pct = min(max(pct, 5), 40)
    async with engine.begin() as conn:
        r = (await conn.execute(text("SELECT sale_price, cost_price FROM products WHERE id = :p"), {"p": pid})).first()
        if not r or not r[0]:
            return RedirectResponse("/reports/reposicao?ok=Produto sem preço", 303)
        preco, custo = float(r[0]), float(r[1] or 0)
        promo = max(preco * (1 - pct / 100), custo * 1.10)
        promo = math.floor(promo * 2) / 2  # arredonda para baixo em R$ 0,50
        if promo >= preco or promo <= 0:
            return RedirectResponse("/reports/reposicao?ok=Margem pequena: promoção não aplicada", 303)
        await conn.execute(text("UPDATE products SET promo_price = :pp, promo_until = :u WHERE id = :p"),
                           {"pp": promo, "u": date.today() + timedelta(days=30), "p": pid})
    return RedirectResponse(f"/reports/reposicao?ok=Promoção aplicada: {brl(promo)} por 30 dias", 303)
