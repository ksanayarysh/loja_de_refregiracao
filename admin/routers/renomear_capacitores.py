"""Padronização única dos nomes dos capacitores (dez/2026).

Regra da Ksenia: capacitância com "uf" minúsculo, sem µ e sem espaço (35+2,5uf); V e marca só quando conhecidos.
Só renomeia se o nome atual ainda for exatamente o antigo (se alguém já mudou na mão, não mexe).
Guarda o slug antigo em product_slug_history -> o site responde 301 da URL antiga para a nova
(o g:id do feed do Google é o id do produto e não muda).
"""
import logging
import re
import unicodedata

from sqlalchemy import text

from dependencies import engine

log = logging.getLogger(__name__)

MARCA = "capacitores_nomes_2026_12"

RENOMEAR = {
    404: ("Capacitor Duplo 30+5 MFD 450VAC", "Capacitor Duplo 30+5uf 450V EOS"),
    405: ("Capacitor Duplo 30+6 MFD 440VAC", "Capacitor Duplo 30+6uf 440V EOS"),
    403: ("Capacitor Duplo 60+3 MFD 440V", "Capacitor Duplo 60+3uf 440V Hulter"),
    409: ("Capacitor Eletrolitico 72uf 330v Epx", "Capacitor Eletrolítico 72uf 330V Epx"),
    395: ("Capacitor Motor Lavadora 35uF 250V com Terminal (127V)", "Capacitor Máquina de Lavar 35uf 250V"),
    396: ("Capacitor Motor Lavadora 45uF 250V com Terminal (127V)", "Capacitor Máquina de Lavar 45uf 250V"),
    402: ("Capacitor Partida Ar Condicionado 60+6uf 440v", "Capacitor Duplo 60+6uf 440V Hulter"),
    42: ("capacitor 10uf", "Capacitor 10uf"),
    255: ("capacitor 10uf para maquina de lavar", "Capacitor Máquina de Lavar 10uf"),
    41: ("capacitor 15+2,5uf", "Capacitor Duplo 15+2,5uf"),
    254: ("capacitor 15uf para maquina de lavar", "Capacitor Máquina de Lavar 15uf"),
    34: ("capacitor 20+2,5uf", "Capacitor Duplo 20+2,5uf"),
    228: ("capacitor 20+3uf", "Capacitor Duplo 20+3uf"),
    229: ("capacitor 20+4uf", "Capacitor Duplo 20+4uf"),
    227: ("capacitor 20+5uf", "Capacitor Duplo 20+5uf"),
    52: ("capacitor 25+2,5uf", "Capacitor Duplo 25+2,5uf"),
    422: ("capacitor 25+3uf 440v Terminal Hutler", "Capacitor Duplo 25+3uf 440V Hulter"),
    356: ("capacitor 25+5uf 440VAC Eos", "Capacitor Duplo 25+5uf 440V EOS"),
    48: ("capacitor 30+2,5uf", "Capacitor Duplo 30+2,5uf"),
    231: ("capacitor 30+3uf", "Capacitor Duplo 30+3uf"),
    350: ("capacitor 30uf 440v Terminal Hutler", "Capacitor 30uf 440V Hulter"),
    104: ("capacitor 35+1,5uf", "Capacitor Duplo 35+1,5uf"),
    226: ("capacitor 35+2,5uf", "Capacitor Duplo 35+2,5uf"),
    53: ("capacitor 35+3uf", "Capacitor Duplo 35+3uf"),
    230: ("capacitor 35+4uf", "Capacitor Duplo 35+4uf"),
    352: ("capacitor 35uf 440V Hutler", "Capacitor 35uf 440V Hulter"),
    232: ("capacitor 40+2,5uf", "Capacitor Duplo 40+2,5uf"),
    368: ("capacitor 40+3uf", "Capacitor Duplo 40+3uf"),
    234: ("capacitor 40+5uf", "Capacitor Duplo 40+5uf"),
    9: ("capacitor 40+6uf", "Capacitor Duplo 40+6uf"),
    251: ("capacitor 40uf", "Capacitor 40uf"),
    353: ("capacitor 40uf 440V Hutler", "Capacitor 40uf 440V Hulter"),
    236: ("capacitor 45+10uf", "Capacitor Duplo 45+10uf"),
    233: ("capacitor 45+2,5uf", "Capacitor Duplo 45+2,5uf"),
    7: ("capacitor 45+5uf", "Capacitor Duplo 45+5uf"),
    235: ("capacitor 45+7,5uf", "Capacitor Duplo 45+7,5uf"),
    248: ("capacitor 4uf/380V", "Capacitor 4uf 380V"),
    237: ("capacitor 50+5uf", "Capacitor Duplo 50+5uf"),
    40: ("capacitor 50uf", "Capacitor 50uf"),
    253: ("capacitor 50uf para maquina de lavar", "Capacitor Máquina de Lavar 50uf"),
    238: ("capacitor 55+2,5uf", "Capacitor Duplo 55+2,5uf"),
    249: ("capacitor 5uf/380V", "Capacitor 5uf 380V"),
    8: ("capacitor 60+10uf", "Capacitor Duplo 60+10uf"),
    6: ("capacitor 60+12uf", "Capacitor Duplo 60+12uf"),
    47: ("capacitor 60+2,5uf", "Capacitor Duplo 60+2,5uf"),
    239: ("capacitor 60+8uf", "Capacitor Duplo 60+8uf"),
    250: ("capacitor 9uf/380V EOS", "Capacitor 9uf 380V EOS"),
    5: ("capacitor Eos Cbb65 45+7uf 380vac 50/60hz 25/70/21", "Capacitor Duplo 45+7uf 380V EOS"),
    115: ("capacitor de partida 270-324uf 110vac motor Weg 110/220", "Capacitor de Partida 270-324uf 110V WEG"),
    99: ("capacitor do ventilador 1uf", "Capacitor Ventilador 1uf"),
    35: ("capacitor do ventilador 2,5uf", "Capacitor Ventilador 2,5uf"),
    100: ("capacitor do ventilador 2uf", "Capacitor Ventilador 2uf"),
    101: ("capacitor do ventilador 3uf", "Capacitor Ventilador 3uf"),
    256: ("capacitor do ventilador 5uf", "Capacitor Ventilador 5uf"),
    369: ("capacitor duplo 20+2uf 440V terminal metal", "Capacitor Duplo 20+2uf 440V"),
    55: ("capacitor duplo 20+4 380v Eos", "Capacitor Duplo 20+4uf 380V EOS"),
    351: ("capacitor duplo 35+6uf 440V Hulter", "Capacitor Duplo 35+6uf 440V Hulter"),
    370: ("capacitor duplo 50+10uf 440V terminal metal", "Capacitor Duplo 50+10uf 440V"),
    54: ("capacitor duplo permanante 35+2,5uf de aluminio 440V hulter", "Capacitor Duplo 35+2,5uf 440V Hulter Alumínio"),
    119: ("capacitor multiplicador de velocidade", "Capacitor Multiplicador de Velocidade Ventilador"),
    103: ("capacitor permanente 40uf 380vac para ar condicionado", "Capacitor 40uf 380V"),
    246: ("capacitor permanente de plastico 2,5uf 440V", "Capacitor 2,5uf 440V Plástico"),
}


