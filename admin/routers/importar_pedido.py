"""Compras → 📋 Importar pedido: cola o texto do carrinho/pedido do site do fornecedor
(Eletrofrigor, Refritron, Cata Vento, Dufrio, ML…) e o admin lança tudo em «Pedidos».

1) /shopping-list/importar        — formulário: fornecedor, previsão e o texto colado
2) POST /shopping-list/importar   — lê o texto: itens (nome, qtd, valor), subtotal, desconto, frete, total;
                                     procura cada item no cadastro; mostra a conferência
3) POST /shopping-list/importar/lancar — cadastra os novos (INATIVOS: foto e ativar depois) e lança os pedidos

Custo unitário = valor do item × (total pago / subtotal): desconto do Pix e frete entram proporcionalmente.
Lançar duas vezes o mesmo pedido não duplica (mesma nota + mesmo produto).
"""
import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth

router = APIRouter()

_MONEY = re.compile(r"R\$\s*-?\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}|\d+\.\d{2})")
_QTD_X = re.compile(r"^(.*?)\s*[×x]\s*(\d{1,4})\s*$", re.I)          # "Nome × 6"
_PARCELA = re.compile(r"^\(?\s*(\d{1,4})\s*[x×]\s*R\$\s*([\d.,]+)\s*\)?$", re.I)   # "(2x R$ 109,00)"
_QTD_LINHA = re.compile(r"^(?:qtd|quantidade|qtde)\.?\s*:?\s*(\d{1,4})\b", re.I)
_RESUMO = ("subtotal", "sub-total", "desconto", "frete", "envio", "entrega", "total", "cupom", "valor a pagar")


def _num(s: str) -> Decimal:
    s = s.strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return Decimal(s)


def _money(linha: str):
    m = _MONEY.findall(linha)
    return _num(m[-1]) if m else None


def _so_dinheiro(linha: str) -> bool:
    return bool(_MONEY.search(linha)) and not re.search(r"[A-Za-zÀ-ÿ]{3,}", _MONEY.sub("", linha))


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def ler_pedido(texto: str) -> dict:
    """Texto colado -> {itens: [{nome, qtd, valor}], subtotal, desconto, frete, total, avisos}."""
    linhas = [re.sub(r"\s+", " ", l.replace("\t", " ")).strip() for l in (texto or "").splitlines()]
    linhas = [l for l in linhas if l]
    itens, res = [], {"subtotal": None, "desconto": Decimal(0), "frete": Decimal(0), "total": None}
    nome_pend = None            # último nome visto, esperando o valor
    for i, l in enumerate(linhas):
        low = _norm(l)
        # ── resumo do pedido ─────────────────────────────────────────────
        chave = next((k for k in _RESUMO if low.startswith(k) or (k != "total" and k in low and _MONEY.search(l))), None)
        if chave and (_MONEY.search(l) or "gratis" in low or (i + 1 < len(linhas) and _so_dinheiro(linhas[i + 1]))):
            v = _money(l)
            if v is None and "gratis" not in low and i + 1 < len(linhas) and _so_dinheiro(linhas[i + 1]):
                v = _money(linhas[i + 1])
            if chave in ("subtotal", "sub-total"):
                res["subtotal"] = v
            elif chave in ("desconto", "cupom"):
                if v:
                    res["desconto"] += v
            elif chave in ("frete", "envio", "entrega"):
                res["frete"] = Decimal(0) if "gratis" in low and not v else (v or Decimal(0))
            elif chave in ("total", "valor a pagar") and v is not None:
                res["total"] = v
            nome_pend = None
            continue
        if res["subtotal"] is not None:
            continue                        # depois do resumo não há mais itens
        # ── "(2x R$ 109,00)" logo depois do valor: é a quantidade ──────────
        mp = _PARCELA.match(l)
        if mp and itens:
            q, unit = int(mp.group(1)), _num(mp.group(2))
            if abs(q * unit - itens[-1]["valor"]) <= Decimal("0.05"):
                itens[-1]["qtd"] = q
            continue
        mq = _QTD_LINHA.match(l)
        if mq and itens:
            itens[-1]["qtd"] = int(mq.group(1))
            continue
        # ── "Nome × 6  R$ 420,66" ───────────────────────────────────────
        sem_preco = _MONEY.sub("", l).strip(" -–\t")
        mx = _QTD_X.match(sem_preco)
        if mx and re.search(r"[A-Za-zÀ-ÿ]{3,}", mx.group(1)):
            v = _money(l)
            if v is None and i + 1 < len(linhas) and _so_dinheiro(linhas[i + 1]):
                v = _money(linhas[i + 1])
            if v is not None:
                itens.append({"nome": mx.group(1).strip(), "qtd": int(mx.group(2)), "valor": v})
                nome_pend = None
                continue
        # ── só o valor: o nome é a linha de texto anterior ───────────────
        if _so_dinheiro(l):
            if nome_pend:
                itens.append({"nome": nome_pend, "qtd": 1, "valor": _money(l)})
                nome_pend = None
            continue
        letras = len(re.findall(r"[A-Za-zÀ-ÿ]", l))
        if letras >= 6 and len(l) >= 10 and not l.startswith("("):
            nome_pend = l
    # soma e fator
    soma = sum((it["valor"] for it in itens), Decimal(0))
    sub = res["subtotal"] or soma
    pago = res["total"] if res["total"] is not None else sub - res["desconto"] + res["frete"]
    avisos = []
    if res["subtotal"] is not None and abs(soma - res["subtotal"]) > Decimal("0.05"):
        avisos.append(f"A soma dos itens (R$ {_br(soma)}) não bate com o subtotal (R$ {_br(res['subtotal'])}) — "
                      "confira se algum item ficou de fora.")
    if not itens:
        avisos.append("Não achei nenhum item. Cole o texto do carrinho/pedido inteiro (com os preços).")
    fator = (pago / sub) if sub else Decimal(1)
    for it in itens:
        it["custo"] = (it["valor"] / it["qtd"] * fator).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {"itens": itens, "soma": soma, "subtotal": sub, "desconto": res["desconto"], "frete": res["frete"],
            "total": pago, "fator": fator, "avisos": avisos}


