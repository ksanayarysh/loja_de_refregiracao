"""Reposição e encalhados — cálculo compartilhado.

ATENÇÃO: este arquivo existe igual em admin/routers/reposicao_core.py e catalog/reposicao_core.py
(os dois serviços sobem separados no Railway). Ao mudar um, copie para o outro.

Reposição: pulmão (buffer) do Goldratt — repõe o que vendeu até o estoque alvo; zonas 🔴🟡🟢 (ver calcular_reposicao).
Encalhados: com estoque, sem venda há 120+ dias e no estoque há 120+ dias.
"""
import math
from datetime import date, timedelta

from sqlalchemy import text

PRAZO_PADRAO = 7       # dias até a mercadoria chegar (padrão; cada produto pode ter o seu)
FATOR_SEGURANCA = 1.2  # alvo = maior venda já vista dentro do prazo × este fator
DIAS_HISTORICO = 90
DIAS_ENCALHE = 120


async def _garantir(conn):
    await conn.execute(text("""CREATE TABLE IF NOT EXISTS reposicao_ignorar (
        product_id INT PRIMARY KEY, criado_em TIMESTAMPTZ DEFAULT NOW())"""))
    await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS prazo_entrega INT"))
    await conn.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS estoque_alvo NUMERIC(10,3)"))


def _eh_un(unit: str) -> bool:
    return (unit or "un").lower() in ("un", "und", "unid", "pc", "pç", "par", "kit", "cx", "rolo", "pct")


