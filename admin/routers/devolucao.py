"""Devolução no balcão: o produto volta ao estoque e o valor é descontado na data da venda original.

A devolução é gravada como uma linha em `sales` com qtd e total NEGATIVOS
(campo devolucao_de = id da venda original). Assim todas as somas de faturamento,
custo e margem já descontam a devolução, e excluir a linha desfaz tudo.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse
from sqlalchemy import text

from dependencies import engine, basic_auth

router = APIRouter()

METODOS = {"dinheiro", "pix", "cartao_credito", "cartao_debito", "saldo"}


def _hoje():
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


def _dec(s: str):
    try:
        return Decimal((s or "").strip().replace(".", "").replace(",", ".") if "," in (s or "") else (s or "").strip())
    except InvalidOperation:
        return None


async def garantir_coluna_devolucao():
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE sales ADD COLUMN IF NOT EXISTS devolucao_de INTEGER"))
        # devoluções ficam na data da venda original (não mexem no caixa do dia da devolução)
        await conn.execute(text("""
            UPDATE sales d SET sold_at = o.sold_at
              FROM sales o
             WHERE d.devolucao_de = o.id AND d.sold_at <> o.sold_at"""))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_sales_devolucao_de ON sales (devolucao_de) WHERE devolucao_de IS NOT NULL"))
        # qtd/total negativos só são permitidos em linhas de devolução
        for nome, coluna, regra in (("sales_qty_check", "qty", "> 0"), ("sales_total_check", "total", ">= 0")):
            atual = (await conn.execute(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='sales'::regclass AND conname=:n"),
                {"n": nome})).scalar()
            if atual and "devolucao_de" in atual:
                continue
            await conn.execute(text(f"ALTER TABLE sales DROP CONSTRAINT IF EXISTS {nome}"))
            await conn.execute(text(
                f"ALTER TABLE sales ADD CONSTRAINT {nome} CHECK ({coluna} {regra} OR devolucao_de IS NOT NULL)"))


async def apagar_devolucoes_da_venda(conn, sale_id: int):
    """Ao excluir uma venda, exclui também as devoluções dela (desfazendo estoque e saldo)."""
    filhos = (await conn.execute(text(
        "SELECT id, total, payment_type, client_id FROM sales WHERE devolucao_de = :id"), {"id": sale_id})).mappings().all()
    for f in filhos:
        if f["payment_type"] == "saldo" and f["client_id"]:
            # a devolução tinha creditado o saldo (total negativo) -> retira o crédito
            await conn.execute(text("UPDATE clients SET balance = balance + :a WHERE id = :c"),
                               {"a": f["total"], "c": f["client_id"]})
        await conn.execute(text("DELETE FROM stock_movements WHERE sale_id = :id"), {"id": f["id"]})
        await conn.execute(text("DELETE FROM sales WHERE id = :id"), {"id": f["id"]})


@router.post("/sales/{sale_id}/devolver")
async def devolver(
    sale_id: int,
    qty: str = Form(...),
    valor: str = Form(...),
    metodo: str = Form(...),
    note: str = Form(""),
    _=Depends(basic_auth),
):
    if metodo not in METODOS:
        return JSONResponse({"ok": False, "erro": "Forma de devolução inválida."}, status_code=400)
    q = _dec(qty)
    v = _dec(valor)
    if q is None or q <= 0:
        return JSONResponse({"ok": False, "erro": "Quantidade inválida."}, status_code=400)
    if v is None or v < 0:
        return JSONResponse({"ok": False, "erro": "Valor inválido."}, status_code=400)
    v = v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    q = q.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)

    async with engine.begin() as conn:
        venda = (await conn.execute(text("""
            SELECT s.id, s.sold_at, s.product_id, s.qty, s.unit_price, s.total, s.client_id, s.devolucao_de,
                   COALESCE((SELECT -SUM(d.qty) FROM sales d WHERE d.devolucao_de = s.id), 0) AS ja_devolvido,
                   COALESCE((SELECT -SUM(d.total) FROM sales d WHERE d.devolucao_de = s.id), 0) AS valor_ja_devolvido
            FROM sales s WHERE s.id = :id FOR UPDATE"""), {"id": sale_id})).mappings().first()
        if not venda:
            return JSONResponse({"ok": False, "erro": "Venda não encontrada."}, status_code=404)
        if venda["devolucao_de"] or (venda["qty"] or 0) <= 0:
            return JSONResponse({"ok": False, "erro": "Esta linha já é uma devolução."}, status_code=400)
        resta = Decimal(venda["qty"]) - Decimal(venda["ja_devolvido"])
        if q > resta:
            return JSONResponse({"ok": False, "erro": f"Só dá para devolver até {resta.normalize()} (o resto já foi devolvido)."}, status_code=400)
        valor_resta = Decimal(venda["total"]) - Decimal(venda["valor_ja_devolvido"])
        if v > valor_resta:
            return JSONResponse({"ok": False, "erro": f"O valor passa do que foi pago (máx. R$ {valor_resta:.2f})."}, status_code=400)
        if metodo == "saldo" and not venda["client_id"]:
            return JSONResponse({"ok": False, "erro": "Essa venda não tem cliente — escolha outra forma de devolução."}, status_code=400)

        obs = f"↩️ Devolução da venda de {venda['sold_at']:%d/%m/%Y}"
        if note.strip():
            obs += f" — {note.strip()}"
        unit = (v / q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if q else Decimal(0)
        novo_id = (await conn.execute(text("""
            INSERT INTO sales (sold_at, product_id, qty, unit_price, total, note, payment_type, client_id, devolucao_de)
            VALUES (:d, :p, :q, :u, :t, :n, :m, :c, :orig) RETURNING id"""),
            {"d": venda["sold_at"], "p": venda["product_id"], "q": -q, "u": unit, "t": -v, "n": obs,
             "m": metodo, "c": venda["client_id"], "orig": sale_id})).scalar()
        await conn.execute(text("""
            INSERT INTO stock_movements (product_id, qty, movement_type, note, sale_id, moved_at)
            VALUES (:p, :q, 'estorno', :n, :sid, :d)"""),
            {"p": venda["product_id"], "q": q, "n": obs, "sid": novo_id, "d": _hoje()})
        if metodo == "saldo":
            await conn.execute(text("UPDATE clients SET balance = balance + :a WHERE id = :c"),
                               {"a": v, "c": venda["client_id"]})
    return {"ok": True, "id": novo_id}
