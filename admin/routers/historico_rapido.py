"""Histórico rápido de um produto (vendas + compras) para a busca do admin."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import text

from dependencies import engine, basic_auth

router = APIRouter()


def _f(v):
    return float(v) if v is not None else None


@router.get("/api/products/{product_id}/historico")
async def historico_produto(product_id: int, _=Depends(basic_auth)):
    hoje = date.today()
    async with engine.connect() as conn:
        vendas = (await conn.execute(text("""
            SELECT s.sold_at, s.qty, s.unit_price, s.total, s.payment_type
            FROM sales_rel s
            WHERE s.product_id = :pid
            ORDER BY s.sold_at DESC, s.id DESC
            LIMIT 10
        """), {"pid": product_id})).mappings().all()

        tot = (await conn.execute(text("""
            SELECT
              COALESCE(SUM(qty) FILTER (WHERE sold_at >= :d30), 0) AS q30,
              COALESCE(SUM(qty) FILTER (WHERE sold_at >= :d90), 0) AS q90,
              COALESCE(SUM(qty) FILTER (WHERE sold_at >= :d365), 0) AS q365,
              COUNT(*) AS n
            FROM sales_rel WHERE product_id = :pid
        """), {"pid": product_id, "d30": hoje - timedelta(days=30),
               "d90": hoje - timedelta(days=90), "d365": hoje - timedelta(days=365)})).mappings().first()

        compras = (await conn.execute(text("""
            SELECT moved_at, qty, unit_cost, note, movement_type
            FROM stock_movements
            WHERE product_id = :pid AND movement_type IN ('entrada', 'saldo_inicial')
            ORDER BY moved_at DESC, id DESC
            LIMIT 10
        """), {"pid": product_id})).mappings().all()

    return {
        "vendas": [
            {"data": r["sold_at"].isoformat() if r["sold_at"] else None,
             "qty": _f(r["qty"]), "preco": _f(r["unit_price"]), "total": _f(r["total"]),
             "pagamento": r["payment_type"]}
            for r in vendas
        ],
        "compras": [
            {"data": r["moved_at"].isoformat() if r["moved_at"] else None,
             "qty": _f(r["qty"]), "custo": _f(r["unit_cost"]), "nota": r["note"],
             "tipo": r["movement_type"]}
            for r in compras
        ],
        "q30": _f(tot["q30"]), "q90": _f(tot["q90"]), "q365": _f(tot["q365"]), "n_vendas": tot["n"],
    }
