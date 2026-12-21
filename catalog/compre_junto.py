"""'Quem comprou também levou': pares de produtos que saem juntos na mesma venda.

A tabela sales não tem número de cupom: uma venda do PDV grava cada item na mesma hora, então itens do mesmo dia,
mesma forma de pagamento e lançados com até 90 s de diferença contam como uma compra só. Pedidos do site entram
do mesmo jeito (viram vendas na baixa). Recalcula a cada 6 h; erro de banco nunca derruba a página do produto."""
import asyncio
import logging
import time

from sqlalchemy import text

log = logging.getLogger(__name__)

_TTL = 6 * 3600
_cache = {"ts": 0.0, "mapa": {}}
_lock = asyncio.Lock()

_SQL = text("""
WITH s AS (
    SELECT product_id, sold_at, payment_type, created_at,
           lag(created_at) OVER (PARTITION BY sold_at, payment_type ORDER BY created_at) AS prev
      FROM sales
     WHERE devolucao_de IS NULL AND qty > 0 AND sold_at >= CURRENT_DATE - 365
), g AS (
    SELECT *, sum(CASE WHEN prev IS NULL OR created_at - prev > interval '90 seconds' THEN 1 ELSE 0 END)
              OVER (PARTITION BY sold_at, payment_type ORDER BY created_at) AS grp
      FROM s
), c AS (
    SELECT array_agg(DISTINCT product_id) AS ps
      FROM g GROUP BY sold_at, payment_type, grp
    HAVING count(DISTINCT product_id) BETWEEN 2 AND 15
)
SELECT a, b, count(*) AS n
  FROM c, unnest(ps) a, unnest(ps) b
 WHERE a <> b
 GROUP BY a, b
HAVING count(*) >= 2
 ORDER BY a, n DESC
""")


async def mapa_compre_junto(engine) -> dict:
    """{product_id: [ids que mais saem junto, do mais frequente]} (até 8 por produto)."""
    if time.time() - _cache["ts"] < _TTL:
        return _cache["mapa"]
    async with _lock:
        if time.time() - _cache["ts"] < _TTL:
            return _cache["mapa"]
        mapa = {}
        try:
            async with engine.connect() as conn:
                for a, b, _n in (await conn.execute(_SQL)).all():
                    lst = mapa.setdefault(int(a), [])
                    if len(lst) < 8:
                        lst.append(int(b))
        except Exception:
            log.exception("compre junto: falha ao calcular")
            mapa = _cache["mapa"]          # mantém o último bom
        _cache.update(ts=time.time(), mapa=mapa)
        return mapa
