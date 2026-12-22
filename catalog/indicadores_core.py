"""Indicadores (Goldratt): ganho (T), estoque (I), despesas (OE) e falta dos produtos que mais vendem.

ATENÇÃO: este arquivo existe igual em admin/routers/indicadores_core.py e catalog/indicadores_core.py
(os dois serviços sobem separados no Railway). Ao mudar um, copie para o outro.

- Ganho (T) = receita − custo do que foi vendido (custo = cost_price atual do produto × quantidade).
- Estoque (I) = quantidade em estoque × cost_price, no fim de cada semana.
- Despesas (OE) = lançadas à mão por mês (tabela despesas_mes).
- Compra = itens lançados no mesmo dia, mesma forma de pagamento, com até 90 s entre um e outro.
"""
from datetime import date, timedelta

from sqlalchemy import text

SEMANAS = 12
TOP_N = 20


async def garantir_tabelas(conn):
    await conn.execute(text("""CREATE TABLE IF NOT EXISTS despesas_mes (
        mes DATE PRIMARY KEY, aluguel NUMERIC(12,2) DEFAULT 0, salarios NUMERIC(12,2) DEFAULT 0,
        ads NUMERIC(12,2) DEFAULT 0, outros NUMERIC(12,2) DEFAULT 0, atualizado TIMESTAMPTZ DEFAULT NOW())"""))


def inicio_semana(d: date) -> date:
    return d - timedelta(days=d.weekday())  # segunda-feira


def _pct(a, b):
    return None if not b else (a - b) / abs(b) * 100


async def semanas(conn, n: int = SEMANAS) -> list:
    """Uma linha por semana (seg–dom), da mais antiga para a atual."""
    hoje = date.today()
    ini = inicio_semana(hoje) - timedelta(weeks=n - 1)
    vendas = (await conn.execute(text("""
        SELECT date_trunc('week', s.sold_at)::date AS sem, SUM(s.total) AS receita,
               SUM(s.qty * COALESCE(p.cost_price, 0)) AS custo
          FROM sales_rel s JOIN products p ON p.id = s.product_id
         WHERE s.sold_at >= :ini GROUP BY 1"""), {"ini": ini})).mappings().all()
    compras_sem = {r[0]: (r[1], r[2]) for r in (await conn.execute(text("""
        SELECT date_trunc('week', sold_at)::date, COUNT(DISTINCT (sold_at, payment_type, grupo)), COUNT(*)
          FROM (SELECT sold_at, payment_type,
                       SUM(novo) OVER (PARTITION BY sold_at, payment_type ORDER BY created_at) AS grupo
                  FROM (SELECT sold_at, payment_type, created_at,
                               CASE WHEN created_at - LAG(created_at) OVER (PARTITION BY sold_at, payment_type ORDER BY created_at)
                                         <= INTERVAL '90 seconds' THEN 0 ELSE 1 END AS novo
                          FROM sales_rel WHERE sold_at >= :ini AND qty > 0) x) y
         GROUP BY 1"""), {"ini": ini})).all()}
    por_sem = {r["sem"]: r for r in vendas}

    # estoque (pelo custo atual) no fim de cada semana
    est = (await conn.execute(text("""
        SELECT w.fim, COALESCE(SUM(GREATEST(q.q, 0) * COALESCE(p.cost_price, 0)), 0) AS valor
          FROM (SELECT generate_series(CAST(:ini AS date) + 6, CAST(:fim AS date), INTERVAL '7 days')::date AS fim) w
          CROSS JOIN LATERAL (SELECT product_id, SUM(qty) AS q FROM stock_movements
                               WHERE moved_at <= w.fim GROUP BY product_id) q
          JOIN products p ON p.id = q.product_id
         GROUP BY w.fim
    """), {"ini": ini, "fim": inicio_semana(hoje) + timedelta(days=6)})).all()
    est_fim = {inicio_semana(f): float(v) for f, v in est}

    site = dict((await conn.execute(text("""
        SELECT date_trunc('week', created_at AT TIME ZONE 'America/Sao_Paulo')::date, COUNT(*)
          FROM site_orders WHERE created_at >= :ini GROUP BY 1"""), {"ini": ini})).all()) \
        if (await conn.execute(text("SELECT to_regclass('public.site_orders')"))).scalar() else {}
    faltou = dict((await conn.execute(text("""
        SELECT date_trunc('week', created_at AT TIME ZONE 'America/Sao_Paulo')::date, COUNT(*)
          FROM pedidos_faltantes WHERE created_at >= :ini GROUP BY 1"""), {"ini": ini})).all()) \
        if (await conn.execute(text("SELECT to_regclass('public.pedidos_faltantes')"))).scalar() else {}

    out = []
    for i in range(n):
        sem = ini + timedelta(weeks=i)
        r = por_sem.get(sem)
        receita = float(r["receita"]) if r else 0.0
        custo = float(r["custo"]) if r else 0.0
        compras, linhas = (int(x) for x in compras_sem.get(sem, (0, 0)))
        out.append({
            "sem": sem, "fim": sem + timedelta(days=6), "atual": sem == inicio_semana(hoje),
            "receita": receita, "custo": custo, "ganho": receita - custo,
            "margem": (receita - custo) / receita * 100 if receita else None,
            "compras": compras, "ticket": receita / compras if compras else None,
            "itens": linhas / compras if compras else None,
            "estoque": est_fim.get(sem), "site": int(site.get(sem, 0)), "faltou": int(faltou.get(sem, 0)),
        })
    return out


