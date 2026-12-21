"""Uma vez (dez/2026): acrescenta na descrição dos capacitores o código original Springer/Midea/Carrier que eles
substituem e a lista de modelos de condensadora — assim quem busca no Google "capacitor 38KCX12S5" acha a loja.
Listas tiradas de lojas de peças autorizadas (códigos 0570xxxx). Não mexe no nome (o feed/Merchant continua igual).
Só acrescenta se o código ainda não estiver na descrição."""
import logging

from sqlalchemy import text

from dependencies import engine

log = logging.getLogger(__name__)

MARCA = "capacitores_modelos_2026_12"

_RODAPE = "\nNão achou o seu modelo? Mande o modelo da condensadora (unidade externa) ou uma foto do capacitor no WhatsApp que confirmamos."

# id -> (código original, faixa, modelos de condensadora)
MODELOS = {
    52: ("05706079", "9.000 BTUs",
         "38KCE09S5, 38KQE09S5, 38KCF09S5, 38KQF09S5, 38KCG09A5, 38KCG09M5, 38KCG09S5, 38KCG09Y5, 38KCH09C5, "
         "38KCJ09M5, 38KCL09C5, 38KCN09M5, 38KQG09F5, 38KCB009515MS, 38KQB009515MS, 38KQC009515MS"),
    48: ("05706080", "9.000 e 12.000 BTUs",
         "38KCG12A5, 38KCG12F5, 38KCG12M5, 38KCG12S5, 38KCG12Y5, 38KQG12A5, 38KQG12F5, 38KQG12M5, 38KQG12S5, "
         "38KQG12Y5, 38KCX09S5, 38KCX12F5, 38KQX12F5, 38KCW09A5, 38KCW09F5, 38KCY12F5, 38KCY12S5, "
         "38KCA012515MC, 38KCB012515MS, 38KQA012515MC, 38KQB012515MS, 38KQC012515MS"),
    226: ("05706085", "12.000 BTUs",
          "38KCE12S5, 38KQE12S5, 38KCF12S5, 38KQF12S5, 38KCH12C5, 38KQH12C5, 38KCJ12M5, 38KQJ12M5, 38KCK12S5, "
          "38KQK12S5, 38KCL12C5, 38KQL12C5, 38KCM12C5, 38KCN12M5, 38KQN12M5, 38KCO12S5, 38KQO12S5, 38KCV12M5, "
          "38KQV12M5, 38KCW12F5, 38KCW12A5, 38KCX12S5, 38KQX12S5"),
    232: ("05706086", "18.000 BTUs",
          "38KCE18S5, 38KQE18S5, 38KCF18S5, 38KQF18S5, 38KCH18C5, 38KQH18C5, 38KCG18M5, 38KQG18M5, 38KCJ18M5, "
          "38KQJ18M5, 38KCK18S5, 38KCL18C5, 38KCN18M5, 38KQN18M5, 38KQO18S5, 38KCW18A5"),
    233: ("05706081T", "18.000 a 22.000 BTUs (Midea)",
          "38KQH22C5, 38TFCA22A5, 38TFCA22D5, 38TFCA22F5, 38TFCA22T5, 38TFCA22X5"),
    238: ("05706087", "22.000 e 24.000 BTUs",
          "38KCF22S5, 38KQF22S5, 38KCH22C5, 38KQH22C5, 38KCL22C5, 38KQL22C5, 38KCM22C5, 38KCN22M5, 38KQN22M5, "
          "38KCO22S5, 38KQO22S5, 38KCR22M5, 38KCR24M5, 38KCS24M5, 38KQG24M5, 38KQJ24M5, 38KCP30C5, 38KQP30C5, "
          "38KCV30M5, 38KQV30M5, 38KCX30S5, 38KCK030515MC"),
    47: ("05706088", "30.000 BTUs",
         "38KCH30C5, 38KQH30C5, 38KCJ30M5, 38KQJ30M5, 38KCN30M5, 38KCS30M5, 38KCA030515MC, 38KQA030515MC"),
}
MODELOS[54] = MODELOS[226]   # 35+2,5uf Hulter alumínio: mesmo código


def _bloco(cod: str, faixa: str, modelos: str) -> str:
    return (f"\n\nSubstitui o capacitor original código {cod} dos ar-condicionados Springer, Midea, Carrier e Comfee "
            f"({faixa}).\nModelos de condensadora: {modelos}.{_RODAPE}")


# capacitor do motor ventilador: não lista condensadora (depende do motor), só os motores que pedem 2,5uF
VENTILADOR = {
    35: "\n\nUsado no motor ventilador da condensadora que pede capacitor de 2,5µF, por exemplo os motores "
        "Springer/Midea/Carrier 25906103 (7.000 a 12.000 BTUs) e 25906088 (18.000 a 30.000 BTUs)." + _RODAPE,
}


# texto antigo (gerado) dizia que serve em geladeira/freezer: capacitor duplo é de ar-condicionado split
CORRIGIR = {
    226: (" Compatível com diversos modelos de geladeiras, freezers e unidades de ar-condicionado, é a solução perfeita para quem procura confiabilidade e durabilidade.",
          " Capacitor duplo de ar-condicionado split: a parte maior (35µF) é do compressor e a menor (2,5µF) do motor ventilador da condensadora."),
    48: (" Este capacitor oferece compatibilidade com diversos modelos de refrigeradores, freezers e unidades de climatização, proporcionando melhor desempenho e maior durabilidade do equipamento.",
         " Capacitor duplo de ar-condicionado split: a parte maior (30µF) é do compressor e a menor (2,5µF) do motor ventilador da condensadora."),
    238: (" Compatível com diversos modelos de geladeiras, freezers e unidades de ar condicionado, o capacitor oferece maior durabilidade e eficiência energética.",
          " Capacitor duplo de ar-condicionado split: a parte maior (55µF) é do compressor e a menor (2,5µF) do motor ventilador da condensadora."),
}


async def modelos_capacitores_uma_vez():
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY, done_at TIMESTAMPTZ DEFAULT NOW())"))
            if (await conn.execute(text("SELECT 1 FROM app_migrations WHERE name=:n"), {"n": MARCA})).scalar():
                return
            feitos = 0
            textos = {pid: _bloco(*v) for pid, v in MODELOS.items()}
            textos.update(VENTILADOR)
            for pid, extra in textos.items():
                row = (await conn.execute(text("SELECT name, COALESCE(description,'') FROM products WHERE id=:i"), {"i": pid})).first()
                if not row or "capacitor" not in row[0].lower():
                    continue
                desc = row[1]
                if pid in CORRIGIR and CORRIGIR[pid][0] in desc:
                    desc = desc.replace(*CORRIGIR[pid])
                cod = MODELOS.get(pid, ("25906103",))[0]
                if cod in desc:          # já tem (alguém colocou à mão)
                    continue
                await conn.execute(text("UPDATE products SET description=:d WHERE id=:i"),
                                   {"d": (desc.rstrip() + extra).strip(), "i": pid})
                feitos += 1
            await conn.execute(text("INSERT INTO app_migrations (name) VALUES (:n)"), {"n": MARCA})
            log.info("capacitores: modelos aplicados em %s descrições", feitos)
    except Exception:
        log.exception("modelos_capacitores falhou")
