"""Lança a compra de capacitores da Shopee (25/12/2026) em Compras → Pedidos.

Uso (na pasta script/, lê DATABASE_URL de catalog/.env como os outros scripts):
    python compra_shopee_2026_12_25.py              -> só mostra o que vai fazer (não grava nada)
    python compra_shopee_2026_12_25.py --aplicar    -> grava os pedidos
    python compra_shopee_2026_12_25.py --aplicar --criar
        -> também cadastra os 3 capacitores que ainda não existem (inativos, sem foto: ative no admin)

Quando chegar, é só marcar "Chegou" em Compras → Pedidos: a entrada no estoque e o custo são lançados lá.
Rodar duas vezes não duplica (procura a nota "Shopee 25/12").
"""
import math, os, re, sys
from datetime import date, timedelta

import psycopg2
import psycopg2.extras

NOTA = "Shopee 25/12"
PREVISAO = date(2026, 12, 25) + timedelta(days=12)   # Shopee + feriados

# (id do produto ou None se não existe, nome do anúncio, loja, qtd, preço unitário pago)
ITENS = [
    (6,    "Capacitor 60+12uf metal 440v",              "ASASDEOUROREFRIGERACAO", 3, 49.28),
    (402,  "Capacitor 60+6uf metal 440v",               "ASASDEOUROREFRIGERACAO", 3, 49.28),
    (239,  "Capacitor 60+8uf metal 440v",               "ASASDEOUROREFRIGERACAO", 1, 49.28),
    (48,   "Capacitor Duplo 30+2,5uF 450V alumínio",    "EMBRAR",                 1, 26.90),
    (None, "Capacitor Duplo 50+12uF 440V EOS",          "GLACIALREFRIGERACAOCONCORDIA", 1, 56.30),
    (None, "Capacitor Duplo 35+12uF 440V",              "GLACIALREFRIGERACAOCONCORDIA", 1, 52.88),
    (238,  "Capacitor 55+2,5uF 440V CBB65",             "EVF DISTRIBUIDORA",      1, 35.98),
    (226,  "Capacitor Duplo CBB65 35+2,5uF 450V",       "BRF PEÇAS",              2, 29.99),
    (350,  "Capacitor CBB65 30uF 450V",                 "BRF PEÇAS",              2, 24.99),
    (None, "Capacitor Duplo 60+7,5uF 440V Hulter",      "Refrigeração São Salvador", 1, 42.10),
    (402,  "Capacitor Duplo Hulter 60+6uF 440V",        "Eletro Cardoso",         2, 37.50),
]
# nome padronizado para os que não existem + produto "irmão" de onde copiar categoria/unidade/margem
NOVOS = {
    "Capacitor Duplo 50+12uF 440V EOS":     ("Capacitor Duplo 50+12uf 440V EOS", 6),
    "Capacitor Duplo 35+12uF 440V":         ("Capacitor Duplo 35+12uf 440V", 6),
    "Capacitor Duplo 60+7,5uF 440V Hulter": ("Capacitor Duplo 60+7,5uf 440V Hulter", 402),
}


def preco_venda(custo, irmao):
    """Mesma margem do produto irmão, arredondado para cima em R$ 0,50."""
    c, v = float(irmao["cost_price"] or 0), float(irmao["sale_price"] or 0)
    mult = v / c if c > 0 and v > 0 else 1.8
    return math.ceil(custo * mult * 2) / 2


def main():
    aplicar, criar = "--aplicar" in sys.argv, "--criar" in sys.argv
    url = os.environ.get("DATABASE_URL", "")
    env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "catalog", ".env")
    if not url and os.path.exists(env):
        with open(env, encoding="utf-8") as f:
            for line in f:
                if line.startswith("DATABASE_URL="):
                    url = line.split("=", 1)[1].strip().strip('"').strip("'")
    url = re.sub(r"^postgresql\+\w+://", "postgresql://", url)
    if not url:
        sys.exit("DATABASE_URL não encontrado em catalog/.env")
    conn = psycopg2.connect(url, connect_timeout=20)
    with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        ids = sorted({i for i, *_ in ITENS if i} | {s for _, s in NOVOS.values()})
        cur.execute("SELECT id, name, category_id, unit, sale_price, cost_price, google_category, brand "
                    "FROM products WHERE id = ANY(%s)", (list(ids),))
        prod = {r["id"]: r for r in cur.fetchall()}

        total = 0.0
        print(f"\n{'qtd':>3}  {'R$ un':>7}  produto no sistema  ←  anúncio (loja)")
        for pid, anuncio, loja, qtd, preco in ITENS:
            total += qtd * preco
            if pid and pid not in prod:
                print(f"{qtd:>3}  {preco:7.2f}  ❌ id {pid} NÃO ENCONTRADO  ←  {anuncio} ({loja})")
                continue
            alvo = f"#{pid} {prod[pid]['name']}" if pid else f"🆕 {NOVOS[anuncio][0]} (não existe)"
            print(f"{qtd:>3}  {preco:7.2f}  {alvo}  ←  {anuncio} ({loja})")
        print(f"\nTotal dos itens: R$ {total:.2f}  (o carrinho mostra R$ 725,38 com cupons)")

        if not aplicar:
            print("\nNada gravado. Confira os nomes acima e rode de novo com --aplicar"
                  + (" (e --criar para cadastrar os novos)." if any(i is None for i, *_ in ITENS) else "."))
            return

        feitos = pulados = 0
        for pid, anuncio, loja, qtd, preco in ITENS:
            if pid is None:
                nome, irmao_id = NOVOS[anuncio]
                cur.execute("SELECT id FROM products WHERE lower(name) = lower(%s)", (nome,))
                r = cur.fetchone()
                if r:
                    pid = r["id"]
                elif criar:
                    ir = prod[irmao_id]
                    venda = preco_venda(preco, ir)
                    cur.execute("""INSERT INTO products (name, category_id, unit, sale_price, cost_price, min_stock,
                                       active, google_category, brand)
                                   VALUES (%s, %s, %s, %s, %s, 0, FALSE, %s, %s) RETURNING id""",
                                (nome, ir["category_id"], ir["unit"], venda, preco, ir["google_category"], ir["brand"]))
                    pid = cur.fetchone()["id"]
                    print(f"🆕 cadastrado #{pid} {nome} — venda R$ {venda:.2f} (INATIVO: confira preço, foto e ative)")
                else:
                    print(f"⏭  {nome}: não existe — rode com --criar ou cadastre no admin")
                    pulados += 1
                    continue
            cur.execute("SELECT 1 FROM shopping_list WHERE product_id = %s AND note LIKE %s AND fornecedor = %s",
                        (pid, NOTA + "%", "Shopee – " + loja))
            if cur.fetchone():
                pulados += 1
                continue
            cur.execute("""INSERT INTO shopping_list (product_id, qty_needed, note, status, fornecedor,
                               pedido_em, previsao, unit_cost)
                           VALUES (%s, %s, %s, 'pedido', %s, CURRENT_DATE, %s, %s)""",
                        (pid, qtd, NOTA, "Shopee – " + loja, PREVISAO, preco))
            feitos += 1
        conn.commit()
        print(f"\n✅ {feitos} pedidos lançados em Compras → Pedidos (previsão {PREVISAO:%d/%m})"
              + (f", {pulados} pulados (já lançados ou sem produto)" if pulados else ""))


if __name__ == "__main__":
    main()