def _br(v) -> str:
    return f"{Decimal(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ── procurar no cadastro ──────────────────────────────────────────────────
_STOP = {"de", "da", "do", "para", "com", "e", "a", "o", "em", "p", "x", "ar", "condicionado", "c", "un", "unidade",
         "original", "compativel", "novo", "kit", "peca", "pecas", "mfd", "uf", "vac", "v"}


def _codigos(s: str) -> set:
    """Códigos de peça (W10796691, GW42303048, 326052930), medidas de capacitor (cap:55+5) e gás (gas:r32).
    Números soltos de até 6 dígitos (7500, 10000 BTUs) não contam como código."""
    t = _norm(s)
    cods = {c for c in re.findall(r"\b[a-z]*\d[a-z0-9]{3,}\b", t)
            if sum(ch.isdigit() for ch in c) >= 4 and (re.search(r"[a-z]", c) or len(c) >= 7)
            and not re.fullmatch(r"\d+(btus?|w|v|vac|mm|cm|kg|g|ml|hz)", c)}
    for a, b in re.findall(r"(?<![\d.,])(\d{1,3}(?:[.,]\d)?)\s*\+\s*(\d{1,2}(?:[.,]\d)?)(?![\d])", t):
        cods.add("cap:" + a.replace(".", ",") + "+" + b.replace(".", ","))
    for g in re.findall(r"\br\s?-?(22|32|134|404|407|410|290|600)a?\b", t):
        cods.add("gas:r" + g)
    return cods