async def falta_top(conn, dias: int = 30, top: int = TOP_N) -> list:
    """Produtos que mais dão ganho (90 dias) e quantos dias ficaram zerados nos últimos `dias` dias.
    Gás por kg conta as botijas fechadas ligadas a ele."""
    hoje = date.today()
    rows = (await conn.execute(text("""
        WITH top AS (
            SELECT s.product_id, SUM(s.total - s.qty * COALESCE(p.cost_price, 0)) AS ganho
              FROM sales_rel s JOIN products p ON p.id = s.product_id
             WHERE s.sold_at >= :d90 AND p.active AND p.linked_product_id IS NULL
               AND NOT COALESCE(p.sob_encomenda, FALSE)
               AND (to_regclass('public.reposicao_ignorar') IS NULL
                    OR p.id NOT IN (SELECT product_id FROM reposicao_ignorar))
             GROUP BY s.product_id ORDER BY 2 DESC LIMIT :top
        ), grupo AS (   -- o produto e as botijas que viram ele
            SELECT t.product_id AS pid, t.product_id AS fonte, 1::numeric AS fator FROM top t
            UNION ALL
            SELECT b.linked_product_id, b.id, b.linked_qty FROM products b JOIN top t ON t.product_id = b.linked_product_id
        ), dia AS (
            SELECT generate_series(CAST(:ini AS date), CAST(:hoje AS date), INTERVAL '1 day')::date AS d
        )
        SELECT t.product_id, p.name, t.ganho,
               COUNT(*) FILTER (WHERE COALESCE(e.q, 0) <= 0) AS dias_zero,
               MAX(dia.d) FILTER (WHERE COALESCE(e.q, 0) <= 0) AS ultimo_zero
          FROM top t JOIN products p ON p.id = t.product_id
          CROSS JOIN dia
          LEFT JOIN LATERAL (
              SELECT SUM(m.qty * g.fator) AS q FROM grupo g JOIN stock_movements m ON m.product_id = g.fonte
               WHERE g.pid = t.product_id AND m.moved_at <= dia.d) e ON TRUE
         GROUP BY t.product_id, p.name, t.ganho
         ORDER BY dias_zero DESC, t.ganho DESC
    """), {"d90": hoje - timedelta(days=90), "top": top, "ini": hoje - timedelta(days=dias - 1), "hoje": hoje})).mappings().all()
    return [dict(r) | {"ganho": float(r["ganho"])} for r in rows]