def slugify(t: str) -> str:
    """Igual ao slugify do catálogo (catalog/router.py)."""
    t = (t or "").strip().lower()
    t = unicodedata.normalize("NFKD", t)
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = t.replace("+", " plus ")
    t = re.sub(r"[^\w\s-]", " ", t)
    t = re.sub(r"[\s_]+", "-", t)
    return re.sub(r"-+", "-", t).strip("-")


async def renomear_uma_vez(marca: str, mapa: dict, rotulo: str):
    """Renomeia uma vez (marca em app_migrations). Só mexe se o nome atual ainda for o antigo;
    guarda o slug antigo em product_slug_history (301 no site)."""
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": marca})).scalar():
                return
            await conn.execute(text("""
                CREATE TABLE IF NOT EXISTS product_slug_history (
                    slug TEXT PRIMARY KEY, product_id INT NOT NULL, seen_at TIMESTAMPTZ DEFAULT NOW())"""))
            atuais = {r[0]: r[1] for r in (await conn.execute(text("SELECT id, name FROM products"))).all()}
            # slugs que já existem em OUTROS produtos: não pode repetir (o feed e o site se baseiam no nome)
            ocupados = {slugify(n): i for i, n in atuais.items()}
            feitos = 0
            for pid, (antigo, novo) in mapa.items():
                atual = atuais.get(pid)
                if atual is None or atual.strip().lower() != antigo.strip().lower():
                    continue
                s_novo = slugify(novo)
                if ocupados.get(s_novo, pid) != pid:
                    log.warning("%s: %s pulado (slug %s já é de outro produto)", rotulo, pid, s_novo)
                    continue
                await conn.execute(text("""
                    INSERT INTO product_slug_history (slug, product_id) VALUES (:s, :i)
                    ON CONFLICT (slug) DO UPDATE SET product_id = EXCLUDED.product_id, seen_at = NOW()"""),
                    {"s": slugify(atual), "i": pid})
                await conn.execute(text("UPDATE products SET name = :n WHERE id = :i"), {"n": novo, "i": pid})
                ocupados.pop(slugify(atual), None)
                ocupados[s_novo] = pid
                feitos += 1
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": marca})
            log.info("%s: %s nomes padronizados", rotulo, feitos)
    except Exception:
        log.exception("renomear %s falhou", rotulo)


async def renomear_capacitores_uma_vez():
    await renomear_uma_vez(MARCA, RENOMEAR, "capacitores")
