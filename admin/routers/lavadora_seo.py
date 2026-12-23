"""SEO das peças de máquina de lavar (dez/2026), uma vez só (marca em app_migrations).

1) Atuador de freio 127V Brastemp: nome com código e modelos (o Search Console mostrou que as pessoas buscam
   «atuador + modelo», ex. «atuador cwb09», «atuador de freio brastemp ative 11kg») + descrição com linhas
   (Ative, Clean, Facilite), sintoma e modelos escritos sem espaço. Slug antigo vai para product_slug_history (301).
2) Todas as peças da categoria de máquina de lavar: modelos escritos com espaço na descrição («CWB 09», «Bwk 12»)
   ganham também a forma junta e maiúscula («CWB09», «BWK12»), que é como o cliente digita.
"""
import logging
import re

from sqlalchemy import text

from dependencies import engine
from routers.renomear_capacitores import slugify

log = logging.getLogger(__name__)
MARCA = "lavadora_seo_2026_12"

ATUADOR_ANTIGO = "atuador de freio 127v brastemp"
ATUADOR_NOVO = "Atuador de Freio Lavadora Brastemp Consul 127V W10518616 – CWB09 BWK11 BWL11 BWC10 CWH12 Compatível"
ATUADOR_DESCR = """Atuador de freio compatível com lavadoras Brastemp e Consul 127V — linhas Brastemp Ative, Brastemp Clean e Consul Facilite, entre outras.

Máquina não centrifuga, não gira o cesto ou faz "tec-tec" e para? Pode ser o atuador de freio.

Modelos compatíveis: CWB09, CWB 09, CWC08, CWC10, CWG11, CWH12, CWL10, CWL16, CWE08, BWB11, BWC10, BWC11, BWF24, BWG11, BWH12, BWH15, BWJ11, BWK11, BWK12, BWK15, BWL09, BWL11, BWM08, BWQ24, BWT09, BWU11.
Código: W10518616. Voltagem: 127V (para 220V, consulte).

Não achou o modelo da sua máquina? Mande o modelo (etiqueta atrás da lavadora) no WhatsApp que confirmamos antes de você comprar."""

# «CWB 09», «Bwk 12», «LTD 15» → «CWB09», «BWK12», «LTD15» (palavras comuns e medidas ficam de fora)
_PALAVRAS = {"de", "da", "do", "das", "dos", "em", "kg", "ate", "com", "por", "para", "lava", "seca", "mais", "kit",
             "pol", "uma", "com", "sem", "ano", "anos", "mes", "dia", "dias", "nº", "no", "na", "nas", "nos", "ou", "e"}
_COD_ESPACO = re.compile(r"\b([A-Za-z]{2,4})\s(\d{2,3}[A-Za-z]{0,2})\b")


def _formas_juntas(descr: str) -> list:
    novas = []
    for a, b in _COD_ESPACO.findall(descr or ""):
        if a.lower() in _PALAVRAS or b.lower().endswith(("kg", "v", "w", "l", "m", "mm", "cm", "hz", "rpm")):
            continue
        junto = (a + b).upper()
        if junto.lower() not in (descr or "").lower() and junto not in novas:
            novas.append(junto)
    return novas