async def meses(conn, n: int = 6) -> list:
    """Ganho do mês contra as despesas lançadas (lucro = T − OE)."""
    await garantir_tabelas(conn)
    hoje = date.today()
    ini = date(hoje.year, hoje.month, 1)
    for _ in range(n - 1):
        ini = date(ini.year - (ini.month == 1), 12 if ini.month == 1 else ini.month - 1, 1)
    rows = (await conn.execute(text("""
        SELECT date_trunc('month', s.sold_at)::date AS mes, SUM(s.total) AS receita,
               SUM(s.qty * COALESCE(p.cost_price, 0)) AS custo
          FROM sales_rel s JOIN products p ON p.id = s.product_id
         WHERE s.sold_at >= :ini GROUP BY 1"""), {"ini": ini})).mappings().all()
    v = {r["mes"]: r for r in rows}
    d = {r["mes"]: r for r in (await conn.execute(text("SELECT * FROM despesas_mes WHERE mes >= :ini"), {"ini": ini})).mappings().all()}
    out, m = [], ini
    while m <= hoje:
        r, dd = v.get(m), d.get(m)
        receita = float(r["receita"]) if r else 0.0
        ganho = receita - (float(r["custo"]) if r else 0.0)
        desp = {k: float(dd[k] or 0) for k in ("aluguel", "salarios", "ads", "outros")} if dd else None
        total_d = sum(desp.values()) if desp else None
        out.append({"mes": m, "receita": receita, "ganho": ganho, "despesas": desp, "total_desp": total_d,
                    "lucro": None if total_d is None else ganho - total_d})
        m = date(m.year + (m.month == 12), 1 if m.month == 12 else m.month + 1, 1)
    return out


def brl(v) -> str:
    if v is None:
        return "—"
    return f"R$ {v:,.0f}".replace(",", ".")


def seta(a, b) -> str:
    p = _pct(a, b)
    if p is None:
        return ""
    return f"{'▲' if p >= 0 else '▼'} {abs(p):.0f}%"


async def texto_telegram_semana(conn, link: str) -> str:
    """Resumo da semana passada contra a anterior (mandar na segunda-feira)."""
    sems = await semanas(conn, 3)
    a, b = sems[-2], sems[-3]  # semana passada e a de antes
    falta = [f for f in await falta_top(conn, 7) if f["dias_zero"] > 0]
    linhas = [
        f"\n\n📈 <b>Semana {a['sem'].strftime('%d/%m')}–{a['fim'].strftime('%d/%m')}</b> (contra a anterior)",
        f"  • Ganho (vendas − custo): <b>{brl(a['ganho'])}</b> {seta(a['ganho'], b['ganho'])}",
        f"  • Vendas: {brl(a['receita'])} {seta(a['receita'], b['receita'])} · margem {a['margem']:.0f}%" if a["margem"] is not None else f"  • Vendas: {brl(a['receita'])}",
        f"  • Compras: {a['compras']} · ticket médio {brl(a['ticket'])} {seta(a['ticket'] or 0, b['ticket'] or 0)} · {a['itens']:.1f} itens/compra" if a["compras"] else "  • Nenhuma compra",
        f"  • Dinheiro em estoque (custo): {brl(a['estoque'])} {seta(a['estoque'] or 0, b['estoque'] or 0)}",
    ]
    if a["faltou"]:
        linhas.append(f"  • Pediram e não tinha: {a['faltou']}")
    if falta:
        linhas.append("  • Mais vendidos que zeraram: " + ", ".join(f"{f['name'][:28]} ({f['dias_zero']}d)" for f in falta[:5]))
    linhas.append(f"Indicadores: {link}")
    return "\n".join(linhas)
