"""Uma vez: tira do pulmão/«Reposição» produtos que foram comprados sob encomenda para um cliente.
- Capacitor eletrolítico 72uF 330V: comprado uma vez para um cliente, não repor.
(Para outros casos, use o botão «não repor» na página Reposição e parados.)"""
from sqlalchemy import text

from dependencies import engine

MARCA = "nao_repor_72uf_2026_12"


async def nao_repor_fixos_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA})).scalar():
                return
            await conn.execute(text("""CREATE TABLE IF NOT EXISTS reposicao_ignorar (
                product_id INT PRIMARY KEY, criado_em TIMESTAMPTZ DEFAULT NOW())"""))
            await conn.execute(text("""
                INSERT INTO reposicao_ignorar (product_id)
                SELECT id FROM products WHERE name ILIKE '%eletrol%72%uf%' OR name ILIKE '%72%uf%330%'
                ON CONFLICT DO NOTHING"""))
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA})
    except Exception as e:
        print("nao_repor_fixos_uma_vez:", e)
