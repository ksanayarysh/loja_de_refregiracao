from math import ceil
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth

router = APIRouter()


def _parse_date(s: str):
    try:
        return date.fromisoformat(s)
    except Exception:
        return date.today()


def money2(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ── СВЯЗЬ БУТИЖА ↔ ГАЗ ПО КГ (миграция колонок, повторяет products.py) ───────
_gas_link_ready = False

async def _ensure_gas_link_columns(conn):
    global _gas_link_ready
    if _gas_link_ready:
        return
    await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS linked_product_id INTEGER REFERENCES products(id)"))
    await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS linked_qty NUMERIC(10,3)"))
    _gas_link_ready = True
# ─────────────────────────────────────────────────────────────────────────────


async def _add_movement(conn, product_id: int, qty, movement_type: str, note: str = None, sale_id: int = None):
    """Registra um movimento de estoque."""
    await conn.execute(
        text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, sale_id, moved_at)
                VALUES (:product_id, :qty, :movement_type, :note, :sale_id, CURRENT_DATE)"""),
        {"product_id": product_id, "qty": qty, "movement_type": movement_type,
         "note": note, "sale_id": sale_id},
    )


# ── STOCK RECEIPT (entrada de mercadoria) ──

@router.get("/stock/new", response_class=HTMLResponse)
async def stock_new(request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        res = await conn.execute(text("SELECT id, name, unit, cost_price FROM products WHERE active=TRUE ORDER BY name"))
        products = res.mappings().all()
    return templates.TemplateResponse("stock_new.html", {
        "request": request,
        "products": products,
        "today": date.today().isoformat(),
        "error": None,
        "success": None,
    })


@router.post("/stock/new", response_class=HTMLResponse)
async def stock_create(
    request: Request,
    product_id: int = Form(...),
    qty: str = Form(...),
    unit_cost: str = Form(""),
    movement_type: str = Form("entrada"),
    note: str = Form(""),
    moved_at: str = Form(""),
    _=Depends(basic_auth),
):
    try:
        qty_d = Decimal(qty.replace(",", "."))
        if qty_d <= 0:
            raise ValueError
    except Exception:
        async with engine.connect() as conn:
            res = await conn.execute(text("SELECT id, name, unit, cost_price FROM products WHERE active=TRUE ORDER BY name"))
            products = res.mappings().all()
        return templates.TemplateResponse("stock_new.html", {
            "request": request, "products": products,
            "today": moved_at or date.today().isoformat(),
            "error": "Quantidade inválida.", "success": None,
        })

    cost_d = None
    if unit_cost.strip():
        try:
            cost_d = Decimal(unit_cost.replace(",", "."))
        except Exception:
            cost_d = None

    # Para saída manual, gravar como negativo
    if movement_type == "saida":
        qty_d = -qty_d

    moved_at_date = _parse_date(moved_at) if moved_at else date.today()

    async with engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO stock_movements (product_id, qty, unit_cost, movement_type, note, moved_at)
                    VALUES (:product_id, :qty, :unit_cost, :movement_type, :note, :moved_at)"""),
            {"product_id": product_id, "qty": qty_d, "unit_cost": cost_d,
             "movement_type": movement_type, "note": note.strip() or None,
             "moved_at": moved_at_date},
        )
        # Atualiza cost_price no produto se informado na entrada
        if cost_d is not None and movement_type in ("entrada", "saldo_inicial"):
            await conn.execute(
                text("UPDATE products SET cost_price = :cost, cost_estimado = FALSE WHERE id = :id"),
                {"cost": cost_d, "id": product_id}
            )
        # Se não informou custo agora, tenta pegar o último custo conhecido dos movimentos
        elif cost_d is None and movement_type in ("entrada", "saldo_inicial"):
            last_cost = await conn.execute(
                text("""SELECT unit_cost FROM stock_movements
                        WHERE product_id = :pid AND unit_cost IS NOT NULL AND unit_cost > 0
                        ORDER BY moved_at DESC, id DESC LIMIT 1"""),
                {"pid": product_id}
            )
            last = last_cost.scalar()
            if last:
                await conn.execute(
                    text("UPDATE products SET cost_price = :cost, cost_estimado = FALSE WHERE id = :id"),
                    {"cost": last, "id": product_id}
                )
        products_res = await conn.execute(text("SELECT id, name, unit, cost_price FROM products WHERE active=TRUE ORDER BY name"))
        products = products_res.mappings().all()

    return templates.TemplateResponse("stock_new.html", {
        "request": request, "products": products,
        "today": date.today().isoformat(),
        "error": None,
        "success": "Movimento registrado com sucesso!",
    })


