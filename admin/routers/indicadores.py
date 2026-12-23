"""Página /reports/indicadores: ganho, estoque e despesas por semana/mês (Goldratt) + falta dos mais vendidos."""
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth
from routers.indicadores_core import semanas, falta_top, meses, garantir_tabelas, brl, seta, caixa, garantir_caixa

router = APIRouter()


@router.get("/reports/indicadores", response_class=HTMLResponse)
async def indicadores_page(request: Request, ok: str = "", _=Depends(basic_auth)):
    async with engine.begin() as conn:
        sems = await semanas(conn)
        falta = await falta_top(conn)
        ms = await meses(conn)
        cx = await caixa(conn)
    return templates.TemplateResponse("indicadores.html", {
        "request": request, "sems": sems, "falta": falta, "meses": ms, "brl": brl, "seta": seta, "cx": cx,
        "ok": ok, "hoje": date.today(), "active_page": "reports",
    })


def _num(v: str) -> float:
    v = (v or "").strip().replace("R$", "").replace(" ", "")
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    try:
        return max(float(v), 0)
    except ValueError:
        return 0.0


@router.post("/reports/indicadores/despesas")
async def salvar_despesas(mes: str = Form(...), aluguel: str = Form(""), salarios: str = Form(""),
                          ads: str = Form(""), outros: str = Form(""), _=Depends(basic_auth)):
    m = date.fromisoformat(mes[:7] + "-01")
    async with engine.begin() as conn:
        await garantir_tabelas(conn)
        await conn.execute(text("""
            INSERT INTO despesas_mes (mes, aluguel, salarios, ads, outros, atualizado)
            VALUES (:m, :a, :s, :g, :o, NOW())
            ON CONFLICT (mes) DO UPDATE SET aluguel = :a, salarios = :s, ads = :g, outros = :o, atualizado = NOW()
        """), {"m": m, "a": _num(aluguel), "s": _num(salarios), "g": _num(ads), "o": _num(outros)})
    return RedirectResponse(f"/reports/indicadores?ok=Despesas de {m.strftime('%m/%Y')} salvas#meses", 303)


@router.post("/reports/indicadores/caixa-config")
async def salvar_caixa(loja_dia: str = Form(...), familia_dia: str = Form(...), inverno_dia: str = Form(...),
                       inverno_meta: str = Form(...), _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await garantir_caixa(conn)
        await conn.execute(text("""
            INSERT INTO caixa_config (id, loja_dia, familia_dia, inverno_dia, inverno_meta, atualizado)
            VALUES (1, :l, :f, :i, :m, NOW())
            ON CONFLICT (id) DO UPDATE SET loja_dia = :l, familia_dia = :f, inverno_dia = :i, inverno_meta = :m, atualizado = NOW()
        """), {"l": _num(loja_dia), "f": _num(familia_dia), "i": _num(inverno_dia), "m": _num(inverno_meta)})
    return RedirectResponse("/reports/indicadores?ok=Valores do caixa salvos#caixa", 303)


@router.post("/reports/indicadores/inverno")
async def mov_inverno(valor: str = Form(...), tipo: str = Form("guardar"), nota: str = Form(""), _=Depends(basic_auth)):
    """Registra dinheiro guardado na reserva de inverno (ou tirado dela)."""
    v = _num(valor)
    if v <= 0:
        return RedirectResponse("/reports/indicadores?ok=Valor inválido#caixa", 303)
    if tipo == "tirar":
        v = -v
    async with engine.begin() as conn:
        await garantir_caixa(conn)
        await conn.execute(text("INSERT INTO caixa_inverno (valor, nota) VALUES (:v, :n)"), {"v": v, "n": nota.strip() or None})
    return RedirectResponse(f"/reports/indicadores?ok={'Guardado' if v > 0 else 'Retirado'} {brl(abs(v))} na reserva#caixa", 303)
