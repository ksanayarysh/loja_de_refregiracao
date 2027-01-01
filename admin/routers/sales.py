import os
from math import ceil
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

import httpx
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth
from routers.devolucao import apagar_devolucoes_da_venda

router = APIRouter()

TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "")
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID", "")


async def tg_notify_sale(product_name: str, qty, unit_price, total, payment_type: str, note: str = ""):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    payment_icons = {
        "dinheiro": "💵", "pix": "🟢 Pix", "cartao": "💳", "cartão": "💳",
    }
    pay_label = payment_icons.get(payment_type.lower(), payment_type)
    lines = [
        "🛒 *Nova venda registrada*",
        f"📦 {product_name}",
        f"📊 Qtd: {qty} × R$ {unit_price:.2f} = *R$ {total:.2f}*",
        f"💳 Pagamento: {pay_label}",
    ]
    if note:
        lines.append(f"📝 {note}")
    msg = "\n".join(lines)
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.post(url, json={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"})
    except Exception:
        pass

SORT_FIELDS = {
    "sold_at": "s.sold_at",
    "qty": "s.qty",
    "unit_price": "s.unit_price",
    "total": "s.total",
    "created_at": "s.created_at",
}


def money2(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _parse_date(s: str):
    """Converte string ISO para objeto date — evita erro do asyncpg com strings."""
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def _sort_url(request: Request, field: str, current_sort: str, current_dir: str) -> str:
    params = dict(request.query_params)
    params["sort"] = field
    params["direction"] = "desc" if current_sort == field and current_dir == "asc" else "asc"
    params["page"] = "1"
    return "?" + "&".join(f"{k}={v}" for k, v in params.items())


async def _get_products(conn):
    from routers.products import _promo2_ativo
    try:
        res = await conn.execute(text("SELECT id, name, sale_price, unit, promo2_pct, promo2_until "
                                      "FROM products WHERE active = TRUE ORDER BY name"))
    except Exception:                      # colunas da promoção ainda não criadas
        await conn.rollback()
        res = await conn.execute(text("SELECT id, name, sale_price, unit FROM products WHERE active = TRUE ORDER BY name"))
    out = []
    for r in res.mappings().all():
        r = dict(r)
        r["promo2"] = (_promo2_ativo(r.get("promo2_pct"), r.get("promo2_until"))
                       if str(r.get("unit") or "").strip().lower() != "kg" else None)
        out.append(r)
    return out


# ── NEW SALE ──

@router.get("/sales/new", response_class=HTMLResponse)
async def sales_new(request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        products = await _get_products(conn)
    return templates.TemplateResponse("new_sale.html", {
        "request": request,
        "today": date.today().isoformat(),
        "products": products,
        "error": None,
        "success": None,
    })


@router.post("/sales/new", response_class=HTMLResponse)
async def sales_create(
    request: Request,
    sold_at: str = Form(...),
    product_id: int = Form(...),
    qty: str = Form(...),
    unit_price: str = Form(""),
    total: str = Form(""),
    note: str = Form(""),
    payment_type: str = Form("dinheiro"),
    client_id: str = Form(""),
    _=Depends(basic_auth),
):
    error = None
    success = None

    try:
        qty_d = Decimal(qty.replace(",", "."))
        if qty_d <= 0:
            raise ValueError
    except Exception:
        error = "Quantidade inválida. Ex: 1 ou 0,5"
        qty_d = None

    async with engine.begin() as conn:
        products = await _get_products(conn)

        p = await conn.execute(
            text("SELECT sale_price FROM products WHERE id = :pid AND active = TRUE"),
            {"pid": product_id},
        )
        row = p.first()
        if row is None:
            error = "Produto inválido (não encontrado)."

        if not error:
            default_price = Decimal(str(row[0] or 0))
            if unit_price.strip():
                try:
                    up = Decimal(unit_price.replace(",", "."))
                    price_d = up if up > 0 else default_price
                except Exception:
                    error = "Preço inválido. Ex: 35 ou 35,50"
                    price_d = None
            else:
                price_d = default_price

            if not error:
                price_d = money2(price_d)
                if total.strip():
                    try:
                        total_d = Decimal(total.replace(",", "."))
                    except Exception:
                        error = "Total inválido."
                        total_d = None
                else:
                    total_d = qty_d * price_d
                # "2ª unidade com X% off": sem total digitado, o servidor aplica; e anota na venda
                p2 = next((x.get("promo2") for x in products if x["id"] == product_id), None)
                n2 = int(qty_d) // 2 if (p2 and qty_d is not None and qty_d == qty_d.to_integral_value()) else 0
                if n2 and not error:
                    if not total.strip():
                        total_d = qty_d * price_d - n2 * (price_d - money2(price_d * (100 - Decimal(str(p2))) / 100))
                    note = " · ".join(x for x in (note.strip(), f"2ª unidade -{p2:g}%") if x)

                if not error:
                    total_d = money2(total_d)
                    sold_at_date = _parse_date(sold_at)
                    await conn.exec_driver_sql(
                        "INSERT INTO sales (sold_at, product_id, qty, unit_price, total, note, payment_type, client_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
                        (sold_at_date, product_id, qty_d, price_d, total_d, note.strip() or None, payment_type, int(client_id.strip()) if client_id.strip() else None)
                    )
                    # Автосписание стока
                    sale_res = await conn.execute(text("SELECT lastval()"))
                    sale_id = sale_res.scalar()
                    await conn.execute(
                        text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, sale_id, moved_at)
                                VALUES (:pid, :qty, 'venda', :note, :sid, :dt)"""),
                        {"pid": product_id, "qty": -qty_d, "note": "Venda automática",
                         "sid": sale_id, "dt": sold_at_date}
                    )
                    success = "Venda registrada."
                    # Списать баланс клиента если saldo
                    if payment_type == "saldo" and client_id.strip():
                        try:
                            cid = int(client_id.strip())
                            await conn.execute(
                                text("UPDATE clients SET balance = balance - :a WHERE id = :id"),
                                {"a": total_d, "id": cid}
                            )
                        except Exception:
                            pass
                    # Получаем имя продукта для уведомления
                    pname_res = await conn.execute(
                        text("SELECT name FROM products WHERE id = :pid"), {"pid": product_id}
                    )
                    pname = (pname_res.scalar() or "")
                    await tg_notify_sale(pname, qty_d, price_d, total_d, payment_type, note.strip())

    return templates.TemplateResponse("new_sale.html", {
        "request": request,
        "today": sold_at or date.today().isoformat(),
        "products": products,
        "error": error,
        "success": success,
    })


# ── CHECKOUT (корзина → несколько продаж) ──

import json as _json
import re as _re
import secrets as _secrets


@router.post("/api/link-carrinho")
async def criar_link_carrinho(request: Request, _=Depends(basic_auth)):
    """Link curto do carrinho para o cliente pagar no site: /l/<código> (não mostra ids nem CEP na URL)."""
    body = await request.json()
    itens = "~".join(p for p in str(body.get("itens") or "").split("~")[:50] if _re.fullmatch(r"\d+\.\d+", p))
    cep = _re.sub(r"\D", "", str(body.get("cep") or ""))
    if not itens:
        return {"ok": False, "error": "Carrinho vazio"}
    token = _secrets.token_urlsafe(6)
    async with engine.begin() as conn:
        await conn.execute(text("""CREATE TABLE IF NOT EXISTS cart_links (
            token TEXT PRIMARY KEY, itens TEXT NOT NULL, cep TEXT,
            criado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(), aberto INT NOT NULL DEFAULT 0)"""))
        await conn.execute(text("INSERT INTO cart_links (token, itens, cep) VALUES (:t, :i, :c)"),
                           {"t": token, "i": itens, "c": cep if len(cep) == 8 else None})
    site = os.environ.get("SITE_URL", "https://www.mtfrefrigeracao.com.br").rstrip("/")
    return {"ok": True, "url": f"{site}/l/{token}"}


# Kit de instalação rápido (PDV): produtos usados, pelo nome exato (minúsculas)
_KIT_INST_NOMES = {
    "cobre_1/4": "tubo de cobre de 1/4", "cobre_3/8": "tubo de cobre de 3/8", "cobre_1/2": "tubo de cobre de 1/2",
    "cobre_5/8": "tubo de cobre de 5/8", "cobre_3/4": "tubo de cobre de 3/4",
    "esp_1/4": "tubo esponjoso blindado 1/4 2 metros", "esp_3/8": "tubo esponjoso blindado 3/8 2 metros",
    "esp_1/2": "tubo esponjoso blindado 1/2 2 metros", "esp_5/8": "tubo esponjoso blindado 5/8 2 metros",
    "esp_3/4": "tubo esponjoso blindado 3/4 2 metros",
    "sup_40": "suporte ar condicionado split 7000 12000 btus 40cm chapa pintada",
    "sup_450": "suporte 450mm ar cond split 12 a 30.000 btus ate 80kg",
    "cabo_15": "cabo pp 4v x 1,5mm", "cabo_25": "cabo pp 4v x 2,5mm", "fita": "fita pvc",
}


async def _kit_inst_data(conn) -> dict:
    out = {"produtos": {}, "desconto": 0}
    try:
        rows = (await conn.execute(text(
            "SELECT id, name, sale_price, unit FROM products WHERE active = TRUE AND LOWER(TRIM(name)) LIKE ANY(:n)"),
            {"n": [n + "%" for n in _KIT_INST_NOMES.values()]})).mappings().all()
        por_nome = {r["name"].strip().lower(): r for r in rows}
        for k, nome in _KIT_INST_NOMES.items():
            # nome exato; se o produto foi renomeado com algo a mais no fim ("fita PVC 10m X 100mm"), o mais curto que começa igual
            r = por_nome.get(nome) or next((por_nome[n] for n in sorted(por_nome, key=len) if n.startswith(nome + " ")), None)
            if r:
                out["produtos"][k] = {"id": r["id"], "name": r["name"], "price": float(r["sale_price"] or 0),
                                      "unit": r["unit"] or "un"}
    except Exception:
        pass
    try:
        out["desconto"] = float((await conn.execute(text(
            "SELECT discount_percent FROM kit_settings WHERE id = 1"))).scalar() or 0)
    except Exception:
        pass
    return out


@router.get("/kit-rapido", response_class=HTMLResponse)
async def kit_rapido_page(request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        kit_inst = await _kit_inst_data(conn)
    kits_prontos = []
    try:   # kits cadastrados (página Kits) — para pôr no carrinho com o preço do kit
        from routers.kits import _load_kits, _ensure_tables
        await _ensure_tables()
        async with engine.connect() as conn:
            for k in await _load_kits(conn, only_active=True):
                if k["items"]:
                    kits_prontos.append({
                        "id": k["id"], "name": k["name"], "total": k["total"], "full_total": k["full_total"],
                        "items": [{"id": i["product_id"], "name": i["name"], "unit": i["unit"], "qty": i["qty"],
                                   "line_total": i["line_total"], "gift": i["is_gift"], "stock": i["stock"],
                                   "price": i.get("price")}
                                  for i in k["items"]]})
    except Exception:
        pass
    return templates.TemplateResponse("kit_rapido.html", {"request": request, "kit_inst": kit_inst,
                                                          "kits_prontos": kits_prontos})


@router.get("/checkout", response_class=HTMLResponse)
async def checkout_page(request: Request, _=Depends(basic_auth)):
    return templates.TemplateResponse("checkout.html", {
        "request": request,
        "wa_number": os.environ.get("WA_OWNER_NUMBER", ""),
        "site_url": os.environ.get("SITE_URL", "https://www.mtfrefrigeracao.com.br").rstrip("/"),
    })


@router.post("/sales/checkout")
async def sales_checkout(
    request: Request,
    sold_at: str = Form(...),
    payment_type: str = Form("dinheiro"),
    items_json: str = Form(...),
    client_id: str = Form(""),
    discount_percent: str = Form("0"),
    _=Depends(basic_auth),
):
    sold_at_date = _parse_date(sold_at)
    try:
        items = _json.loads(items_json)
    except Exception:
        return HTMLResponse("Dados inválidos", status_code=400)

    try:
        discount_pct = Decimal(discount_percent.replace(",", ".") or "0")
    except Exception:
        discount_pct = Decimal(0)
    if discount_pct < 0:
        discount_pct = Decimal(0)
    if discount_pct > 100:
        discount_pct = Decimal(100)
    discount_factor = (Decimal(100) - discount_pct) / Decimal(100)

    async with engine.begin() as conn:
        # Подтягиваем nome + custo real (nunca confiar no cost_price vindo do cliente)
        product_ids = [int(i["product_id"]) for i in items]
        cost_map = {}
        p2_map = {}       # "2ª unidade com X% off" (vale no site e na loja)
        if product_ids:
            from routers.products import _promo2_ativo, _ensure_promo_column
            await _ensure_promo_column(conn)
            names_res = await conn.execute(
                text("SELECT id, name, unit, cost_price, promo2_pct, promo2_until FROM products WHERE id = ANY(:ids)"),
                {"ids": product_ids}
            )
            names_map = {}
            for r in names_res.mappings():
                names_map[r["id"]] = r["name"]
                cost_map[r["id"]] = Decimal(str(r["cost_price"])) if r["cost_price"] is not None else Decimal(0)
                if str(r["unit"] or "").strip().lower() != "kg":
                    p2 = _promo2_ativo(r["promo2_pct"], r["promo2_until"])
                    if p2:
                        p2_map[r["id"]] = Decimal(str(p2))
            for item in items:
                item["name"] = names_map.get(int(item["product_id"]), "")

        # 2ª unidade: em cada par, uma unidade com desconto -> a linha vira duas (cheia + com desconto)
        divididos = []
        for item in items:
            pct2 = p2_map.get(int(item["product_id"]))
            q = Decimal(str(item["qty"]))
            n_desc = int(q) // 2 if pct2 and q == q.to_integral_value() else 0
            if n_desc and not item.get("kit"):
                base = Decimal(str(item["unit_price"]))
                cheio = dict(item, qty=float(q - n_desc))
                desc = dict(item, qty=n_desc, unit_price=float(money2(base * (100 - pct2) / 100)),
                            name=f"{item['name']} (2ª unidade -{pct2:g}%)", _promo2=f"{pct2:g}")
                divididos += [cheio, desc]
            else:
                divididos.append(item)
        items = divididos

        total_cost = Decimal(0)
        grand_total = Decimal(0)
        for item in items:
            qty_exata = Decimal(str(item["qty"]))
            # kg/metro vendidos "por valor" (ex.: R$ 50 de gás): o total sai da qtd exata -> R$ 50,00, não 49,98
            qty_d = qty_exata.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
            base_price_d = money2(Decimal(str(item["unit_price"])))
            price_d = money2(base_price_d * discount_factor)
            total_d = money2(qty_exata * price_d)
            grand_total += total_d
            total_cost += qty_d * cost_map.get(int(item["product_id"]), Decimal(0))
            item["_discounted_price"] = price_d
            item["_discounted_total"] = total_d

            await conn.exec_driver_sql(
                "INSERT INTO sales (sold_at, product_id, qty, unit_price, total, note, payment_type, client_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
                (sold_at_date, int(item["product_id"]), qty_d, price_d, total_d,
                 " · ".join(x for x in (f"Desconto {discount_pct}%" if discount_pct > 0 else "",
                                        f"2ª unidade -{item['_promo2']}%" if item.get("_promo2") else "") if x) or None,
                 payment_type, int(client_id.strip()) if client_id.strip() else None)
            )
            # Автосписание стока
            sale_res = await conn.execute(text("SELECT lastval()"))
            sale_id = sale_res.scalar()
            await conn.execute(
                text("""INSERT INTO stock_movements (product_id, qty, movement_type, note, sale_id, moved_at)
                        VALUES (:pid, :qty, 'venda', 'Venda automática', :sid, :dt)"""),
                {"pid": int(item["product_id"]), "qty": -qty_d, "sid": sale_id, "dt": sold_at_date}
            )

    grand_total = money2(grand_total)
    total_cost = money2(total_cost)

    # Списать баланс клиента se saldo (já com desconto aplicado)
    if payment_type == "saldo" and client_id.strip():
        try:
            cid = int(client_id.strip())
            async with engine.begin() as conn2:
                await conn2.execute(
                    text("UPDATE clients SET balance = balance - :a WHERE id = :id"),
                    {"a": grand_total, "id": cid}
                )
        except Exception:
            pass
    await _tg_notify_checkout(items, payment_type, discount_pct, grand_total, total_cost)
    return RedirectResponse(url="/sales?checkout=1", status_code=303)


async def _tg_notify_checkout(items: list, payment_type: str, discount_pct: Decimal = Decimal(0),
                               grand_total: Decimal = None, total_cost: Decimal = None):
    """Отправляет одно суммарное уведомление по всем позициям чекаута."""
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    payment_icons = {"dinheiro": "💵", "pix": "🟢 Pix", "cartao": "💳", "cartão": "💳"}
    pay_label = payment_icons.get(payment_type.lower(), payment_type)
    if grand_total is None:
        grand_total = sum(Decimal(str(i.get("_discounted_total", i["unit_price"]))) for i in items)
    lines = ["🛒 *Nova venda (checkout)*"]
    for i in items:
        qty = Decimal(str(i["qty"]))
        price = Decimal(str(i.get("_discounted_price", i["unit_price"])))
        name = i.get('name') or f'ID {i["product_id"]}'
        lines.append(f"  • {name} × {qty} = R$ {qty*price:.2f}")
    if discount_pct and discount_pct > 0:
        lines.append(f"🏷️ Desconto aplicado: {discount_pct}%")
    lines.append(f"💰 *Total: R$ {grand_total:.2f}*")
    if total_cost is not None:
        profit = grand_total - total_cost
        margin = (profit / grand_total * 100) if grand_total > 0 else Decimal(0)
        flag = "✅" if profit >= 0 else "⚠️"
        lines.append(f"{flag} Lucro: R$ {profit:.2f} (margem {margin:.1f}%)")
    lines.append(f"💳 Pagamento: {pay_label}")
    msg = "\n".join(lines)
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            await client.post(url, json={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"})
    except Exception:
        pass


# ── EDIT SALE ──

@router.get("/sales/{sale_id}/edit", response_class=HTMLResponse)
async def sale_edit_form(sale_id: int, request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        res = await conn.execute(
            text("SELECT id, sold_at, product_id, qty, unit_price, total, note, payment_type, fora_relatorio FROM sales WHERE id = :id"),
            {"id": sale_id},
        )
        sale = res.mappings().first()
        if not sale:
            return HTMLResponse("Venda não encontrada", status_code=404)
        products = await _get_products(conn)

    return templates.TemplateResponse("edit_sale.html", {
        "request": request,
        "sale": sale,
        "products": products,
    })


@router.post("/sales/{sale_id}/edit")
async def sale_edit_save(
    sale_id: int,
    sold_at: str = Form(...),
    product_id: int = Form(...),
    qty: str = Form(...),
    unit_price: str = Form(""),
    total: str = Form(""),
    note: str = Form(""),
    payment_type: str = Form("dinheiro"),
    fora_relatorio: str = Form(""),
    _=Depends(basic_auth),
):
    qty_d = Decimal(qty.replace(",", "."))
    if unit_price.strip():
        up = Decimal(unit_price.replace(",", "."))
        price_d = money2(up) if up > 0 else money2(total_d / qty_d if qty_d else Decimal(0))
    else:
        total_d_tmp = money2(Decimal(total.replace(",", ".")) if total.strip() else Decimal(0))
        price_d = money2(total_d_tmp / qty_d) if qty_d else Decimal(0)
    total_d = money2(Decimal(total.replace(",", ".")) if total.strip() else qty_d * price_d)
    sold_at_date = _parse_date(sold_at)

    async with engine.begin() as conn:
        await conn.execute(
            text("""UPDATE sales SET sold_at=:sold_at, product_id=:product_id, qty=:qty,
                        unit_price=:unit_price, total=:total, note=:note, payment_type=:payment_type,
                        fora_relatorio=:fora
                    WHERE id=:id"""),
            {"id": sale_id, "sold_at": sold_at_date, "product_id": product_id,
             "qty": qty_d, "unit_price": price_d, "total": total_d,
             "note": note.strip() or None, "payment_type": payment_type,
             "fora": bool(fora_relatorio)},
        )
    return RedirectResponse(url=f"/sales/{sale_id}/edit?ok=1", status_code=303)


@router.post("/sales/{sale_id}/delete")
async def sale_delete(sale_id: int, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        # Восстанавливаем баланс клиента если оплата была через saldo
        sale_res = await conn.execute(
            text("SELECT total, payment_type, client_id FROM sales WHERE id = :id"),
            {"id": sale_id}
        )
        sale = sale_res.mappings().first()
        if sale and sale["payment_type"] == "saldo" and sale["client_id"]:
            await conn.execute(
                text("UPDATE clients SET balance = balance + :a WHERE id = :id"),
                {"a": sale["total"], "id": sale["client_id"]}
            )
        # Devoluções desta venda saem junto (desfaz estoque/saldo delas)
        await apagar_devolucoes_da_venda(conn, sale_id)
        # Удаление stock_movement автоматически возвращает сток
        await conn.execute(
            text("DELETE FROM stock_movements WHERE sale_id = :id"), {"id": sale_id}
        )
        await conn.execute(text("DELETE FROM sales WHERE id = :id"), {"id": sale_id})
    return RedirectResponse(url="/sales?deleted=1", status_code=303)


# ── SALES LIST ──

@router.get("/sales", response_class=HTMLResponse)
async def sales_list(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=5, le=200),
    sort: str = Query("sold_at"),
    direction: str = Query("desc"),
    date_from: str = Query(""),
    date_to: str = Query(""),
    product_id: str = Query(""),
    q: str = Query(""),
    _=Depends(basic_auth),
):
    sort_col = SORT_FIELDS.get(sort, "s.sold_at")
    direction_sql = "DESC" if direction.lower() == "desc" else "ASC"
    offset = (page - 1) * per_page

    where_parts = ["1=1"]
    # FIX: передаём объекты date, а не строки
    params: dict = {"limit": per_page, "offset": offset}

    if date_from:
        d = _parse_date(date_from)
        if d:
            where_parts.append("s.sold_at >= :date_from")
            params["date_from"] = d
    if date_to:
        d = _parse_date(date_to)
        if d:
            where_parts.append("s.sold_at <= :date_to")
            params["date_to"] = d
    if product_id.strip():
        where_parts.append("s.product_id = :product_id")
        params["product_id"] = int(product_id)
    busca = q.strip()
    if busca:
        for i, termo in enumerate(busca.split()[:6]):
            where_parts.append(f"(p.name ILIKE :q{i} OR COALESCE(p.sku,'') ILIKE :q{i})")
            params[f"q{i}"] = f"%{termo}%"

    where_sql = " AND ".join(where_parts)

    async with engine.connect() as conn:
        all_prod_res = await conn.execute(text("SELECT id, name FROM products WHERE active=TRUE ORDER BY name"))
        all_products = all_prod_res.mappings().all()

        agg_res = await conn.execute(
            text(f"SELECT COUNT(*) FILTER (WHERE s.qty > 0) as cnt, COUNT(*) as linhas, COALESCE(SUM(s.total), 0) as revenue FROM sales s JOIN products p ON p.id = s.product_id WHERE {where_sql}"),
            params,
        )
        agg = agg_res.mappings().first()
        total_count = int(agg["cnt"])
        total_linhas = int(agg["linhas"])
        total_revenue = float(agg["revenue"])

        rows_res = await conn.execute(
            text(f"""
                SELECT s.id, s.sold_at, s.qty, s.unit_price, s.total, s.note,
                       s.payment_type, s.fora_relatorio, p.name AS product_name, p.unit,
                       s.client_id, s.devolucao_de,
                       COALESCE((SELECT -SUM(d.qty) FROM sales d WHERE d.devolucao_de = s.id), 0) AS devolvido,
                       COALESCE((SELECT -SUM(d.total) FROM sales d WHERE d.devolucao_de = s.id), 0) AS valor_devolvido
                FROM sales s
                JOIN products p ON p.id = s.product_id
                WHERE {where_sql}
                ORDER BY {sort_col} {direction_sql}, s.id DESC
                LIMIT :limit OFFSET :offset
            """),
            params,
        )
        rows = rows_res.mappings().all()

        # Итоги по дням за весь период (без пагинации)
        day_params = {k: v for k, v in params.items() if k not in ("limit", "offset")}
        day_res = await conn.execute(
            text(f"""
                SELECT s.sold_at::date AS day,
                       COUNT(*) FILTER (WHERE s.qty > 0) AS cnt,
                       COUNT(*) FILTER (WHERE s.qty < 0) AS dev,
                       COALESCE(SUM(s.total), 0) AS total
                FROM sales s
                JOIN products p ON p.id = s.product_id
                WHERE {where_sql}
                GROUP BY s.sold_at::date
            """),
            day_params,
        )
        day_totals = {
            str(r["day"]): {"total": float(r["total"]), "cnt": int(r["cnt"]), "dev": int(r["dev"])}
            for r in day_res.mappings().all()
        }

    total_pages = max(1, ceil(total_linhas / per_page))
    page = min(page, total_pages)

    return templates.TemplateResponse("sales_list.html", {
        "request": request,
        "rows": rows,
        "all_products": all_products,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "total_count": total_count,
        "total_revenue": total_revenue,
        "sort": sort if sort in SORT_FIELDS else "sold_at",
        "direction": "desc" if direction.lower() == "desc" else "asc",
        "date_from": date_from,
        "date_to": date_to,
        "product_id_filter": product_id,
        "q": busca,
        "deleted": request.query_params.get("deleted") == "1",
        "day_totals": day_totals,
    })
