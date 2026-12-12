"""Pediram e não tinha: registro rápido das peças que o cliente pediu e a loja não tinha.
Serve para decidir o que comprar (ranking por código/peça) em vez de chutar."""
import re

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth

router = APIRouter()

TIPOS = ["Placa", "Motor", "Sensor", "Termostato", "Turbina/Hélice", "Capacitor", "Válvula", "Gás", "Ferramenta", "Outro"]

_ready = False


async def _ensure_table(conn):
    global _ready
    if _ready:
        return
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
        )
    """))
    _ready = True


def _norm_code(c: str) -> str:
    """W10678919 / w 106-78919 → W10678919 (para agrupar o mesmo código escrito de jeitos diferentes)."""
    return re.sub(r"[^A-Z0-9]", "", (c or "").upper())


@router.get("/faltas", response_class=HTMLResponse)
async def faltas_page(request: Request, dias: int = Query(90), _=Depends(basic_auth)):
    dias = dias if dias in (7, 30, 90, 365) else 90
    async with engine.begin() as conn:
        await _ensure_table(conn)
    async with engine.connect() as conn:
        rows = (await conn.execute(text("""
            SELECT id, (created_at AT TIME ZONE 'America/Sao_Paulo') AS created_at, tipo, peca, codigo, aparelho, telefone, note
            FROM pedidos_faltantes
            WHERE created_at >= NOW() - make_interval(days => :d)
            ORDER BY created_at DESC
        """), {"d": dias})).mappings().all()
        prods = (await conn.execute(text(
            "SELECT id, name, sku FROM products WHERE active = TRUE"))).mappings().all()

    # ranking: mesmo código (normalizado) = mesmo pedido; sem código, agrupa pelo nome da peça
    grupos = {}
    for r in rows:
        k = _norm_code(r["codigo"]) or ("#" + (r["peca"] or "").strip().lower())
        g = grupos.setdefault(k, {"codigo": "" if k.startswith("#") else k, "peca": r["peca"], "tipo": r["tipo"],
                                  "n": 0, "ultimo": r["created_at"], "aparelhos": []})
        g["n"] += 1
        if r["aparelho"] and r["aparelho"].strip() and r["aparelho"].strip() not in g["aparelhos"]:
            g["aparelhos"].append(r["aparelho"].strip())
    # já existe no catálogo? (o código aparece no nome ou no SKU de um produto ativo)
    for k, g in grupos.items():
        g["no_catalogo"] = None
        if not k.startswith("#") and len(k) >= 5:
            for p in prods:
                if k in _norm_code(p["name"]) or k in _norm_code(p["sku"] or ""):
                    g["no_catalogo"] = p
                    break
    ranking = sorted(grupos.values(), key=lambda g: (-g["n"], -g["ultimo"].timestamp()))

    return templates.TemplateResponse("faltas.html", {
        "request": request,
        "rows": rows,
        "ranking": ranking,
        "dias": dias,
        "tipos": TIPOS,
        "added": request.query_params.get("added") == "1",
        "active_page": "faltas",
    })


@router.post("/faltas/add")
async def faltas_add(
    tipo: str = Form(""),
    peca: str = Form(...),
    codigo: str = Form(""),
    aparelho: str = Form(""),
    telefone: str = Form(""),
    note: str = Form(""),
    _=Depends(basic_auth),
):
    peca = peca.strip()
    if not peca:
        return RedirectResponse("/faltas", status_code=303)
    async with engine.begin() as conn:
        await _ensure_table(conn)
        await conn.execute(text("""
            INSERT INTO pedidos_faltantes (tipo, peca, codigo, aparelho, telefone, note)
            VALUES (:tipo, :peca, :codigo, :aparelho, :tel, :note)
        """), {"tipo": tipo.strip() or None, "peca": peca[:200], "codigo": codigo.strip()[:80] or None,
               "aparelho": aparelho.strip()[:120] or None, "tel": telefone.strip()[:30] or None,
               "note": note.strip()[:300] or None})
    return RedirectResponse("/faltas?added=1", status_code=303)


@router.post("/faltas/{item_id}/delete")
async def faltas_delete(item_id: int, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await _ensure_table(conn)
        await conn.execute(text("DELETE FROM pedidos_faltantes WHERE id = :id"), {"id": item_id})
    return RedirectResponse("/faltas", status_code=303)