# ── STOCK BALANCE (saldo atual) ──

@router.get("/stock/cards", response_class=HTMLResponse)
async def stock_balance(request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        summary_res = await conn.execute(text("""
            SELECT p.id, p.name, p.unit, p.min_stock,
                   GREATEST(0, COALESCE(SUM(sm.qty), 0)) as current_stock
            FROM products p
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock
            ORDER BY p.name
        """))
        stock_summary = summary_res.mappings().all()

    return templates.TemplateResponse("stock_balance.html", {
        "request": request,
        "stock_summary": stock_summary,
        "added": request.query_params.get("added") == "1",
        "deleted": request.query_params.get("deleted") == "1",
        "edited": request.query_params.get("edited") == "1",
    })


# ── STOCK BALANCE V2 (tabela) ──

@router.get("/stock", response_class=HTMLResponse)
async def stock_balance_v2(request: Request, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await _ensure_gas_link_columns(conn)

    async with engine.connect() as conn:
        summary_res = await conn.execute(text("""
            SELECT p.id, p.name, p.unit, p.min_stock,
                   p.linked_product_id,
                   (LOWER(p.name) LIKE '%botija%') AS is_botija,
                   COALESCE(c.name, 'Outro') as category_name,
                   GREATEST(0, COALESCE(SUM(sm.qty), 0)) as current_stock
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock, p.linked_product_id, c.name
            ORDER BY COALESCE(c.name, 'Outro'), p.name
        """))
        stock_summary = summary_res.mappings().all()
    # zona do pulmão (🔴🟡🟢) de cada produto — reposicao_core.calcular_reposicao
    try:
        from routers.reposicao_core import calcular_reposicao
        async with engine.begin() as conn:
            pulmao = (await calcular_reposicao(conn))["mapa"]
    except Exception:
        pulmao = {}

    return templates.TemplateResponse("stock_balance_v2.html", {
        "request": request,
        "stock_summary": stock_summary,
        "pulmao": pulmao,
        "added":   request.query_params.get("added")   == "1",
        "deleted": request.query_params.get("deleted") == "1",
        "edited":  request.query_params.get("edited")  == "1",
        "opened":  request.query_params.get("opened")  == "1",
        "zerado":  request.query_params.get("zerado", ""),
        "entrou":  request.query_params.get("entrou", ""),
        "open_error": request.query_params.get("open_error"),
    })


@router.post("/products/{product_id}/open")
async def open_botija(product_id: int, qty: str = Form("1"), _=Depends(basic_auth)):
    """Открывает N бутижей: списывает N шт. закрытого товара и зачисляет
    N × linked_qty кг связанному товару 'газ по кг'.
    Antes de entrar o gás novo, o saldo do gás em kg é ZERADO (o que sobrou no sistema
    da botija anterior quase nunca bate com a realidade): tinha 3 kg, abriu 11 kg -> fica 11 kg."""
    try:
        qty_d = Decimal(qty.replace(",", "."))
        if qty_d <= 0:
            raise ValueError
    except Exception:
        return RedirectResponse(url="/stock?open_error=qty", status_code=303)

    async with engine.begin() as conn:
        await _ensure_gas_link_columns(conn)

        res = await conn.execute(
            text("SELECT id, name, linked_product_id, linked_qty FROM products WHERE id = :id AND active = TRUE"),
            {"id": product_id},
        )
        prod = res.mappings().first()
        if not prod or not prod["linked_product_id"] or not prod["linked_qty"]:
            return RedirectResponse(url="/stock?open_error=not_linked", status_code=303)

        gas_qty = qty_d * Decimal(str(prod["linked_qty"]))

        # zera o saldo atual do gás em kg (sobra ou falta da botija anterior)
        saldo = Decimal(str((await conn.execute(
            text("SELECT COALESCE(SUM(qty), 0) FROM stock_movements WHERE product_id = :pid"),
            {"pid": prod["linked_product_id"]},
        )).scalar() or 0))
        if saldo != 0:
            await conn.execute(
                text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                        VALUES (:pid, :qty, 'ajuste', :note, CURRENT_DATE)"""),
                {"pid": prod["linked_product_id"], "qty": -saldo,
                 "note": f"Zerado ao abrir {prod['name']} (saldo antes: {saldo.normalize():f} kg)"},
            )

        await conn.execute(
            text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                    VALUES (:pid, :qty, 'abertura', :note, CURRENT_DATE)"""),
            {"pid": product_id, "qty": -qty_d, "note": f"Abertura de {prod['name']}"},
        )
        await conn.execute(
            text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                    VALUES (:pid, :qty, 'abertura', :note, CURRENT_DATE)"""),
            {"pid": prod["linked_product_id"], "qty": gas_qty, "note": f"Gás de {prod['name']} aberta"},
        )
    return RedirectResponse(url=f"/stock?opened=1&zerado={saldo.normalize():f}&entrou={gas_qty.normalize():f}", status_code=303)


# ── STOCK HISTORY (histórico de movimentos) ──

@router.get("/stock/history", response_class=HTMLResponse)
async def stock_history(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=5, le=200),
    product_id: str = Query(""),
    movement_type: str = Query(""),
    date_from: str = Query(""),
    date_to: str = Query(""),
    _=Depends(basic_auth),
):
    offset = (page - 1) * per_page
    where_parts = ["1=1"]
    params: dict = {"limit": per_page, "offset": offset}

    if product_id.strip():
        where_parts.append("sm.product_id = :product_id")
        params["product_id"] = int(product_id)
    if movement_type.strip():
        where_parts.append("sm.movement_type = :movement_type")
        params["movement_type"] = movement_type
    if date_from:
        d = _parse_date(date_from)
        where_parts.append("sm.moved_at >= :date_from")
        params["date_from"] = d
    if date_to:
        d = _parse_date(date_to)
        where_parts.append("sm.moved_at <= :date_to")
        params["date_to"] = d

    where_sql = " AND ".join(where_parts)

    async with engine.connect() as conn:
        all_prod_res = await conn.execute(text("SELECT id, name FROM products WHERE active=TRUE ORDER BY name"))
        all_products = all_prod_res.mappings().all()

        total_res = await conn.execute(
            text(f"SELECT COUNT(*) FROM stock_movements sm WHERE {where_sql}"), params
        )
        total_count = int(total_res.scalar() or 0)

        rows_res = await conn.execute(
            text(f"""
                SELECT sm.id, sm.moved_at, sm.qty, sm.unit_cost, sm.movement_type, sm.note,
                       p.name AS product_name, p.unit,
                       GREATEST(0, SUM(sm.qty) OVER (
                           PARTITION BY sm.product_id
                           ORDER BY sm.moved_at ASC, sm.id ASC
                       )) AS balance_after
                FROM stock_movements sm
                JOIN products p ON p.id = sm.product_id
                WHERE {where_sql}
                ORDER BY sm.moved_at DESC, sm.id DESC
                LIMIT :limit OFFSET :offset
            """),
            params,
        )
        rows = rows_res.mappings().all()

    total_pages = max(1, ceil(total_count / per_page))

    return templates.TemplateResponse("stock_history.html", {
        "request": request,
        "rows": rows,
        "all_products": all_products,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "total_count": total_count,
        "product_id_filter": product_id,
        "movement_type_filter": movement_type,
        "date_from": date_from,
        "date_to": date_to,
        "deleted": request.query_params.get("deleted") == "1",
        "edited": request.query_params.get("edited") == "1",
    })


# ── DELETE MOVEMENT ──

@router.post("/stock/{movement_id}/delete")
async def stock_delete(movement_id: int, request: Request, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM stock_movements WHERE id = :id"),
            {"id": movement_id}
        )
    return RedirectResponse("/stock/history?deleted=1", status_code=303)


# ── EDIT MOVEMENT ──

@router.get("/stock/{movement_id}/edit", response_class=HTMLResponse)
async def stock_edit_form(movement_id: int, request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        row = await conn.execute(
            text("SELECT * FROM stock_movements WHERE id = :id"), {"id": movement_id}
        )
        movement = row.mappings().first()
        if not movement:
            return RedirectResponse("/stock", status_code=303)
        products_res = await conn.execute(
            text("SELECT id, name, unit, cost_price FROM products WHERE active=TRUE ORDER BY name")
        )
        products = products_res.mappings().all()
    return templates.TemplateResponse("stock_edit.html", {
        "request": request,
        "m": movement,
        "products": products,
        "error": None,
    })


@router.post("/stock/{movement_id}/edit", response_class=HTMLResponse)
async def stock_edit_save(
    movement_id: int,
    request: Request,
    product_id: int = Form(...),
    qty: str = Form(...),
    unit_cost: str = Form(""),
    movement_type: str = Form("entrada"),
    note: str = Form(""),
    moved_at: str = Form(""),
    _=Depends(basic_auth),
):
    try:
        qty_d = Decimal(qty.replace(",", "."))
        if qty_d <= 0:
            raise ValueError
    except Exception:
        async with engine.connect() as conn:
            row = await conn.execute(text("SELECT * FROM stock_movements WHERE id = :id"), {"id": movement_id})
            movement = row.mappings().first()
            products_res = await conn.execute(text("SELECT id, name, unit, cost_price FROM products WHERE active=TRUE ORDER BY name"))
            products = products_res.mappings().all()
        return templates.TemplateResponse("stock_edit.html", {
            "request": request, "m": movement, "products": products,
            "error": "Quantidade inválida.",
        })

    cost_d = None
    if unit_cost.strip():
        try:
            cost_d = Decimal(unit_cost.replace(",", "."))
        except Exception:
            cost_d = None

    if movement_type == "saida":
        qty_d = -abs(qty_d)
    else:
        qty_d = abs(qty_d)

    moved_at_date = _parse_date(moved_at) if moved_at else date.today()

    async with engine.begin() as conn:
        await conn.execute(
            text("""UPDATE stock_movements
                    SET product_id=:product_id, qty=:qty, unit_cost=:unit_cost,
                        movement_type=:movement_type, note=:note, moved_at=:moved_at
                    WHERE id=:id"""),
            {"product_id": product_id, "qty": qty_d, "unit_cost": cost_d,
             "movement_type": movement_type, "note": note.strip() or None,
             "moved_at": moved_at_date, "id": movement_id}
        )
        if cost_d is not None and movement_type in ("entrada", "saldo_inicial"):
            await conn.execute(
                text("UPDATE products SET cost_price = :cost, cost_estimado = FALSE WHERE id = :id"),
                {"cost": cost_d, "id": product_id}
            )
        elif cost_d is None and movement_type in ("entrada", "saldo_inicial"):
            last_cost = await conn.execute(
                text("""SELECT unit_cost FROM stock_movements
                        WHERE product_id = :pid AND unit_cost IS NOT NULL AND unit_cost > 0
                        ORDER BY moved_at DESC, id DESC LIMIT 1"""),
                {"pid": product_id}
            )
            last = last_cost.scalar()
            if last:
                await conn.execute(
                    text("UPDATE products SET cost_price = :cost, cost_estimado = FALSE WHERE id = :id"),
                    {"cost": last, "id": product_id}
                )
    return RedirectResponse("/stock/history?edited=1", status_code=303)


# ── API ENDPOINTS ──

@router.get("/api/stock/alerts")
async def stock_alerts(_=Depends(basic_auth)):
    """Товары с нулевым или низким стоком."""
    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT p.id, p.name, p.unit, p.min_stock,
                   GREATEST(0, COALESCE(SUM(sm.qty), 0)) as current_stock
            FROM products p
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock
            HAVING GREATEST(0, COALESCE(SUM(sm.qty), 0)) <= GREATEST(COALESCE(p.min_stock, 0), 0)
            ORDER BY COALESCE(SUM(sm.qty), 0) ASC
        """))
        rows = res.mappings().all()
    return [dict(r) for r in rows]


