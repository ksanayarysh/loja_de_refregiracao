"""'Quem comprou também levou': pares de produtos que saem juntos na mesma venda.

A tabela sales não tem número de cupom: uma venda do PDV grava cada item na mesma hora, então itens do mesmo dia,
mesma forma de pagamento e lançados com até 90 s de diferença contam como uma compra só. Pedidos do site entram
do mesmo jeito (viram vendas na baixa). Recalcula a cada 6 h; erro de banco nunca derruba a página do produto."""
import asyncio
import logging
import time

from sqlalchemy import text

log = logging.getLogger(__name__)

_TTL = 6 * 3600
_cache = {"ts": 0.0, "mapa": {}}
_lock = asyncio.Lock()

_SQL = text("""
WITH s AS (
    SELECT product_id, sold_at, payment_type, created_at,
           lag(created_at) OVER (PARTITION BY sold_at, payment_type ORDER BY created_at) AS prev
      FROM sales
     WHERE devolucao_de IS NULL AND qty > 0 AND sold_at >= CURRENT_DATE - 365
), g AS (
    SELECT *, sum(CASE WHEN prev IS NULL OR created_at - prev > interval '90 seconds' THEN 1 ELSE 0 END)
              OVER (PARTITION BY sold_at, payment_type ORDER BY created_at) AS grp
      FROM s
), c AS (
    SELECT array_agg(DISTINCT product_id) AS ps
      FROM g GROUP BY sold_at, payment_type, grp
    HAVING count(DISTINCT product_id) BETWEEN 2 AND 15
)
SELECT a, b, count(*) AS n
  FROM c, unnest(ps) a, unnest(ps) b
 WHERE a <> b
 GROUP BY a, b
HAVING count(*) >= 2
 ORDER BY a, n DESC
""")


async def mapa_compre_junto(engine) -> dict:
    """{product_id: [ids que mais saem junto, do mais frequente]} (até 8 por produto)."""
    if time.time() - _cache["ts"] < _TTL:
        return _cache["mapa"]
    async with _lock:
        if time.time() - _cache["ts"] < _TTL:
            return _cache["mapa"]
        mapa = {}
        try:
            async with engine.connect() as conn:
                for a, b, _n in (await conn.execute(_SQL)).all():
                    lst = mapa.setdefault(int(a), [])
                    if len(lst) < 8:
                        lst.append(int(b))
        except Exception:
            log.exception("compre junto: falha ao calcular")
            mapa = _cache["mapa"]          # mantém o último bom
        _cache.update(ts=time.time(), mapa=mapa)
        return mapa


# ── Regras manuais: completam o bloco quando o produto tem poucas vendas juntas ──
# (padrão no nome do produto, [padrões dos sugeridos em ordem]); "cat:x" = categoria
import re as _re
import unicodedata as _ud


def _norm(s: str) -> str:
    s = _ud.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