def _fmt_q(q: float, unit: str) -> str:
    if _eh_un(unit):
        return str(int(math.ceil(q - 1e-9)))
    return (f"{q:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def _arred(q: float, unit: str) -> float:
    return float(math.ceil(q - 1e-9)) if _eh_un(unit) else math.ceil(q * 10 - 1e-9) / 10


async def calcular_reposicao(conn, prazo_padrao: int = PRAZO_PADRAO) -> dict:
    """Pulmão (buffer) por produto, pelo método do Goldratt:
    alvo = maior quantidade vendida em qualquer janela de «prazo» dias nos últimos 90 dias × 1,2
    (ou o alvo manual do produto). Zona pelo que tem na prateleira:
    🔴 até 1/3 do alvo · 🟡 até 2/3 · 🟢 acima · ⚪ excesso (mais que o dobro do alvo).
    Comprar = alvo − prateleira − já pedido − já na lista «a pedir» (repõe exatamente o que vendeu).
    Gás por kg conta as botijas fechadas e o pedido sai em botijas."""
    await _garantir(conn)
    hoje = date.today()
    ini = hoje - timedelta(days=DIAS_HISTORICO - 1)
    tem_lista = bool((await conn.execute(text("SELECT to_regclass('public.shopping_list')"))).scalar())
    lista_sql = """, lista AS (SELECT product_id,
                          SUM(qty_needed) FILTER (WHERE status = 'pedido') AS pedido,
                          SUM(qty_needed) FILTER (WHERE status = 'pedir') AS pedir
                     FROM shopping_list GROUP BY product_id)""" if tem_lista else \
        ", lista AS (SELECT NULL::int AS product_id, 0::numeric AS pedido, 0::numeric AS pedir WHERE FALSE)"
    rows = (await conn.execute(text(f"""
        WITH est AS (SELECT product_id, SUM(qty) AS q FROM stock_movements GROUP BY product_id)
        {lista_sql},
             bot AS (SELECT b.linked_product_id AS pid, SUM(COALESCE(e.q, 0) * b.linked_qty) AS kg,
                            SUM((COALESCE(l.pedido, 0) + COALESCE(l.pedir, 0)) * b.linked_qty) AS kg_vindo,
                            MIN(b.name) AS nome_botija, MIN(b.linked_qty) AS kg_botija, MIN(b.id) AS botija_id
                       FROM products b LEFT JOIN est e ON e.product_id = b.id LEFT JOIN lista l ON l.product_id = b.id
                      WHERE b.linked_product_id IS NOT NULL AND b.active GROUP BY b.linked_product_id)
        SELECT p.id, p.name, COALESCE(p.unit, 'un') AS unit, COALESCE(p.min_stock, 0) AS min_stock,
               p.prazo_entrega, p.estoque_alvo, COALESCE(p.cost_price, 0) AS custo,
               COALESCE(e.q, 0) AS estoque, COALESCE(l.pedido, 0) AS pedido, COALESCE(l.pedir, 0) AS pedir,
               COALESCE(bot.kg, 0) AS kg_botijas, COALESCE(bot.kg_vindo, 0) AS kg_vindo,
               bot.nome_botija, bot.kg_botija, bot.botija_id
          FROM products p
          LEFT JOIN est e ON e.product_id = p.id
          LEFT JOIN lista l ON l.product_id = p.id
          LEFT JOIN bot ON bot.pid = p.id
         WHERE p.active AND NOT COALESCE(p.sob_encomenda, FALSE) AND p.linked_product_id IS NULL
           AND p.id NOT IN (SELECT product_id FROM reposicao_ignorar)
    """))).mappings().all()
    vendas = {}
    for pid, dia, q in (await conn.execute(text("""
            SELECT product_id, sold_at, SUM(qty) FROM sales_rel
             WHERE sold_at >= :ini GROUP BY 1, 2"""), {"ini": ini})).all():
        vendas.setdefault(pid, {})[dia] = max(float(q or 0), 0.0)

    vermelho, amarelo, verde, excesso, mapa = [], [], [], [], {}
    for r in rows:
        v = vendas.get(r["id"], {})
        prazo = int(r["prazo_entrega"] or prazo_padrao)
        dias_venda = sum(1 for q in v.values() if q > 0)
        if r["estoque_alvo"] is not None and float(r["estoque_alvo"]) > 0:
            alvo, manual = float(r["estoque_alvo"]), True
        elif dias_venda >= 2:
            serie = [v.get(ini + timedelta(days=i), 0.0) for i in range(DIAS_HISTORICO)]
            janela = sum(serie[:prazo])
            maior = janela
            for i in range(prazo, DIAS_HISTORICO):
                janela += serie[i] - serie[i - prazo]
                maior = max(maior, janela)
            alvo, manual = _arred(max(maior * FATOR_SEGURANCA, float(r["min_stock"])), r["unit"]), False
        else:
            continue  # sem venda repetida: fica fora do pulmão (novidade, sob encomenda ou parado)
        if alvo <= 0:
            continue
        prateleira = float(r["estoque"]) + float(r["kg_botijas"])
        vindo = float(r["pedido"]) + float(r["pedir"]) + float(r["kg_vindo"])
        falta = max(alvo - prateleira - vindo, 0.0)
        pct = prateleira / alvo
        zona = "vermelho" if pct <= 1 / 3 else ("amarelo" if pct <= 2 / 3 else ("excesso" if pct > 2 else "verde"))
        item = {
            "id": r["id"], "name": r["name"], "unit": r["unit"], "zona": zona, "pct": pct,
            "alvo": alvo, "alvo_txt": _fmt_q(alvo, r["unit"]), "manual": manual, "prazo": prazo,
            "estoque": prateleira, "estoque_txt": _fmt_q(max(prateleira, 0), r["unit"]),
            "vindo": vindo, "vindo_txt": _fmt_q(vindo, r["unit"]) if vindo > 0 else "",
            "falta": falta, "comprar_txt": "", "comprar_qtd": "", "lista_id": r["id"],
            "custo": float(r["custo"]), "valor_excesso": max(prateleira - alvo, 0) * float(r["custo"]),
        }
        if falta > 0:
            item["comprar_qtd"] = _fmt_q(falta, r["unit"])
            item["comprar_txt"] = f"{item['comprar_qtd']} {r['unit']}"
            if r["kg_botija"]:
                n = math.ceil(falta / float(r["kg_botija"]))
                item["comprar_txt"] = f"{n} botija{'s' if n > 1 else ''} ({r['nome_botija']})"
                item["lista_id"], item["comprar_qtd"] = r["botija_id"], str(n)
        mapa[r["id"]] = item
        {"vermelho": vermelho, "amarelo": amarelo, "verde": verde, "excesso": excesso}[zona].append(item)
    vermelho.sort(key=lambda x: x["pct"])
    amarelo.sort(key=lambda x: x["pct"])
    excesso.sort(key=lambda x: -x["valor_excesso"])
    return {"vermelho": vermelho, "amarelo": amarelo, "verde": verde, "excesso": excesso, "mapa": mapa,
            "prazo": prazo_padrao}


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
        vindo = f", já vem {i['vindo_txt']}" if i["vindo_txt"] else ""
        return f"  • {i['name'][:55]} — tem {i['estoque_txt']} de {i['alvo_txt']}{vindo} → comprar {i['comprar_txt']}"
    red = [i for i in rep["vermelho"] if i["comprar_txt"]]
    yel = [i for i in rep["amarelo"] if i["comprar_txt"]]
    if not red and not yel:
        return ""
    partes = []
    if red:
        partes.append(f"🔴 <b>Urgente ({len(red)})</b>\n" + "\n".join(linha(i) for i in red[:12])
                      + (f"\n  + {len(red) - 12} itens" if len(red) > 12 else ""))
    if yel:
        partes.append(f"🟡 <b>Pedir ({len(yel)})</b>\n" + "\n".join(linha(i) for i in yel[:10])
                      + (f"\n  + {len(yel) - 10} itens" if len(yel) > 10 else ""))
    return "\n\n🛒 <b>Reposição (pulmão)</b>\n" + "\n\n".join(partes) + f"\nLista completa: {link}"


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
