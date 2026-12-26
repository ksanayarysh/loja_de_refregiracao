"""Descrições para os produtos parados com «descrição curta» (Reposição e parados).

Só grava se a descrição atual tiver menos de 80 caracteres (não apaga o que alguém já escreveu).
Procura pelo nome exato (sem diferença de maiúsculas). Lê DATABASE_URL de catalog/.env.

    python script/descricoes_parados.py            -> mostra o que vai fazer (não grava)
    python script/descricoes_parados.py --aplicar  -> grava
"""
import os, re, sys

import psycopg2

D = {
    "contator weg cwl25":
        "Contator WEG CWL25 (25 A) para comando de compressores, motores e condensadoras de ar-condicionado. "
        "Antes de comprar, confira a tensão da bobina da peça original. Também escrito: contactor, CWL 25.",
    "valvula motorizada 2 vias 3/4 retorno por mola actua cibracon":
        "Válvula motorizada de 2 vias 3/4\" com retorno por mola, Actua Cibracon. Usada em sistemas de água gelada, "
        "fan-coil, aquecimento e automação predial: abre com o atuador e fecha sozinha pela mola quando falta energia.",
    "valvula de expansão 068z3209 te 2, r22/r407c 3/8":
        "Válvula de expansão termostática Danfoss TE 2, código 068Z3209, para R22 e R407C, conexão 3/8\". "
        "Indicada para câmaras frias, balcões e equipamentos comerciais. Também escrito: 068Z-3209, TE2.",
    "extrator de núcleos + núcleo":
        "Extrator de núcleos de válvula schrader com núcleo de reposição. Permite trocar o núcleo da válvula de serviço "
        "do ar-condicionado ou da geladeira sem perder todo o gás. Ferramenta essencial do refrigerista.",
    "valvula redutora de pressão":
        "Válvula redutora de pressão para cilindro de nitrogênio, usada no teste de estanqueidade e na limpeza da "
        "tubulação em instalações de ar-condicionado e refrigeração. Confira a rosca do seu cilindro.",
    "adaptador r22-r410":
        "Adaptador de conexão R22 para R410A (1/4\" SAE para 5/16\" SAE). Permite usar mangueiras e manifold de R22 "
        "nas válvulas de serviço de equipamentos R410A e R32. Também escrito: adaptador 1/4 x 5/16.",
    "calço de borracha":
        "Calço (coxim) de borracha antivibração para condensadora de ar-condicionado, compressor e máquinas. "
        "Reduz ruído e vibração transmitidos para o suporte e a parede.",
    "lava jato captura hidráulica portátil 40v":
        "Lavadora de alta pressão portátil sem fio (bateria 40V). Prática para limpeza de condensadoras, evaporadoras, "
        "carros, quintais e calçadas onde não há tomada por perto.",
    "multímetro digital bside":
        "Multímetro digital Bside para medir tensão, corrente, resistência e continuidade. Útil para testar capacitores, "
        "relés, sensores, resistências e a alimentação de aparelhos de ar-condicionado e geladeira.",
    "tirante de suspensão preto":
        "Tirante (vareta) de suspensão para máquina de lavar, cor preta. Quando o tirante gasta, a máquina bate e balança "
        "na centrifugação. Confira o comprimento e o encaixe com a peça original antes de comprar.",
    "tirante de suspensão branco":
        "Tirante (vareta) de suspensão para máquina de lavar, cor branca. Quando o tirante gasta, a máquina bate e balança "
        "na centrifugação. Confira o comprimento e o encaixe com a peça original antes de comprar.",
    "valvula de servico p/ condensadora de 3/8":
        "Válvula de serviço 3/8\" para condensadora de ar-condicionado split. Substitui a válvula danificada ou com "
        "vazamento na linha de sucção/líquido. Também escrito: válvula de serviço condensadora 3/8.",
    "bico pra pistola de lava jato":
        "Bico de reposição para pistola de lavadora de alta pressão (lava jato). Ajuda na limpeza de serpentinas, "
        "condensadoras e áreas externas. Confira o encaixe da sua pistola.",
    "jogo de manguiera para manifold 1,5m r410":
        "Jogo com 3 mangueiras de 1,5 m para manifold, próprias para R410A e R32 (alta pressão), conexões 5/16\". "
        "Para carga de gás, vácuo e medição de pressão em ar-condicionado.",
    "oleo 46 vg para bomba de vácuo 1l":
        "Óleo mineral ISO VG 46 para bomba de vácuo, 1 litro. Trocar o óleo com frequência garante vácuo profundo "
        "e aumenta a vida útil da bomba usada na instalação de ar-condicionado.",
    "pulverizador 2 litro, com compressão prévia, vonder":
        "Pulverizador de compressão prévia Vonder, 2 litros. Ideal para aplicar limpa-serpentina e produtos de "
        "higienização em evaporadoras e condensadoras de ar-condicionado.",
    "cola spray kisafix":
        "Cola spray Kisafix (adesivo de contato). Usada para colar isolamento térmico, borracha elastomérica "
        "(tipo Armaflex) e mantas em instalações de ar-condicionado e refrigeração.",
    "relé de sobrecarga térmico weg":
        "Relé de sobrecarga térmico WEG para proteger motores e compressores contra corrente excessiva. "
        "Usado junto com o contator. Confira a faixa de corrente da peça original.",
    "capacitor de partida 270-324uf 110v weg":
        "Capacitor de partida (eletrolítico) 270-324 µF 110V WEG, para motores monofásicos, bombas e compressores. "
        "Também escrito: capacitor eletrolítico 270 324 uf, capacitor de arranque.",
    "kit 5 solda 2,6":
        "Kit com 5 varetas de solda 2,6 mm para brasagem de tubos de cobre em refrigeração e ar-condicionado.",
    "silver tape":
        "Fita silver tape (fita prata) multiuso de alta adesão. Usada para acabamento de isolamento, tubulação de "
        "ar-condicionado e reparos rápidos.",
    "capacitor duplo 60+10uf":
        "Capacitor duplo 60+10 µF para ar-condicionado: 60 µF para o compressor e 10 µF para o motor do ventilador da "
        "condensadora. Confira os valores e a tensão no capacitor original. Também escrito: 60/10 uF, 60+10 MFD.",
    "caneta detectora de tensão":
        "Caneta detectora de tensão sem contato. Indica se há energia na tomada, no fio ou no aparelho antes de mexer, "
        "aumentando a segurança na manutenção.",
    "manta anti chama":
        "Manta anti chama (protetor térmico) para soldagem. Protege parede, gabinete, fiação e componentes plásticos "
        "do calor do maçarico na brasagem de tubos de cobre.",
    "capacitor 9uf/380v":
        "Capacitor permanente 9 µF 380V para motor de ventilador, ventilador de teto e motores de condensadora. "
        "Confira o valor e a tensão no capacitor original. Também escrito: 9 uF, 9 MFD.",
    "capacitor duplo 20+4uf 380v eos":
        "Capacitor duplo 20+4 µF 380V EOS para ar-condicionado: 20 µF para o compressor e 4 µF para o ventilador. "
        "Confira os valores no capacitor original. Também escrito: 20/4 uF, 20+4 MFD.",
    "desencapador de fio":
        "Desencapador (alicate decapador) de fios elétricos. Retira o isolamento sem danificar o cobre, facilitando "
        "a ligação elétrica de ar-condicionado e aparelhos.",
    "isopropanol 99,8%":
        "Álcool isopropílico 99,8% para limpeza de placas eletrônicas, contatos e componentes. Evapora rápido e não "
        "deixa resíduo. Ideal para manutenção de placas de ar-condicionado, geladeira e máquina de lavar.",
    "filtro sem rabicho":
        "Filtro secador sem rabicho para geladeira e freezer. Retém umidade e impurezas do sistema; deve ser trocado "
        "sempre que o sistema for aberto. Também escrito: filtro secador, filtro sem capilar.",
    "polia mecanismo lavadora":
        "Polia do mecanismo (transmissão) de máquina de lavar. Peça de reposição quando a polia está trincada ou "
        "espanada. Confira o diâmetro e o encaixe com a peça original.",
    "valvula simples lavadora brastemp":
        "Válvula de entrada de água simples para máquina de lavar Brastemp/Consul. Quando falha, a máquina não enche "
        "ou não para de encher. Confira a tensão (127V/220V) e o modelo da máquina.",
    "oleo para compressor igloo 500 ml":
        "Óleo para compressor de refrigeração Igloo, 500 ml. Usado na reposição do óleo ao trocar compressor ou "
        "fazer manutenção do sistema. Confira o tipo de óleo indicado para o gás do equipamento.",
    "pente de aletas":
        "Pente de aletas para endireitar as aletas amassadas da serpentina da evaporadora e da condensadora. "
        "Melhora a troca de calor e o rendimento do ar-condicionado.",
}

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
feitos, pulados, faltam = 0, 0, []
for nome, texto in D.items():
    cur.execute("SELECT id, name, COALESCE(description, '') FROM products WHERE lower(trim(name)) = %s", (nome,))
    rows = cur.fetchall()
    if not rows:
        faltam.append(nome)
        continue
    for pid, real, atual in rows:
        if len(atual.strip()) >= 80:
            pulados += 1
            print(f"⏭  #{pid} {real}: já tem descrição")
            continue
        print(f"✏️  #{pid} {real}")
        if aplicar:
            cur.execute("UPDATE products SET description = %s WHERE id = %s", (texto, pid))
        feitos += 1
if aplicar:
    conn.commit()
print(f"\n{'Gravadas' if aplicar else 'Vão ser gravadas'}: {feitos} · já tinham: {pulados}")
if faltam:
    print("Não achei pelo nome (talvez renomeados):", "; ".join(faltam))
if not aplicar:
    print("Nada gravado. Rode de novo com --aplicar.")