def _palavras(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", _norm(s)) if w not in _STOP and len(w) > 1}


def _tensao(s: str):
    m = re.search(r"\b(127|110|220|380|440)\s*v", _norm(s))
    return m.group(1) if m else None


def _peso(s: str):
    """Peso em gramas (650g, 13,6kg) — gás de lata/botija de tamanho diferente é outro produto."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(kg|g)\b", _norm(s))
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return round(v * 1000 if m.group(2) == "kg" else v)


# tipo de peça: a 1ª palavra "de tipo" do nome. Válvula ≠ gás, mangueira ≠ gás, mesmo com "R134a" no nome.
_TIPOS = {
    "valvula": "valvula", "registro": "valvula", "gas": "gas", "fluido": "gas", "botija": "gas", "cilindro": "gas",
    "mangueira": "mangueira", "manguiera": "mangueira", "manifold": "manifold", "adaptador": "adaptador",
    "engate": "adaptador", "capacitor": "capacitor", "compressor": "compressor", "rele": "rele", "protetor": "protetor",
    "turbina": "turbina", "helice": "helice", "motor": "motor", "sensor": "sensor", "rede": "sensor",
    "termostato": "termostato", "placa": "placa", "filtro": "filtro", "tubo": "tubo", "maçarico": "macarico",
    "macarico": "macarico", "fusivel": "fusivel", "chave": "chave", "controle": "controle", "dreno": "dreno",
    "resistencia": "resistencia", "timer": "timer", "kit": None, "jogo": None,
}


def _tipo(s: str):
    for w in re.findall(r"[a-z]+", _norm(s))[:4]:
        if w in _TIPOS and _TIPOS[w]:
            return _TIPOS[w]
    return None


def candidatos(nome: str, produtos: list, n: int = 6) -> list:
    cod, pal, ten, peso = _codigos(nome), _palavras(nome), _tensao(nome), _peso(nome)
    tipo = _tipo(nome)
    out = []
    for p in produtos:
        pc, pp = p["_cod"], p["_pal"]
        comuns = cod & pc
        # gás igual ajuda a ordenar, mas sozinho não basta (manifold/mangueira "R410" não é gás R410)
        s = 10 * sum(1 for c in comuns if not c.startswith("gas:")) + (1.5 if any(c.startswith("gas:") for c in comuns) else 0)
        if peso and p["_peso"] and peso != p["_peso"]:
            s -= 4
        if tipo and p["_tipo"] and tipo != p["_tipo"]:     # válvula x gás, mangueira x gás…
            s -= 4
        if pal and pp:
            s += 4 * len(pal & pp) / len(pal | pp)
        # capacitor com medida diferente / gás diferente = outro produto
        for pre in ("cap:", "gas:"):
            if any(c.startswith(pre) for c in cod) and any(c.startswith(pre) for c in pc) \
                    and not any(c.startswith(pre) for c in comuns):
                s -= 8
        if ten and p["_ten"] and ten != p["_ten"]:
            s -= 3
        if not p["active"]:
            s -= 0.5
        if s > 0.6:
            out.append((s, p))
    out.sort(key=lambda t: -t[0])
    return out[:n]


def _venda_sugerida(custo: Decimal) -> Decimal:
    """~45% sobre o custo, terminando em ,90."""
    v = (custo * Decimal("1.45")).quantize(Decimal("1"), ROUND_HALF_UP)
    return max(Decimal("1.90"), v - Decimal("0.10"))


async def _produtos(conn) -> list:
    rows = (await conn.execute(text("""
        SELECT p.id, p.name, p.active, p.unit, p.category_id, p.sale_price, p.cost_price,
               COALESCE((SELECT SUM(qty) FROM stock_movements WHERE product_id = p.id), 0)::float AS estoque
          FROM products p ORDER BY p.active DESC, p.name"""))).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["_cod"], d["_pal"], d["_ten"], d["_peso"] = (_codigos(d["name"]), _palavras(d["name"]),
                                                       _tensao(d["name"]), _peso(d["name"]))
        d["_tipo"] = _tipo(d["name"])
        out.append(d)
    return out


async def _fornecedores(conn) -> list:
    try:
        return [r[0] for r in (await conn.execute(text(
            "SELECT fornecedor FROM shopping_list WHERE fornecedor IS NOT NULL "
            "GROUP BY fornecedor ORDER BY MAX(pedido_em) DESC NULLS LAST LIMIT 20"))).all()]
    except Exception:
        return []


@router.get("/shopping-list/importar", response_class=HTMLResponse)
async def importar_form(request: Request, _=Depends(basic_auth)):
    async with engine.connect() as conn:
        forn = await _fornecedores(conn)
    return templates.TemplateResponse("importar_pedido.html", {
        "request": request, "etapa": "colar", "fornecedores": forn, "texto": "", "fornecedor": "",
        "previsao": (date.today() + timedelta(days=3)).isoformat(), "pedido_em": date.today().isoformat()})


@router.post("/shopping-list/importar", response_class=HTMLResponse)
async def importar_ler(request: Request, _=Depends(basic_auth)):
    form = await request.form()
    texto = form.get("texto") or ""
    fornecedor = (form.get("fornecedor") or "").strip()
    previsao = form.get("previsao") or ""
    pedido_em = form.get("pedido_em") or date.today().isoformat()
    ped = ler_pedido(texto)
    async with engine.connect() as conn:
        produtos = await _produtos(conn)
        cats = [dict(r) for r in (await conn.execute(text("SELECT id, name FROM categories ORDER BY name"))).mappings().all()]
        forn = await _fornecedores(conn)
    linhas = []
    for it in ped["itens"]:
        cands = candidatos(it["nome"], produtos)
        melhor = cands[0] if cands else None
        auto = bool(melhor and melhor[0] >= 2.6)   # código igual, ou nome bem parecido
        linhas.append({**it, "cands": [p for _, p in cands], "escolhido": melhor[1]["id"] if auto else "novo",
                       "cat": (melhor[1]["category_id"] if melhor else None), "unit": (melhor[1]["unit"] if melhor else "un"),
                       "venda": _venda_sugerida(it["custo"])})
    try:
        d = date.fromisoformat(pedido_em)
    except ValueError:
        d = date.today()
    nota = f"{fornecedor or 'Pedido'} {d:%d/%m}"
    return templates.TemplateResponse("importar_pedido.html", {
        "request": request, "etapa": "conferir", "ped": ped, "linhas": linhas, "cats": cats, "br": _br,
        "todos": [{"id": p["id"], "name": p["name"], "active": p["active"]} for p in produtos],
        "fornecedores": forn, "fornecedor": fornecedor, "previsao": previsao, "pedido_em": pedido_em,
        "nota": nota, "texto": texto})


@router.post("/shopping-list/importar/lancar")
async def importar_lancar(request: Request, _=Depends(basic_auth)):
    form = await request.form()
    fornecedor = (form.get("fornecedor") or "").strip() or None
    nota = (form.get("nota") or "").strip() or (fornecedor or "Pedido")
    try:
        previsao = date.fromisoformat(form.get("previsao")) if form.get("previsao") else None
    except ValueError:
        previsao = None
    try:
        pedido_em = date.fromisoformat(form.get("pedido_em")) if form.get("pedido_em") else date.today()
    except ValueError:
        pedido_em = date.today()
    n = int(form.get("n") or 0)
    lancados, novos, pulados = 0, 0, 0
    from routers.stock import _ensure_shopping_list_table, _dec
    async with engine.begin() as conn:
        await _ensure_shopping_list_table(conn)
        for i in range(n):
            if form.get(f"usar_{i}") != "1":
                continue
            qtd = _dec(form.get(f"qtd_{i}"), Decimal(1))
            custo = _dec(form.get(f"custo_{i}"))
            esc = (form.get(f"prod_{i}") or "").strip()
            obs = (form.get(f"orig_{i}") or "").strip()
            if esc == "outro":
                m = re.match(r"\s*#?(\d+)", form.get(f"outro_{i}") or "")
                esc = m.group(1) if m else ""
            if esc == "novo":
                nome = (form.get(f"novo_nome_{i}") or obs).strip()
                cat = form.get(f"cat_{i}")
                cat = int(cat) if cat and cat.isdigit() else None
                venda = _dec(form.get(f"venda_{i}"), Decimal(0))
                unit = (form.get(f"unit_{i}") or "un").strip() or "un"
                r = (await conn.execute(text("SELECT id FROM products WHERE lower(trim(name)) = lower(trim(:n))"),
                                        {"n": nome})).first()
                if r:
                    pid = r[0]
                else:
                    pid = (await conn.execute(text("""
                        INSERT INTO products (name, category_id, unit, sale_price, cost_price, min_stock, active)
                        VALUES (:n, :c, :u, :v, :k, 0, FALSE) RETURNING id"""),
                        {"n": nome, "c": cat, "u": unit, "v": venda, "k": custo})).scalar()
                    novos += 1
            elif esc.lstrip("#").isdigit():
                pid = int(esc.lstrip("#"))
                if not (await conn.execute(text("SELECT 1 FROM products WHERE id = :i"), {"i": pid})).first():
                    pulados += 1
                    continue
            else:
                pulados += 1
                continue
            nota_it = f"{nota} — {obs}"[:500]
            ja = (await conn.execute(text("SELECT id FROM shopping_list WHERE product_id = :p AND note LIKE :n"),
                                     {"p": pid, "n": nota + " —%"})).first()
            if ja:
                await conn.execute(text("UPDATE shopping_list SET unit_cost = COALESCE(:c, unit_cost) WHERE id = :id AND status = 'pedido'"),
                                   {"c": custo, "id": ja[0]})
                pulados += 1
                continue
            await conn.execute(text("""
                INSERT INTO shopping_list (product_id, qty_needed, note, status, fornecedor, pedido_em, previsao, unit_cost)
                VALUES (:p, :q, :n, 'pedido', :f, :pe, :pv, :c)"""),
                {"p": pid, "q": qtd, "n": nota_it, "f": fornecedor, "pe": pedido_em, "pv": previsao, "c": custo})
            # estava em «a pedir»: sai de lá
            await conn.execute(text("DELETE FROM shopping_list WHERE product_id = :p AND status = 'pedir'"), {"p": pid})
            lancados += 1
    msg = f"{lancados} item(s) lançado(s) em Pedidos"
    if novos:
        msg += f" · {novos} produto(s) novo(s) cadastrado(s) INATIVO(S) — falta foto e ativar"
    if pulados:
        msg += f" · {pulados} pulado(s) (já lançados ou sem produto)"
    return RedirectResponse(f"/shopping-list?aba=pedidos&msg={msg}", status_code=303)
