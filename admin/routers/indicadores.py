"""Página /reports/indicadores: ganho, estoque e despesas por semana/mês (Goldratt) + falta dos mais vendidos."""
from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth
from routers.indicadores_core import semanas, falta_top, meses, garantir_tabelas, brl, seta

router = APIRouter()


@router.get("/reports/indicadores", response_class=HTMLResponse)
async def indicadores_page(request: Request, ok: str = "", _=Depends(basic_auth)):
    async with engine.begin() as conn:
        sems = await semanas(conn)
        falta = await falta_top(conn)
        ms = await meses(conn)
    return templates.TemplateResponse("indicadores.html", {
        "request": request, "sems": sems, "falta": falta, "meses": ms, "brl": brl, "seta": seta,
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
