"""Baixa automática no estoque quando o pedido do site é pago.

Mesma lógica do botão «Registrar venda» da admin (admin/routers/site_orders.py → site_order_register_sale):
uma venda por produto (kit vira uma venda por componente, com o desconto) + movimento 'venda' no estoque.
Marca sale_registered = TRUE, então o botão da admin não duplica; cancelar o pedido na admin desfaz (_revert_sales).
"""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import text

BRT = timezone(timedelta(hours=-3))


def _money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def registrar_venda_site(conn, order_id: int) -> bool:
    """Registra as vendas e dá baixa no estoque. Devolve True se registrou agora."""
    await conn.execute(text("ALTER TABLE site_orders ADD COLUMN IF NOT EXISTS sale_registered BOOLEAN NOT NULL DEFAULT FALSE"))
    o = (await conn.execute(text("SELECT * FROM site_orders WHERE id = :id FOR UPDATE"), {"id": order_id})).mappings().first()
    if not o or o["status"] != "paid" or o["sale_registered"]:
        return False
    items = o["items"] if isinstance(o["items"], list) else json.loads(o["items"])
    sold_at = (o["paid_at"] or datetime.now(BRT)).astimezone(BRT).date()
    note = f"Pedido site #{order_id}"
    lines = []
    for it in items:
        if it.get("components"):
            kq = Decimal(str(it["qty"]))
            pct = it.get("discount_pct") or 0
            if it.get("kit_name"):
                tag = f"{note} (Kit: {it['kit_name']})"
            else:
                tag = f"{note} (kit -{pct:g}%)" if pct else f"{note} (kit)"
            for c in it["components"]:
                q = _money(Decimal(str(c["qty"])) * kq)
                t = _money(Decimal(str(c["line_total"])) * kq)
                ctag = f"{tag} · 🎁 brinde" if c.get("is_gift") else tag
                lines.append((int(c["id"]), q, _money(t / q) if q else _money(0), t, ctag))
        else:
            q = _money(it["qty"])
            p = _money(it["price"])
            pct = it.get("discount_pct") or 0
            tag = (f"{note} (kit -{pct:g}%)" if pct else f"{note} (kit)") if it.get("kit") else note
            lines.append((int(it["id"]), q, p, _money(q * p), tag))
    for pid, qty_d, price_d, total_d, line_note in lines:
        await conn.exec_driver_sql(
            "INSERT INTO sales (sold_at, product_id, qty, unit_price, total, note, payment_type, client_id) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
            (sold_at, pid, qty_d, price_d, total_d, line_note,
             "cartao" if o.get("pay_method") == "card" else "pix", None),
        )
        sale_id = (await conn.execute(text("SELECT lastval()"))).scalar()
        await conn.execute(text("""
            INSERT INTO stock_movements (product_id, qty, movement_type, note, sale_id, moved_at)
            VALUES (:pid, :qty, 'venda', :note, :sid, :dt)
        """), {"pid": pid, "qty": -qty_d, "note": line_note, "sid": sale_id, "dt": sold_at})
    await conn.execute(text("UPDATE site_orders SET sale_registered = TRUE WHERE id = :id"), {"id": order_id})
    return True