@router.get("/api/stock/levels")
async def stock_levels(_=Depends(basic_auth)):
    """Текущий остаток по всем товарам."""
    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT p.id, p.name, p.unit, p.min_stock,
                   COALESCE(SUM(sm.qty), 0) as current_stock
            FROM products p
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock
            ORDER BY p.name
        """))
        rows = res.mappings().all()
    return [dict(r) for r in rows]

# ── SHOPPING LIST: a pedir → pedido (fornecedor, previsão) → recebido (entra no estoque) ──

async def _ensure_shopping_list_table(conn):
    await conn.execute(text("""
        CREATE TABLE IF NOT EXISTS shopping_list (
            id SERIAL PRIMARY KEY,
            product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
            qty_needed NUMERIC(10,3) NOT NULL DEFAULT 1,
            note TEXT,
            bought BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT NOW(),
            bought_at TIMESTAMP
        )
    """))
    for col in ("status TEXT NOT NULL DEFAULT 'pedir'", "fornecedor TEXT", "pedido_em DATE", "previsao DATE",
                "unit_cost NUMERIC(12,2)", "qty_recebida NUMERIC(10,3)", "recebido_em TIMESTAMP"):
        await conn.execute(text(f"ALTER TABLE shopping_list ADD COLUMN IF NOT EXISTS {col}"))
    # itens marcados como comprados no sistema antigo: ficam no histórico (sem mexer no estoque)
    await conn.execute(text("UPDATE shopping_list SET status='recebido', recebido_em=bought_at WHERE bought AND status='pedir'"))


def _dec(v, default=None):
    try:
        d = Decimal(str(v).strip().replace("R$", "").replace(" ", "").replace(",", "."))
        return d if d > 0 else default
    except Exception:
        return default


def _quer_json(request: Request) -> bool:
    return request.headers.get("x-fetch") == "1" or "application/json" in request.headers.get("accept", "")


@router.get("/shopping-list", response_class=HTMLResponse)
async def shopping_list_page(request: Request, aba: str = "pedir", _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await _ensure_shopping_list_table(conn)
    async with engine.connect() as conn:
        items = (await conn.execute(text("""
            SELECT sl.*, p.name AS product_name, p.unit, p.cost_price, p.min_stock,
                   GREATEST(0, COALESCE((SELECT SUM(qty) FROM stock_movements WHERE product_id = p.id), 0)) AS current_stock
              FROM shopping_list sl JOIN products p ON p.id = sl.product_id
             WHERE sl.status IN ('pedir', 'pedido') OR sl.recebido_em >= NOW() - INTERVAL '30 days'
             ORDER BY sl.created_at DESC
        """))).mappings().all()
        all_products = [dict(r) for r in (await conn.execute(text("""
            SELECT p.id, p.name, p.unit, GREATEST(0, COALESCE(SUM(sm.qty), 0))::float AS estoque
              FROM products p LEFT JOIN stock_movements sm ON sm.product_id = p.id
             WHERE p.active = TRUE GROUP BY p.id ORDER BY p.name"""))).mappings().all()]
        fornecedores = [r[0] for r in (await conn.execute(text(
            "SELECT fornecedor FROM shopping_list WHERE fornecedor IS NOT NULL GROUP BY fornecedor ORDER BY MAX(pedido_em) DESC LIMIT 15"))).all()]
    pedir = [i for i in items if i["status"] == "pedir"]
    pedidos = [i for i in items if i["status"] == "pedido"]
    recebidos = sorted([i for i in items if i["status"] == "recebido"], key=lambda i: i["recebido_em"] or i["created_at"], reverse=True)
    grupos = {}
    for i in sorted(pedidos, key=lambda i: (i["previsao"] or date.max, i["fornecedor"] or "")):
        grupos.setdefault((i["fornecedor"] or "Sem fornecedor", i["pedido_em"], i["previsao"]), []).append(i)
    return templates.TemplateResponse("shopping_list.html", {
        "request": request, "aba": aba if aba in ("pedir", "pedidos", "recebidos") else "pedir",
        "pedir": pedir, "grupos": list(grupos.items()), "n_pedidos": len(pedidos), "recebidos": recebidos,
        "all_products": all_products, "fornecedores": fornecedores, "hoje": date.today(),
        "msg": request.query_params.get("msg", ""),
    })


@router.post("/shopping-list/add")
async def shopping_list_add(request: Request, product_id: int = Form(...), qty_needed: str = Form("1"),
                            note: str = Form(""), _=Depends(basic_auth)):
    """Adiciona à lista «a pedir». Chamado por fetch (botão 🛒): responde JSON e a página não muda."""
    qty = _dec(qty_needed, Decimal("1"))
    async with engine.begin() as conn:
        await _ensure_shopping_list_table(conn)
        row = (await conn.execute(text("SELECT id FROM shopping_list WHERE product_id=:pid AND status='pedir'"),
                                  {"pid": product_id})).first()
        ja = bool(row)
        if row:
            if note.strip() or qty_needed.strip() not in ("", "1"):
                await conn.execute(text("UPDATE shopping_list SET qty_needed=:qty, note=COALESCE(:note, note) WHERE id=:id"),
                                   {"qty": qty, "note": note.strip() or None, "id": row[0]})
        else:
            await conn.execute(text("INSERT INTO shopping_list (product_id, qty_needed, note) VALUES (:pid, :qty, :note)"),
                               {"pid": product_id, "qty": qty, "note": note.strip() or None})
        n = (await conn.execute(text("SELECT COUNT(*) FROM shopping_list WHERE status='pedir'"))).scalar()
    if _quer_json(request):
        return JSONResponse({"ok": True, "ja_estava": ja, "n": n})
    return RedirectResponse("/shopping-list?msg=Produto adicionado", status_code=303)


@router.post("/shopping-list/pedir")
async def shopping_list_pedir(request: Request, _=Depends(basic_auth)):
    """Marca os itens escolhidos como pedidos: fornecedor, previsão de chegada, qtd e custo de cada um."""
    form = await request.form()
    ids = [int(x) for x in form.getlist("item_id") if str(x).isdigit()]
    if not ids:
        return RedirectResponse("/shopping-list?msg=Escolha pelo menos um item", status_code=303)
    fornecedor = (form.get("fornecedor") or "").strip() or None
    previsao = _parse_date(form.get("previsao") or "") if form.get("previsao") else None
    async with engine.begin() as conn:
        await _ensure_shopping_list_table(conn)
        for i in ids:
            await conn.execute(text("""
                UPDATE shopping_list SET status='pedido', fornecedor=:f, pedido_em=CURRENT_DATE, previsao=:p,
                       qty_needed=COALESCE(:q, qty_needed), unit_cost=:c
                 WHERE id=:id AND status='pedir'"""),
                {"f": fornecedor, "p": previsao, "q": _dec(form.get(f"qty_{i}")), "c": _dec(form.get(f"cost_{i}")), "id": i})
    return RedirectResponse(f"/shopping-list?aba=pedidos&msg={len(ids)} item(s) marcado(s) como pedido", status_code=303)


async def _receber(conn, item_id: int, qty=None, cost=None) -> str:
    """Dá entrada no estoque (movimento «entrada» com custo) e fecha o item. Chegou menos: o resto continua pedido."""
    it = (await conn.execute(text("""SELECT sl.*, p.name FROM shopping_list sl JOIN products p ON p.id=sl.product_id
                                     WHERE sl.id=:id AND sl.status='pedido' FOR UPDATE"""), {"id": item_id})).mappings().first()
    if not it:
        return ""
    pedido = Decimal(it["qty_needed"])
    qty = qty or pedido
    cost = cost or (Decimal(it["unit_cost"]) if it["unit_cost"] else None)
    nota = "Pedido" + (f" {it['fornecedor']}" if it["fornecedor"] else "") + (f" de {it['pedido_em'].strftime('%d/%m')}" if it["pedido_em"] else "")
    await conn.execute(text("""INSERT INTO stock_movements (product_id, qty, unit_cost, movement_type, note, moved_at)
                               VALUES (:p, :q, :c, 'entrada', :n, CURRENT_DATE)"""),
                       {"p": it["product_id"], "q": qty, "c": cost, "n": nota})
    if cost:
        await conn.execute(text("UPDATE products SET cost_price=:c, cost_estimado=FALSE WHERE id=:id"),
                           {"c": cost, "id": it["product_id"]})
    if qty < pedido:
        await conn.execute(text("UPDATE shopping_list SET qty_needed=:r WHERE id=:id"), {"r": pedido - qty, "id": item_id})
        await conn.execute(text("""INSERT INTO shopping_list (product_id, qty_needed, note, status, fornecedor, pedido_em, previsao,
                                   unit_cost, qty_recebida, recebido_em, bought, bought_at)
                                   VALUES (:p, :q, :n, 'recebido', :f, :pe, :pv, :c, :q, NOW(), TRUE, NOW())"""),
                           {"p": it["product_id"], "q": qty, "n": it["note"], "f": it["fornecedor"], "pe": it["pedido_em"],
                            "pv": it["previsao"], "c": cost})
    else:
        await conn.execute(text("""UPDATE shopping_list SET status='recebido', qty_recebida=:q, unit_cost=:c,
                                   recebido_em=NOW(), bought=TRUE, bought_at=NOW() WHERE id=:id"""),
                           {"q": qty, "c": cost, "id": item_id})
    q = f"{qty.normalize():f}".replace(".", ",")
    return f"{it['name']}: +{q} no estoque"


@router.post("/shopping-list/remover")
async def shopping_list_remover(request: Request, _=Depends(basic_auth)):
    """Tira da lista os itens marcados: «a pedir» ou, com aba=pedidos, um pedido inteiro (não mexe no estoque)."""
    form = await request.form()
    ids = [int(x) for x in form.getlist("item_id") if str(x).isdigit()]
    aba = "pedidos" if form.get("aba") == "pedidos" else "pedir"
    status = "pedido" if aba == "pedidos" else "pedir"
    if ids:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM shopping_list WHERE status=:st AND id = ANY(:ids)"),
                               {"st": status, "ids": ids})
    return RedirectResponse(f"/shopping-list?aba={aba}&msg={len(ids)} item(s) excluído(s)", status_code=303)


@router.post("/shopping-list/datas")
async def shopping_list_datas(request: Request, _=Depends(basic_auth)):
    """Muda a data do pedido e/ou a previsão de chegada de um pedido inteiro (todos os itens do grupo)."""
    form = await request.form()
    ids = [int(x) for x in form.getlist("item_id") if str(x).isdigit()]
    def _d(v):
        try:
            return date.fromisoformat(v) if v else None
        except ValueError:
            return None
    previsao, pedido_em = _d(form.get("previsao")), _d(form.get("pedido_em"))
    if ids:
        async with engine.begin() as conn:
            await conn.execute(text("""UPDATE shopping_list SET previsao = :pv, pedido_em = COALESCE(:pe, pedido_em)
                                        WHERE status = 'pedido' AND id = ANY(:ids)"""),
                               {"pv": previsao, "pe": pedido_em, "ids": ids})
    return RedirectResponse("/shopping-list?aba=pedidos&msg=Datas do pedido atualizadas", status_code=303)


@router.post("/shopping-list/{item_id}/receber")
async def shopping_list_receber(item_id: int, qty: str = Form(""), unit_cost: str = Form(""), _=Depends(basic_auth)):
    async with engine.begin() as conn:
        msg = await _receber(conn, item_id, _dec(qty), _dec(unit_cost))
    return RedirectResponse(f"/shopping-list?aba=pedidos&msg={msg or 'Item já recebido'}", status_code=303)


@router.post("/shopping-list/receber-todos")
async def shopping_list_receber_todos(request: Request, _=Depends(basic_auth)):
    form = await request.form()
    ids = [int(x) for x in form.getlist("item_id") if str(x).isdigit()]
    n = 0
    async with engine.begin() as conn:
        for i in ids:
            if await _receber(conn, i):
                n += 1
    return RedirectResponse(f"/shopping-list?aba=pedidos&msg={n} item(s) recebido(s) e lançado(s) no estoque", status_code=303)


@router.post("/shopping-list/{item_id}/voltar")
async def shopping_list_voltar(item_id: int, _=Depends(basic_auth)):
    """Pedido cancelado: volta para «a pedir»."""
    async with engine.begin() as conn:
        await conn.execute(text("""UPDATE shopping_list SET status='pedir', fornecedor=NULL, pedido_em=NULL, previsao=NULL
                                   WHERE id=:id AND status='pedido'"""), {"id": item_id})
    return RedirectResponse("/shopping-list?aba=pedidos&msg=Voltou para a lista a pedir", status_code=303)


@router.post("/shopping-list/{item_id}/toggle")
async def shopping_list_toggle(item_id: int, _=Depends(basic_auth)):
    return RedirectResponse("/shopping-list", status_code=303)


@router.post("/shopping-list/{item_id}/delete")
async def shopping_list_delete(request: Request, item_id: int, aba: str = "pedir", _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM shopping_list WHERE id=:id AND status <> 'recebido'"), {"id": item_id})
    if _quer_json(request):
        return JSONResponse({"ok": True})
    aba = "pedidos" if aba == "pedidos" else "pedir"
    return RedirectResponse(f"/shopping-list?aba={aba}&msg=Removido", status_code=303)


@router.post("/shopping-list/{item_id}/edit")
async def shopping_list_edit(request: Request, item_id: int, qty_needed: str = Form(...), note: str = Form(""),
                             _=Depends(basic_auth)):
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE shopping_list SET qty_needed=:qty, note=:note WHERE id=:id"),
                           {"qty": _dec(qty_needed, Decimal("1")), "note": note.strip() or None, "id": item_id})
    if _quer_json(request):
        return JSONResponse({"ok": True})
    return RedirectResponse("/shopping-list?msg=Salvo", status_code=303)


@router.get("/api/catalog")
async def catalog_public():
    """Catálogo público de produtos com preço e disponibilidade."""
    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT p.id, p.name, p.sale_price, p.unit,
                   COALESCE(c.name, 'Outro') as category_name,
                   GREATEST(0, COALESCE(SUM(sm.qty), 0)) as current_stock
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.sale_price, p.unit, c.name
            ORDER BY c.name NULLS LAST, p.name
        """))
        rows = res.mappings().all()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "sale_price": float(r["sale_price"]) if r["sale_price"] else None,
            "unit": r["unit"],
            "category": r["category_name"],
            "in_stock": float(r["current_stock"]) > 0,
        }
        for r in rows
    ]
