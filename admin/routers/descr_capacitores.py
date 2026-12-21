"""Uma vez (dez/2026): nas descrições dos capacitores DUPLOS, a frase gerada antigamente dizendo que servem em
geladeira/freezer/câmara fria (errado: duplo é de ar-condicionado split) vira uma frase certa:
"a parte maior (XµF) é do compressor e a menor (YµF) do motor ventilador da condensadora".
Só troca as frases que falam disso; o resto da descrição fica como está."""
import logging
import re

from sqlalchemy import text

from dependencies import engine

log = logging.getLogger(__name__)

MARCA = "capacitores_desc_split_2026_12"

_ERRADO = re.compile(r"geladeira|freezer|refrigerador|c[aâ]mara", re.I)
_UF = re.compile(r"duplo\s+(\d+(?:,\d+)?)\+(\d+(?:,\d+)?)uf", re.I)


def frase_certa(nome: str) -> str | None:
    m = _UF.search(nome or "")
    if not m:
        return None
    return (f"Capacitor duplo de ar-condicionado split: a parte maior ({m.group(1)}µF) é do compressor "
            f"e a menor ({m.group(2)}µF) do motor ventilador da condensadora.")


_FRASE_ERRADA = re.compile(r"[^.!?\n]*(?:geladeira|freezer|refrigerador|c[aâ]mara)[^.!?\n]*[.!?]?", re.I)


def corrigir(nome: str, desc: str) -> str:
    """Troca a 1ª frase errada pela certa e apaga as outras erradas; quebras de linha e o resto ficam iguais."""
    certa = frase_certa(nome)
    if not certa or not desc or not _FRASE_ERRADA.search(desc):
        return desc
    usada = [certa in desc]

    def _troca(m):
        if usada[0]:
            return ""
        usada[0] = True
        lead = re.match(r"\s*", m.group(0)).group(0)
        return lead + certa

    nova = _FRASE_ERRADA.sub(_troca, desc)
    nova = re.sub(r"[ \t]{2,}", " ", nova)          # espaço duplo que sobrou
    nova = re.sub(r"[ \t]+\n", "\n", nova).strip()
    return nova


async def descr_capacitores_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA})).scalar():
                return
            rows = (await conn.execute(text(
                "SELECT id, name, COALESCE(description,'') FROM products WHERE name ILIKE 'capacitor duplo%'"))).all()
            feitos = 0
            for pid, nome, desc in rows:
                nova = corrigir(nome, desc)
                if nova != desc:
                    await conn.execute(text("UPDATE products SET description=:d WHERE id=:i"), {"d": nova, "i": pid})
                    feitos += 1
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA})
            log.info("capacitores duplos: %s descrições corrigidas (geladeira -> split)", feitos)
    except Exception:
        log.exception("descr_capacitores falhou")
