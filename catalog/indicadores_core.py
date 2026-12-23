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


# ── Caixa: como dividir o dinheiro do dia (cascata) ─────────────────────────────
# 1 Reposição = custo do que foi vendido · 2 Loja (custos fixos/dia) · 3 Família (/dia)
# 4 Inverno (/dia até a meta; jun–ago não separa) · 5 Desenvolvimento = o que sobrar
CAIXA_PADRAO = {"loja_dia": 21.3, "familia_dia": 79, "inverno_dia": 60, "inverno_meta": 9000}
MESES_INVERNO = (6, 7, 8)


async def garantir_caixa(conn):
    await conn.execute(text("""CREATE TABLE IF NOT EXISTS caixa_config (
        id INT PRIMARY KEY DEFAULT 1, loja_dia NUMERIC(10,2), familia_dia NUMERIC(10,2),
        inverno_dia NUMERIC(10,2), inverno_meta NUMERIC(12,2), atualizado TIMESTAMPTZ DEFAULT NOW())"""))
    await conn.execute(text("""CREATE TABLE IF NOT EXISTS caixa_inverno (
        id SERIAL PRIMARY KEY, dia DATE NOT NULL DEFAULT CURRENT_DATE, valor NUMERIC(12,2) NOT NULL,
        nota TEXT, criado TIMESTAMPTZ DEFAULT NOW())"""))


async def caixa_config(conn) -> dict:
    await garantir_caixa(conn)
    r = (await conn.execute(text("SELECT * FROM caixa_config WHERE id = 1"))).mappings().first()
    cfg = dict(CAIXA_PADRAO)
    if r:
        cfg.update({k: float(r[k]) for k in CAIXA_PADRAO if r[k] is not None})
    return cfg


def dividir(ganho: float, custo: float, cfg: dict, dia: date, dias: int = 1) -> dict:
    """Cascata acumulada de «dias» dias do mês (ganho e custo somados até hoje): o que faltou num dia ruim
    é coberto pelo próximo dia bom, antes de separar para o Inverno e o Desenvolvimento.
    No inverno (jun–ago) não separa para o Inverno; o que o ganho não cobre de Loja + Família sai da reserva."""
    resto = max(ganho, 0.0)
    out = {"reposicao": max(custo, 0.0)}
    for chave in ("loja", "familia"):
        out[chave] = min(resto, cfg[f"{chave}_dia"] * dias)
        resto -= out[chave]
    inverno_mes = dia.month in MESES_INVERNO
    out["inverno"] = 0.0 if inverno_mes else min(resto, cfg["inverno_dia"] * dias)
    resto -= out["inverno"]
    out["desenvolvimento"] = resto
    out["tirar_inverno"] = (max((cfg["loja_dia"] + cfg["familia_dia"]) * dias - max(ganho, 0.0), 0.0)) if inverno_mes else 0.0
    return out


async def _vendas_periodo(conn, ini: date, fim: date):
    r = (await conn.execute(text("""
        SELECT COALESCE(SUM(s.total), 0), COALESCE(SUM(s.qty * COALESCE(p.cost_price, 0)), 0)
          FROM sales_rel s JOIN products p ON p.id = s.product_id
         WHERE s.sold_at BETWEEN :i AND :f"""), {"i": ini, "f": fim})).first()
    return float(r[0]), float(r[1])


async def caixa(conn, dia: date = None) -> dict:
    """Divisão de hoje, do mês (somando dia a dia) e situação da reserva de inverno."""
    dia = dia or date.today()
    cfg = await caixa_config(conn)
    ini_mes = dia.replace(day=1)
    dias_mes = (dia - ini_mes).days + 1
    r_mes, c_mes = await _vendas_periodo(conn, ini_mes, dia)
    mes = {"receita": r_mes, "custo": c_mes, "ganho": r_mes - c_mes,
           **dividir(r_mes - c_mes, c_mes, cfg, dia, dias_mes)}
    if dias_mes > 1:   # hoje = acumulado até hoje − acumulado até ontem
        r_ant, c_ant = await _vendas_periodo(conn, ini_mes, dia - timedelta(days=1))
        ant = dividir(r_ant - c_ant, c_ant, cfg, dia, dias_mes - 1)
    else:
        r_ant = c_ant = 0.0
        ant = {k: 0.0 for k in mes}
    receita, custo = r_mes - r_ant, c_mes - c_ant
    hoje = {"receita": receita, "custo": custo, "ganho": receita - custo,
            **{k: mes[k] - ant.get(k, 0.0) for k in ("reposicao", "loja", "familia", "inverno", "desenvolvimento", "tirar_inverno")}}
    mes["precisa_loja"] = cfg["loja_dia"] * dias_mes
    mes["precisa_familia"] = cfg["familia_dia"] * dias_mes
    saldo = float((await conn.execute(text("SELECT COALESCE(SUM(valor), 0) FROM caixa_inverno"))).scalar())
    guardado_mes = float((await conn.execute(text(
        "SELECT COALESCE(SUM(valor), 0) FROM caixa_inverno WHERE dia >= :i AND valor > 0"), {"i": ini_mes})).scalar())
    meta = cfg["inverno_meta"] or 1
    pct = saldo / meta
    zona = "verde" if pct > 2 / 3 else ("amarelo" if pct > 1 / 3 else "vermelho")
    movs = (await conn.execute(text(
        "SELECT dia, valor, nota FROM caixa_inverno ORDER BY dia DESC, id DESC LIMIT 15"))).mappings().all()
    return {"cfg": cfg, "dia": dia, "hoje": hoje, "mes": mes, "dias_mes": dias_mes,
            "inverno": {"saldo": saldo, "meta": cfg["inverno_meta"], "pct": pct, "zona": zona,
                        "guardado_mes": guardado_mes, "movs": [dict(m) for m in movs]},
            "e_inverno": dia.month in MESES_INVERNO}


def texto_telegram_caixa(cx: dict, link: str) -> str:
    h, m, inv = cx["hoje"], cx["mes"], cx["inverno"]
    bola = {"verde": "🟢", "amarelo": "🟡", "vermelho": "🔴"}[inv["zona"]]
    linhas = [
        "\n\n💰 <b>Caixa de hoje</b>",
        f"Vendas {brl(h['receita'])} · custo {brl(h['custo'])} → ganho <b>{brl(h['ganho'])}</b>",
        f"🔄 Reposição {brl(h['reposicao'])} · 🧾 Loja {brl(h['loja'])} · 🏡 Família {brl(h['familia'])}"
        + (f" · ❄️ Inverno {brl(h['inverno'])}" if not cx["e_inverno"] else "")
        + f" · 🚀 Desenv. {brl(h['desenvolvimento'])}",
    ]
    if cx["e_inverno"] and h["tirar_inverno"] > 0:
        linhas.append(f"❄️ Tirar da reserva hoje: {brl(h['tirar_inverno'])}")
    falta_fam = m["precisa_familia"] - m["familia"]
    linhas.append(f"No mês: ganho {brl(m['ganho'])} · Família {brl(m['familia'])} de {brl(m['precisa_familia'])}"
                  + (f" (faltam {brl(falta_fam)})" if falta_fam > 1 else " ✅")
                  + (f" · separar p/ Inverno {brl(m['inverno'])}, guardado {brl(inv['guardado_mes'])}" if not cx["e_inverno"] else ""))
    linhas.append(f"{bola} Reserva inverno: {brl(inv['saldo'])} de {brl(inv['meta'])}")
    linhas.append(f"Caixa: {link}")
    return "\n".join(linhas)