async def lavadora_seo_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA})).scalar():
                return
            await conn.execute(text("""CREATE TABLE IF NOT EXISTS product_slug_history (
                slug TEXT PRIMARY KEY, product_id INT NOT NULL, seen_at TIMESTAMPTZ DEFAULT NOW())"""))
            # 1) atuador
            at = (await conn.execute(text("SELECT id, name FROM products WHERE LOWER(TRIM(name)) = :n"),
                                     {"n": ATUADOR_ANTIGO})).first()
            if at:
                nomes = {slugify(r[0]) for r in (await conn.execute(text("SELECT name FROM products WHERE id <> :i"), {"i": at[0]})).all()}
                if slugify(ATUADOR_NOVO) not in nomes:
                    await conn.execute(text("""INSERT INTO product_slug_history (slug, product_id) VALUES (:s, :i)
                        ON CONFLICT (slug) DO UPDATE SET product_id = EXCLUDED.product_id, seen_at = NOW()"""),
                        {"s": slugify(at[1]), "i": at[0]})
                    await conn.execute(text("UPDATE products SET name = :n, description = :d WHERE id = :i"),
                                       {"n": ATUADOR_NOVO, "d": ATUADOR_DESCR, "i": at[0]})
                    log.info("lavadora_seo: atuador %s renomeado", at[0])
            # 2) modelos sem espaço em todas as peças de máquina de lavar
            rows = (await conn.execute(text("""
                SELECT p.id, p.description FROM products p
                  LEFT JOIN categories c ON c.id = p.category_id
                  LEFT JOIN categories c2 ON c2.id = p.category2_id
                 WHERE p.active AND p.description IS NOT NULL
                   AND (LOWER(COALESCE(c.name, '')) LIKE '%lav%' OR LOWER(COALESCE(c2.name, '')) LIKE '%lav%')"""))).all()
            n = 0
            for pid, descr in rows:
                novas = _formas_juntas(descr)
                if novas:
                    await conn.execute(text("UPDATE products SET description = :d WHERE id = :i"),
                                       {"d": descr.rstrip() + "\nTambém escrito: " + ", ".join(novas) + ".", "i": pid})
                    n += 1
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA})
            log.info("lavadora_seo: %s descrições com modelos juntos", n)
    except Exception:
        log.exception("lavadora_seo falhou")


# ── Armador de freio (dez/2026): mesmo tratamento do atuador ──
MARCA_ARMADOR = "lavadora_seo_armador_2026_12"
ARMADOR_ANTIGO = "armador de freio"
ARMADOR_NOVO = "Armador de Freio Lavadora Brastemp Consul W10809281 Compatível"
ARMADOR_DESCR = """Armador de freio compatível com lavadoras Brastemp e Consul (código W10809281). Amortece o sistema de freio da máquina.

Cesto não para quando abre a tampa, faz barulho ao centrifugar ou o freio não segura? Pode ser o armador de freio — costuma ser trocado junto com o atuador de freio e o acoplamento (came).

Também procurado como: armador do freio, mola armador freio Brastemp, armador freio Consul.

Não tem certeza se serve na sua máquina? Mande o modelo (etiqueta atrás da lavadora) no WhatsApp que confirmamos antes de você comprar."""


async def armador_seo_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA_ARMADOR})).scalar():
                return
            await conn.execute(text("""CREATE TABLE IF NOT EXISTS product_slug_history (
                slug TEXT PRIMARY KEY, product_id INT NOT NULL, seen_at TIMESTAMPTZ DEFAULT NOW())"""))
            ar = (await conn.execute(text("SELECT id, name FROM products WHERE LOWER(TRIM(name)) = :n"),
                                     {"n": ARMADOR_ANTIGO})).first()
            if ar:
                nomes = {slugify(r[0]) for r in (await conn.execute(text("SELECT name FROM products WHERE id <> :i"), {"i": ar[0]})).all()}
                if slugify(ARMADOR_NOVO) not in nomes:
                    await conn.execute(text("""INSERT INTO product_slug_history (slug, product_id) VALUES (:s, :i)
                        ON CONFLICT (slug) DO UPDATE SET product_id = EXCLUDED.product_id, seen_at = NOW()"""),
                        {"s": slugify(ar[1]), "i": ar[0]})
                    await conn.execute(text("UPDATE products SET name = :n, description = :d WHERE id = :i"),
                                       {"n": ARMADOR_NOVO, "d": ARMADOR_DESCR, "i": ar[0]})
                    log.info("lavadora_seo: armador %s renomeado", ar[0])
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA_ARMADOR})
    except Exception:
        log.exception("armador_seo falhou")
