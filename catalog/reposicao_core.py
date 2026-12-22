"""Reposição e encalhados — cálculo compartilhado.

ATENÇÃO: este arquivo existe igual em admin/routers/reposicao_core.py e catalog/reposicao_core.py
(os dois serviços sobem separados no Railway). Ao mudar um, copie para o outro.

Reposição: ritmo de venda (60% últimos 30 dias + 40% últimos 90) contra o estoque, levando em conta
o prazo de entrega (a loja não consegue repor rápido). Gás por kg conta as botijas fechadas.
Encalhados: com estoque, sem venda há 120+ dias e no estoque há 120+ dias.
"""
import math
from datetime import date, timedelta

from sqlalchemy import text

PRAZO_PADRAO = 10      # dias até a mercadoria chegar
COBERTURA_PADRAO = 30  # comprar para quantos dias de venda depois que chegar
DIAS_ENCALHE = 120


async def _garantir(conn):
    await conn.execute(text("""CREATE TABLE IF NOT EXISTS reposicao_ignorar (
        product_id INT PRIMARY KEY, criado_em TIMESTAMPTZ DEFAULT NOW())"""))


def _fmt_q(q: float, unit: str) -> str:
    if (unit or "un").lower() in ("un", "und", "unid", "pc", "pç"):
        return str(int(math.ceil(q - 1e-9)))
    return (f"{q:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


async def calcular_reposicao(conn, prazo: int = PRAZO_PADRAO, cobertura: int = COBERTURA_PADRAO) -> dict:
    await _garantir(conn)
    hoje = date.today()
    rows = (await conn.execute(text("""
        WITH est AS (SELECT product_id, SUM(qty) AS q FROM stock_movements GROUP BY product_id),
             v AS (SELECT product_id,
                          SUM(qty) FILTER (WHERE sold_at >= :d30) AS v30,
                          SUM(qty) FILTER (WHERE sold_at >= :d90) AS v90,
                          COUNT(DISTINCT sold_at) FILTER (WHERE sold_at >= :d90 AND qty > 0) AS dias90,
                          MAX(sold_at) FILTER (WHERE qty > 0) AS ultima
                     FROM sales_rel WHERE sold_at >= :d90 GROUP BY product_id),
             bot AS (SELECT b.linked_product_id AS pid, SUM(COALESCE(e.q, 0) * b.linked_qty) AS kg,
                            MIN(b.name) AS nome_botija, MIN(b.linked_qty) AS kg_botija, MIN(b.id) AS botija_id
                       FROM products b LEFT JOIN est e ON e.product_id = b.id
                      WHERE b.linked_product_id IS NOT NULL AND b.active GROUP BY b.linked_product_id)
        SELECT p.id, p.name, COALESCE(p.unit, 'un') AS unit, COALESCE(p.min_stock, 0) AS min_stock,
               COALESCE(p.cost_price, 0) AS custo, COALESCE(e.q, 0) AS estoque,
               COALESCE(v.v30, 0) AS v30, COALESCE(v.v90, 0) AS v90, COALESCE(v.dias90, 0) AS dias90, v.ultima,
               COALESCE(bot.kg, 0) AS kg_botijas, bot.nome_botija, bot.kg_botija, bot.botija_id,
               (p.linked_product_id IS NOT NULL) AS eh_botija
          FROM products p
          LEFT JOIN est e ON e.product_id = p.id
          LEFT JOIN v ON v.product_id = p.id
          LEFT JOIN bot ON bot.pid = p.id
         WHERE p.active AND NOT COALESCE(p.sob_encomenda, FALSE)
           AND p.id NOT IN (SELECT product_id FROM reposicao_ignorar)
    """), {"d30": hoje - timedelta(days=30), "d90": hoje - timedelta(days=90)})).mappings().all()

    pedir_ja, semana, zerados = [], [], []
    for r in rows:
        if r["eh_botija"]:
            continue  # a botija entra no cálculo do gás por kg
        v30, v90 = max(float(r["v30"]), 0), max(float(r["v90"]), 0)
        ritmo = 0.6 * v30 / 30 + 0.4 * v90 / 90          # por dia
        estoque = float(r["estoque"])
        total = estoque + float(r["kg_botijas"])          # gás: kg soltos + botijas fechadas
        minimo = float(r["min_stock"])
        if r["dias90"] < 2 and not (minimo > 0 and total <= minimo):
            continue  # venda única não é tendência
        dias = total / ritmo if ritmo > 0 else None
        falta = max(ritmo * (prazo + cobertura) - total, 0)
        if minimo > 0:
            falta = max(falta, minimo * 2 - total)
        item = {
            "id": r["id"], "name": r["name"], "unit": r["unit"], "estoque": total,
            "estoque_txt": _fmt_q(total, r["unit"]) if total > 0 else "0",
            "dias": None if dias is None else int(dias), "v30": v30, "v90": v90,
            "ultima": r["ultima"], "custo": float(r["custo"]),
            "comprar_txt": _fmt_q(falta, r["unit"]) + " " + r["unit"],
            "lista_id": r["id"], "comprar_qtd": _fmt_q(falta, r["unit"]),
            "tendencia": "↑" if v30 / 30 > v90 / 90 * 1.25 else ("↓" if v30 / 30 < v90 / 90 * 0.75 else ""),
        }
        if r["kg_botija"] and falta > 0:
            n = math.ceil(falta / float(r["kg_botija"]))
            item["comprar_txt"] = f"{n} botija{'s' if n > 1 else ''} ({r['nome_botija']})"
            item["lista_id"], item["comprar_qtd"] = r["botija_id"], str(n)
        if falta <= 0:
            continue
        item["valor"] = falta * float(r["custo"])
        if total <= 0:
            zerados.append(item)
        elif (dias is not None and dias <= prazo) or (minimo > 0 and total <= minimo):
            pedir_ja.append(item)
        elif dias is not None and dias <= prazo + 14:
            semana.append(item)
    zerados.sort(key=lambda x: -x["v90"])
    pedir_ja.sort(key=lambda x: (x["dias"] if x["dias"] is not None else 0))
    semana.sort(key=lambda x: x["dias"])
    return {"zerados": zerados, "pedir_ja": pedir_ja, "semana": semana, "prazo": prazo, "cobertura": cobertura}


async def calcular_encalhados(conn, dias: int = DIAS_ENCALHE) -> dict:
    hoje = date.today()
    lim = hoje - timedelta(days=dias)
    rows = (await conn.execute(text("""
        WITH est AS (SELECT product_id, SUM(qty) AS q, MIN(moved_at) FILTER (WHERE qty > 0) AS desde
                       FROM stock_movements GROUP BY product_id),
             v AS (SELECT product_id, MAX(sold_at) AS ultima FROM sales_rel WHERE qty > 0 GROUP BY product_id)
        SELECT p.id, p.name, COALESCE(p.unit, 'un') AS unit, COALESCE(c.name, '') AS categoria,
               e.q AS estoque, COALESCE(p.cost_price, 0) AS custo, COALESCE(p.sale_price, 0) AS preco,
               p.promo_price, p.promo_until, v.ultima, e.desde,
               (p.image IS NULL OR p.image = '') AS sem_foto, LENGTH(COALESCE(p.description, '')) AS descr
          FROM products p
          JOIN est e ON e.product_id = p.id
          LEFT JOIN v ON v.product_id = p.id
          LEFT JOIN categories c ON c.id = p.category_id
         WHERE p.active AND e.q > 0 AND p.linked_product_id IS NULL
           AND COALESCE(v.ultima, DATE '1900-01-01') < :lim
           AND COALESCE(e.desde, p.created_at::date, :lim) <= :lim
    """), {"lim": lim})).mappings().all()
    itens, placas = [], []
    for r in rows:
        valor = float(r["estoque"]) * float(r["custo"])
        dicas = []
        if r["sem_foto"]:
            dicas.append("sem foto no site")
        if (r["descr"] or 0) < 80:
            dicas.append("descrição curta: pôr modelos compatíveis")
        promo_ativa = r["promo_price"] is not None and (r["promo_until"] is None or r["promo_until"] >= hoje)
        it = {"id": r["id"], "name": r["name"], "unit": r["unit"], "categoria": r["categoria"],
              "estoque_txt": _fmt_q(float(r["estoque"]), r["unit"]), "valor": valor,
              "preco": float(r["preco"]), "custo": float(r["custo"]), "promo_ativa": promo_ativa,
              "ultima": r["ultima"], "dicas": dicas}
        if "placa" in it["categoria"].lower() or it["name"].lower().startswith("placa"):
            placas.append(it)  # placa parada não é falta de procura (muitos modelos): manter e divulgar
            continue
        # sugestão: produto caro → promoção leve + oferecer aos técnicos; barato → kit/brinde ou promoção maior
        if promo_ativa:
            it["acao"] = "Já em promoção: divulgar (Instagram, status do WhatsApp, técnicos)"
        elif valor >= 150:
            it["acao"] = "Promoção −15% por 30 dias + oferecer aos técnicos"
            it["pct"] = 15
        else:
            it["acao"] = "Promoção −25% ou usar como brinde em kit"
            it["pct"] = 25
        itens.append(it)
    itens.sort(key=lambda x: -x["valor"])
    placas.sort(key=lambda x: -x["valor"])
    return {"itens": itens, "placas": placas, "dias": dias,
            "total": sum(i["valor"] for i in itens) + sum(i["valor"] for i in placas)}


def brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def texto_telegram_reposicao(rep: dict, link: str) -> str:
    def linha(i):
        d = f"{i['dias']} dias" if i["dias"] is not None else "—"
        return f"  • {i['name'][:55]} — tem {i['estoque_txt']} ({d}) → comprar {i['comprar_txt']}"
    partes = []
    if rep["zerados"]:
        partes.append("❌ <b>Acabou e vende:</b>\n" + "\n".join(linha(i) for i in rep["zerados"][:8]))
    if rep["pedir_ja"]:
        partes.append(f"🔴 <b>Pedir já</b> (acaba antes de chegar, prazo {rep['prazo']} dias):\n"
                      + "\n".join(linha(i) for i in rep["pedir_ja"][:10]))
    if not partes:
        return ""
    extra = f"\n🟡 Pedir nas próximas 2 semanas: {len(rep['semana'])} itens" if rep["semana"] else ""
    return "\n\n🛒 <b>Reposição</b>\n" + "\n\n".join(partes) + extra + f"\nLista completa: {link}"


def texto_telegram_encalhados(enc: dict, link: str) -> str:
    if not enc["itens"] and not enc["placas"]:
        return ""
    linhas = "\n".join(f"  • {i['name'][:55]} — {i['estoque_txt']} {i['unit']} ({brl(i['valor'])}) → {i['acao']}"
                       for i in enc["itens"][:10])
    return (f"\n\n🧊 <b>Parados há {enc['dias']}+ dias</b> — {brl(enc['total'])} em estoque parado\n{linhas}"
            + (f"\n  + {len(enc['placas'])} placas paradas (manter, divulgar modelos)" if enc["placas"] else "")
            + f"\nLista completa: {link}")


async def texto_telegram_compras(conn, link: str) -> str:
    """Lista de compras da admin: o que está «a pedir» e os pedidos atrasados / que chegam hoje ou amanhã."""
    try:
        pedir = (await conn.execute(text("""
            SELECT p.name, sl.qty_needed, COALESCE(p.unit, 'un') AS unit
              FROM shopping_list sl JOIN products p ON p.id = sl.product_id
             WHERE sl.status = 'pedir' ORDER BY sl.created_at"""))).mappings().all()
        pedidos = (await conn.execute(text("""
            SELECT COALESCE(sl.fornecedor, 'sem fornecedor') AS f, sl.previsao, COUNT(*) AS n
              FROM shopping_list sl
             WHERE sl.status = 'pedido' AND sl.previsao IS NOT NULL AND sl.previsao <= CURRENT_DATE + 1
             GROUP BY 1, 2 ORDER BY 2"""))).mappings().all()
    except Exception:
        return ""  # tabela ainda sem as colunas novas (abre a página Compras na admin uma vez)
    if not pedir and not pedidos:
        return ""
    partes = []
    if pedir:
        linhas = "\n".join(f"  • {r['name'][:55]} — {_fmt_q(float(r['qty_needed']), r['unit'])} {r['unit']}" for r in pedir[:15])
        mais = f"\n  + {len(pedir) - 15} itens" if len(pedir) > 15 else ""
        partes.append(f"📝 <b>A pedir ({len(pedir)})</b>\n{linhas}{mais}")
    if pedidos:
        hoje = date.today()
        def quando(d):
            dias = (d - hoje).days
            return f"⚠️ atrasado {-dias} dia{'s' if dias < -1 else ''}" if dias < 0 else ("chega hoje" if dias == 0 else "chega amanhã")
        partes.append("🚚 <b>Pedidos</b>\n" + "\n".join(f"  • {r['f']}: {r['n']} item(s) — {quando(r['previsao'])}" for r in pedidos))
    return "\n\n🛒 <b>Compras</b>\n" + "\n\n".join(partes) + f"\nLista: {link}"