_R134 = r"gas refrigerante r134 \(por kg\)"
_SOLDA = "cat:soldas"
_LIMPA = r"zennith|gpclear|fluido de limpeza|air shield|espuma de limpeza"
REGRAS = [
    (r"capacitor de partida", [r"rele embraco", r"protetor termico embraco", r"terminal bandeira"]),
    (r"capacitor (ventilador|multiplicador)", [r"terminal bandeira", r"fita isolante", r"caneta detectora"]),
    (r"capacitor maquina de lavar", [r"terminal bandeira", r"fita isolante", r"multimetro"]),
    (r"capacitor", [r"protetor termico split", r"contator", r"terminal bandeira", r"fita isolante"]),
    (r"compressor embraco|kit compressor", [r"filtro com rabicho", _R134, _SOLDA, r"rele (embraco|ptc)"]),
    (r"rele (embraco|ptc|klixon)", [r"protetor termico (embraco|ptc)", r"capacitor de partida", r"filtro com rabicho", _R134]),
    (r"protetor termico (embraco|ptc)", [r"rele (embraco|ptc)", r"capacitor de partida", r"filtro com rabicho"]),
    (r"gas mapp", [r"macarico", _SOLDA, r"manta anti chama", r"defletor de chamas"]),
    (r"macarico", [r"gas mapp", _SOLDA, r"manta anti chama", r"defletor de chamas"]),
    (r"gas refrigerante|botija", [r"filtro com rabicho", _SOLDA, r"valvula perfuradora|nucleo para valvula", r"mangueira para manifold|manifold"]),
    (r"filtro (com|sem) rabicho|filtro faustao", [_R134, _SOLDA, r"capilar", r"nucleo para valvula"]),
    (r"capilar", [r"filtro com rabicho", _SOLDA, _R134]),
    (r"cat:soldas", [r"gas mapp", r"macarico", r"filtro com rabicho"]),
    (r"tubo esponjoso", [r"cat:tubo de cobre", r"fita pvc", r"fita elastometrica", r"cabo pp"]),
    (r"cat:tubo de cobre|tubo de cobre", [r"tubo esponjoso", r"fita pvc", r"cabo pp", r"suporte .*(split|evaporadora)"]),
    (r"suporte .*(split|evaporadora)", [r"bucha .*parafuso|parafusos .*buchas", r"kit amortecedor", r"cat:tubo de cobre", r"cabo pp"]),
    (r"cabo pp", [r"cat:tubo de cobre", r"tubo esponjoso", r"fita pvc", r"terminal bandeira"]),
    (r"porca flange", [r"flangeador", r"cortador de tubo", r"cat:tubo de cobre"]),
    (r"flangeador|cortador de tubo|alargador|curvador", [r"porca flange", r"lamina para cortador", r"cortador de tubo|flangeador", r"alargador"]),
    (r"manifold", [r"mangueira para manifold|manguiera para manifold", r"adaptador r22-r410", r"oleo .*bomba de vacuo", r"gas refrigerante r410 \(por kg\)"]),
    (r"extrator de nucleos|nucleo para valvula|valvula perfuradora", [r"nucleo para valvula|extrator de nucleos", r"filtro com rabicho", _R134]),
    (r"pulverizador|bolsa (coletora|para limpeza|.*evaporadora)|kit higienizador", [_LIMPA, r"pulverizador", r"bolsa (coletora|para limpeza)", r"pente de aletas"]),
    (_LIMPA + r"|limpeza de ar", [r"pulverizador", r"bolsa (coletora|para limpeza)", r"pente de aletas", _LIMPA]),
    (r"rede sensora|fusivel termico|sensor bimetal|sensor de (temperatura|degelo) .*(geladeira|refrigerador)|sensor de degelo 10k geladeira",
     [r"fusivel termico", r"rede sensora|sensor bimetal", r"resistencia evoporador|resistencia evaporador", r"timer degelo|timer de degelo"]),
    (r"timer (de )?degelo|resistencia evoporador|termostato geladeira", [r"sensor bimetal|rede sensora", r"fusivel termico", r"timer (de )?degelo|resistencia evoporador"]),
    (r"sensor .*(ar.?condicionado|split|york)", [r"sensor .*(ar.?condicionado|split)", r"terminal bandeira", r"multimetro"]),
]
_MARCAS = ("brastemp", "consul", "electrolux", "eletrolux", "samsung", "springer", "elgin", "lg", "york", "midea", "embraco")


# peça de geladeira/lavadora de outra marca não serve (Brastemp e Consul são da mesma família)
_FAMILIA = {"brastemp": "w", "consul": "w", "electrolux": "e", "eletrolux": "e", "samsung": "s", "lg": "l"}


def _marca_outra(marcas: set, nome_cand: str) -> bool:
    minhas = {_FAMILIA[m] for m in marcas if m in _FAMILIA}
    dele = {f for m, f in _FAMILIA.items() if _re.search(r"\b" + m + r"\b", nome_cand)}
    return bool(minhas and dele and not (minhas & dele))


def _casa(padrao: str, nome: str, cat: str) -> bool:
    if padrao.startswith("cat:"):
        return cat == padrao[4:]
    return _re.search(padrao, nome) is not None


def sugestoes_regra(produto: dict, rows: list, excluir: set, limite: int) -> list:
    """Ids sugeridos pelas regras, preferindo a mesma medida (1/4, 3/8…), marca e voltagem do produto."""
    nome, cat = _norm(produto.get("name")), _norm(produto.get("category_name"))
    alvos = next((t for p, t in REGRAS if _casa(p, nome, cat)), None)
    if not alvos:
        return []
    medidas = set(_re.findall(r"\b\d+/\d+\b", nome))
    marcas = {m for m in _MARCAS if m in nome}
    volts = set(_re.findall(r"\b(110|127|220)v?\b", nome))
    disp = [r for r in rows if r.get("price") and float(r.get("current_stock") or 0) > 0]
    out, usados = [], set(excluir) | {produto.get("id")}
    for alvo in alvos:
        cands = [r for r in disp if r["id"] not in usados and _casa(alvo, _norm(r["name"]), _norm(r.get("category_name")))
                 and not _marca_outra(marcas, _norm(r["name"]))]
        if not cands:
            continue
        def nota(r):
            n = _norm(r["name"])
            return (sum(m in n for m in medidas) * 3 + sum(m in n for m in marcas) * 2
                    + sum(v in n for v in volts) - sum(1 for v in ("110", "127", "220") if v in n and volts and v not in volts) * 2)
        melhor = max(cands, key=nota)  # max mantém o primeiro em empate
        out.append(melhor["id"])
        usados.add(melhor["id"])
        if len(out) >= limite:
            break
    return out
