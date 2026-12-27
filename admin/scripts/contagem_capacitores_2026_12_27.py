"""Correção de estoque — contagem de capacitores de 27/12/2026 (caderno).

Grava a QUANTIDADE CONTADA: calcula a diferença com o saldo atual e lança um movimento 'ajuste'.
Lê DATABASE_URL de catalog/.env. Rodar na raiz do projeto Loja:

    python script/contagem_capacitores_2026_12_27.py            -> só mostra (não grava)
    python script/contagem_capacitores_2026_12_27.py --aplicar  -> grava

Rodar de novo não duplica: se o saldo já é o contado, não lança nada.
"""
import os, re, sys

import psycopg2

NOTA = "Contagem 27/12/2026"

# id, pedaço que tem que estar no nome (conferência), quantidade contada
CONTAGEM = [
    (55,  "20+4",  0),   # 20+4 380V EOS — não tem (o 20+4 comum #229 fica com 1)
    (229, "20+4",  1),   # 20+4 — só um
    (9,   "40+6",  0),   # 40+6 — não tem
    (53,  "35+3",  3),   # 35+3 — tem 3
    (232, "40+2,5", 3),  # 40+2,5 — só tem 3
    # 35+2,5: contou 4 = #226 (3) + #54 Hulter alumínio (1) — já bate, não mexe
]
# Capacitor 25uF achado na contagem, ainda sem cadastro
NOVO_25 = "Capacitor 25uf 440V"
IRMAO_25 = 350  # capacitor 30uf 440v: copia categoria, unidade e preço de venda

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
url = os.environ.get("DATABASE_URL", "")
env = os.path.join(ROOT, "catalog", ".env")
if not url and os.path.exists(env):
    with open(env, encoding="utf-8") as f:
        for line in f:
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip().strip('"').strip("'")
url = re.sub(r"^postgresql\+\w+://", "postgresql://", url)
if not url:
    sys.exit("DATABASE_URL não encontrado em catalog/.env")

aplicar = "--aplicar" in sys.argv
conn = psycopg2.connect(url, connect_timeout=20)
cur = conn.cursor()


def saldo(pid):
    cur.execute("SELECT COALESCE(SUM(qty), 0) FROM stock_movements WHERE product_id = %s", (pid,))
    return float(cur.fetchone()[0])


print(f"\n{'produto':55} {'sistema':>8} {'contado':>8} {'ajuste':>7}")
erro = False
for pid, trecho, contado in CONTAGEM:
    cur.execute("SELECT name FROM products WHERE id = %s", (pid,))
    r = cur.fetchone()
    if not r or trecho not in r[0].replace(" ", ""):
        print(f"❌ #{pid}: nome não confere ({r[0] if r else 'não existe'}) — nada gravado")
        erro = True
        continue
    s = saldo(pid)
    d = contado - s
    print(f"#{pid} {r[0][:50]:50} {s:8.0f} {contado:8.0f} {d:+7.0f}")
    if aplicar and abs(d) > 1e-9:
        cur.execute("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                       VALUES (%s, %s, 'ajuste', %s, CURRENT_DATE)""", (pid, d, NOTA))
if erro:
    conn.rollback()
    sys.exit("\nAlgum produto não conferiu: me mande a mensagem acima.")

# 25uF
cur.execute("SELECT id FROM products WHERE lower(trim(name)) = lower(%s)", (NOVO_25,))
r = cur.fetchone()
resp = input(f"\nQuantos '{NOVO_25}' você contou? (Enter = pular): ").strip()
if resp:
    qtd = float(resp.replace(",", "."))
    if r:
        pid = r[0]
        d = qtd - saldo(pid)
        print(f"#{pid} {NOVO_25}: ajuste {d:+.0f}")
        if aplicar and abs(d) > 1e-9:
            cur.execute("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                           VALUES (%s, %s, 'ajuste', %s, CURRENT_DATE)""", (pid, d, NOTA))
    else:
        cur.execute("SELECT category_id, unit, sale_price, cost_price, google_category, brand FROM products WHERE id = %s",
                    (IRMAO_25,))
        cat, unit, venda, custo, gcat, brand = cur.fetchone()
        print(f"🆕 vai cadastrar '{NOVO_25}' (INATIVO, venda R$ {float(venda or 0):.2f} como o 30uF) com {qtd:.0f} un")
        if aplicar:
            cur.execute("""INSERT INTO products (name, category_id, unit, sale_price, cost_price, min_stock, active,
                               google_category, brand)
                           VALUES (%s, %s, %s, %s, %s, 0, FALSE, %s, %s) RETURNING id""",
                        (NOVO_25, cat, unit, venda, custo, gcat, brand))
            pid = cur.fetchone()[0]
            cur.execute("""INSERT INTO stock_movements (product_id, qty, movement_type, note, moved_at)
                           VALUES (%s, %s, 'saldo_inicial', %s, CURRENT_DATE)""", (pid, qtd, NOTA))
            print(f"   cadastrado #{pid}: confira preço/custo, foto e ative no admin")

if aplicar:
    conn.commit()
    print("\n✅ Estoque corrigido.")
else:
    print("\nNada gravado. Se estiver certo, rode com --aplicar.")
