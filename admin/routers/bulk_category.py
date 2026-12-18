"""Mudança de categoria em massa (lista de produtos) + separação única dos capacitores."""
import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from dependencies import engine, basic_auth

router = APIRouter()
log = logging.getLogger(__name__)


class BulkCat(BaseModel):
    ids: list[int]
    field: str = "main"            # main | second | clear_second
    category_id: int | None = None
    new_category: str = ""


@router.get("/api/categories")
async def listar_categorias(_=Depends(basic_auth)):
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT id, name FROM categories ORDER BY lower(name)"))).mappings().all()
    return [dict(r) for r in rows]


@router.post("/products/bulk-category")
async def mudar_categoria(body: BulkCat, _=Depends(basic_auth)):
    ids = sorted({int(i) for i in body.ids})
    if not ids:
        return JSONResponse({"ok": False, "erro": "Nenhum produto selecionado."}, status_code=400)
    if body.field not in ("main", "second", "clear_second"):
        return JSONResponse({"ok": False, "erro": "Campo inválido."}, status_code=400)

    async with engine.begin() as conn:
        cat_id = body.category_id
        nome_novo = (body.new_category or "").strip()
        if body.field != "clear_second":
            if nome_novo:
                cat_id = (await conn.execute(text("SELECT id FROM categories WHERE lower(name)=lower(:n)"),
                                             {"n": nome_novo})).scalar()
                if not cat_id:
                    cat_id = (await conn.execute(text("INSERT INTO categories (name) VALUES (:n) RETURNING id"),
                                                 {"n": nome_novo})).scalar()
            if not cat_id:
                return JSONResponse({"ok": False, "erro": "Escolha uma categoria."}, status_code=400)

        if body.field == "main":
            res = await conn.execute(text("""
                UPDATE products
                   SET category_id = :c,
                       category2_id = CASE WHEN category2_id = :c THEN NULL ELSE category2_id END
                 WHERE id = ANY(:ids)"""), {"c": cat_id, "ids": ids})
        elif body.field == "second":
            res = await conn.execute(text("""
                UPDATE products SET category2_id = :c
                 WHERE id = ANY(:ids) AND (category_id IS DISTINCT FROM :c)"""), {"c": cat_id, "ids": ids})
        else:
            res = await conn.execute(text("UPDATE products SET category2_id = NULL WHERE id = ANY(:ids)"),
                                     {"ids": ids})
    return {"ok": True, "alterados": res.rowcount, "category_id": cat_id}


# ── Separação única dos capacitores (dez/2026) ──────────────────────────────
_SEPARACAO = [
    # (nova categoria principal, ids, segunda categoria)
    ("capacitor máquina de lavar", [253, 254, 255, 395, 396], "maquina de lavar"),
    ("capacitor ventilador",       [35, 99, 100, 101, 256, 119], "capacitor"),
    ("capacitor de partida",       [115, 385, 409], "capacitor"),
]


async def separar_capacitores_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            ja = (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name='capacitores_categorias_2026_12'"))).scalar()
            if ja:
                return
            cap = (await conn.execute(text("SELECT id FROM categories WHERE lower(name)='capacitor'"))).scalar()
            for nome, ids, segunda in _SEPARACAO:
                cid = (await conn.execute(text("SELECT id FROM categories WHERE lower(name)=lower(:n)"), {"n": nome})).scalar()
                if not cid:
                    cid = (await conn.execute(text("INSERT INTO categories (name) VALUES (:n) RETURNING id"), {"n": nome})).scalar()
                c2 = (await conn.execute(text("SELECT id FROM categories WHERE lower(name)=lower(:n)"), {"n": segunda})).scalar()
                # só mexe em produtos que ainda são capacitores na categoria "capacitor"
                await conn.execute(text("""
                    UPDATE products SET category_id = :cid, category2_id = :c2
                     WHERE id = ANY(:ids) AND name ILIKE '%capacitor%' AND category_id = :cap"""),
                    {"cid": cid, "c2": c2, "ids": ids, "cap": cap})
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES ('capacitores_categorias_2026_12')"))
            log.info("capacitores separados em categorias")
    except Exception:
        log.exception("separar_capacitores_uma_vez falhou")
