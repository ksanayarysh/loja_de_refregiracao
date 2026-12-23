"""Cria uma vez os kits novos de dez/2026 (sem desconto; ativos na loja, fora do site até a Ksenia revisar).

Cada item confere o nome do produto (palavra-chave) antes de inserir: se o id não bater, o kit é pulado.
"""
import logging
from sqlalchemy import text

from dependencies import engine

log = logging.getLogger(__name__)
MARCA = "kits_novos_2026_12"

# (nome, preço fixo ou None = soma sem desconto, descrição, [(product_id, qtd, palavra no nome)])
KITS = [
    ("Kit Partida Compressor Geladeira — Relé PTC + Protetor Térmico PTC", 18,
     "Relé PTC e protetor térmico para a partida do compressor de geladeira e freezer.",
     [(12, 1, "rele ptc"), (11, 1, "protetor termico ptc")]),
    ("Kit Degelo Geladeira Brastemp — Sensor 2,7K + Fusível Térmico", None,
     "Sensor de temperatura 2,7K W10531315 e fusível térmico do degelo para geladeiras Brastemp/Consul frost free.",
     [(363, 1, "2,7k"), (379, 1, "fus")]),
    ("Kit Manutenção Geladeira — Filtro com Rabicho + Válvula Schrader + Solda", None,
     "Para troca de filtro e recarga de gás em geladeira: filtro secador com rabicho, válvula schrader e 2 varetas de solda foscoper.",
     [(10, 1, "filtro com rabicho"), (4, 1, "schrader"), (16, 2, "foscoper")]),
    ("Kit Limpeza Ar-Condicionado — Zennith 1L + Pulverizador + Pente de Aletas", None,
     "Limpeza da condensadora e evaporadora: limpador Zennith 1 litro, pulverizador de pressão 1,5 L e pente de aletas.",
     [(25, 1, "zennith"), (391, 1, "pulverizador"), (163, 1, "pente de aletas")]),
    ("Kit Higienização Ar-Condicionado Split — Bolsa Coletora + Zennith + Pulverizador", None,
     "Higienização completa do split sem sujar a parede: bolsa coletora com mangueira, limpador Zennith 1 litro e pulverizador 1,5 L.",
     [(390, 1, "bolsa coletora"), (25, 1, "zennith"), (391, 1, "pulverizador")]),
]


def _sem_acento(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


async def kits_novos_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA})).scalar():
                return
            if not (await conn.execute(text("SELECT to_regclass('public.kit_items')"))).scalar():
                return  # tabelas de kit ainda não existem (criadas ao abrir /kits na admin): tenta no próximo deploy
            nomes = {r[0]: _sem_acento(r[1]) for r in (await conn.execute(text("SELECT id, name FROM products"))).all()}
            existentes = {_sem_acento(r[0]) for r in (await conn.execute(text("SELECT name FROM kits"))).all()}
            criados = 0
            for nome, fixo, descr, itens in KITS:
                if _sem_acento(nome) in existentes:
                    continue
                if not all(palavra in nomes.get(pid, "") for pid, _, palavra in itens):
                    log.warning("kits_novos: pulei %s (produto não confere)", nome)
                    continue
                kid = (await conn.execute(text(
                    "INSERT INTO kits (name, discount_percent, fixed_price, active, show_on_site, car_only, description) "
                    "VALUES (:n, 0, :f, TRUE, FALSE, FALSE, :d) RETURNING id"), {"n": nome, "f": fixo, "d": descr})).scalar()
                for pid, q, _ in itens:
                    await conn.execute(text("INSERT INTO kit_items (kit_id, product_id, qty, is_gift) VALUES (:k, :p, :q, FALSE)"),
                                       {"k": kid, "p": pid, "q": q})
                criados += 1
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA})
            log.info("kits_novos: %s kits criados", criados)
    except Exception:
        log.exception("kits_novos falhou")


# ── Kit lavadora (dez/2026): procura os produtos pelo nome (o atuador pode estar com o nome novo ou o antigo) ──
MARCA_LAVADORA = "kit_lavadora_2026_12"
KIT_LAVADORA = ("Kit Conserto Centrifugação Lavadora Brastemp Consul — Atuador de Freio + Acoplamento + Armador de Freio",
                "Para máquina Brastemp ou Consul que não centrifuga: atuador de freio 127V, acoplamento de centrifugação (came) "
                "e armador de freio — as peças que costumam ser trocadas juntas.",
                [("atuador de freio", 1), ("acoplamento centrifuga", 1), ("armador de freio", 1)])


async def kit_lavadora_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA_LAVADORA})).scalar():
                return
            if not (await conn.execute(text("SELECT to_regclass('public.kit_items')"))).scalar():
                return  # tabelas de kit ainda não existem: tenta no próximo deploy
            nome, descr, itens = KIT_LAVADORA
            if (await conn.execute(text("SELECT 1 FROM kits WHERE LOWER(name) = LOWER(:n)"), {"n": nome})).scalar():
                await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA_LAVADORA})
                return
            produtos = [(r[0], _sem_acento(r[1])) for r in (await conn.execute(text(
                "SELECT id, name FROM products WHERE active ORDER BY id"))).all()]
            achados = []
            for palavra, q in itens:
                cands = [(i, n) for i, n in produtos if n.startswith(palavra)] or [(i, n) for i, n in produtos if palavra in n]
                cands.sort(key=lambda x: ("220" in x[1], "127" not in x[1]))   # 127V primeiro (loja não estoca só 220V)
                pid = cands[0][0] if cands else None
                if not pid:
                    log.warning("kit lavadora: produto «%s» não encontrado, kit não criado", palavra)
                    await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA_LAVADORA})
                    return
                achados.append((pid, q))
            kid = (await conn.execute(text(
                "INSERT INTO kits (name, discount_percent, fixed_price, active, show_on_site, car_only, description) "
                "VALUES (:n, 0, NULL, TRUE, FALSE, FALSE, :d) RETURNING id"), {"n": nome, "d": descr})).scalar()
            for pid, q in achados:
                await conn.execute(text("INSERT INTO kit_items (kit_id, product_id, qty, is_gift) VALUES (:k, :p, :q, FALSE)"),
                                   {"k": kid, "p": pid, "q": q})
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA_LAVADORA})
            log.info("kit lavadora criado: %s", kid)
    except Exception:
        log.exception("kit lavadora falhou")
