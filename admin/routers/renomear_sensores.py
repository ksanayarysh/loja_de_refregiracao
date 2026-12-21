"""Padronização única dos nomes dos sensores (dez/2026): Sensor [tipo] [K] [aparelho] [marca] [modelos] [código] [Compatível].
Todos os modelos e códigos do nome antigo continuam no nome novo (busca). Mesmo mecanismo dos capacitores (301 das URLs antigas)."""
from routers.renomear_capacitores import renomear_uma_vez

MARCA = "sensores_nomes_2026_12"

RENOMEAR = {
    72: ('sensor de degelo 10k para geladeira Electrolux', 'Sensor de Degelo 10K Geladeira Electrolux'),
    77: ('sensor brastemp 10k', 'Sensor de Temperatura 10K Geladeira Brastemp'),
    76: ('sensor de temperatura 2,7k brastemp W10531315', 'Sensor de Temperatura 2,7K Geladeira Brastemp W10531315'),
    363: ('sensor de temperatura 2,7K BRM e CRM Compativel com W10531315', 'Sensor de Temperatura 2,7K Geladeira Brastemp BRM/CRM W10531315 Compatível'),
    74: ('Sensor de Temperatura NTC 10K Symphony para Geladeira Brastemp Consul', 'Sensor de Temperatura NTC 10K Symphony Geladeira Brastemp/Consul'),
    75: ('termistor sensor 10k simphony Brastemp / Consul W10696879 / 326005854', 'Termistor Sensor de Temperatura 10K Symphony Geladeira Brastemp/Consul W10696879 326005854'),
    374: ('Sensor de temperatura compátivel com modelo W10696879 - Sensor 10k Brastemp', 'Sensor de Temperatura 10K Geladeira Brastemp W10696879 Compatível'),
    359: ('sensor de temperatura 10K DF46 e DF50 Compativel com 70000949', 'Sensor de Temperatura 10K Geladeira Electrolux DF46/DF50 70000949 Compatível'),
    73: ('sensor eletrolux compativel DF50/50X', 'Sensor de Temperatura Geladeira Electrolux DF50/DF50X Compatível'),
    365: ('rede sensora degelo DF80 e DF80X compativel com 64501590', 'Rede Sensora de Degelo Geladeira Electrolux DF80/DF80X 64501590 Compatível'),
    85: ('sensor biometal com fusivel Eletrolux Df35 Df36 Df37 Df38 921979', 'Sensor Bimetal com Fusível Geladeira Electrolux DF35/DF36/DF37/DF38 921979'),
    78: ('sensor biometal eletrolux', 'Sensor Bimetal de Degelo Geladeira Electrolux'),
    81: ('sensor biometal brastemp', 'Sensor Bimetal de Degelo Geladeira Brastemp'),
    361: ('sensor de temperatura 5K compativel refrigerador samsung DA32-1015H', 'Sensor de Temperatura 5K Refrigerador Samsung DA32-1015H Compatível'),
    360: ('sensor de temperatura compativel ao refrigerador KDN, RFCT, RFGE 606514', 'Sensor de Temperatura Refrigerador KDN/RFCT/RFGE 606514 Compatível'),
    364: ('sensor de temperatura compativel com freezer Panasonic NR-bb71 NR-BB52', 'Sensor de Temperatura Freezer Panasonic NR-BB71/NR-BB52 Compatível'),
    82: ('Sensor de Degelo NTC 5K para Ar-Condicionado Split', 'Sensor de Degelo NTC 5K Ar-Condicionado Split'),
    84: ('sensor degelo split 10k', 'Sensor de Degelo NTC 10K Ar-Condicionado Split'),
    83: ('sensor degelo split york 5k', 'Sensor de Degelo NTC 5K Ar-Condicionado York'),
    80: ('sensor temperatura e degelo ar-condicionado 5k 7-24 000 BTUS', 'Sensor de Temperatura e Degelo 5K Ar-Condicionado 7.000–24.000 BTUs'),
    375: ('Sensor NTC 10K ar condicionado temperatura Gota - Cabo paralelo 400mm - Conector 2501', 'Sensor NTC 10K de Temperatura Ar-Condicionado Gota com Conector 2501 (cabo paralelo 400mm)'),
    378: ('sensor de temperatura/degelo NTC 5k ar condicionado - gota sem conector', 'Sensor de Temperatura/Degelo NTC 5K Ar-Condicionado Gota sem Conector'),
    376: ('sensor universal de temperatura/degelo NTC 5K, 10K, 15K e 20K ar condicionado - cápsula inox 5mm', 'Sensor NTC Universal de Temperatura/Degelo 5K/10K/15K/20K Ar-Condicionado Cápsula Inox 5mm'),
    86: ('sensor universal 10k', 'Sensor NTC 10K Universal'),
    373: ('sensor NTC para bebedouro universal compativel com B923368 / 625057', 'Sensor NTC Bebedouro Universal B923368/625057 Compatível'),
    362: ('sensor de temperatura compativel purificador Eletrolux Pa20G Pe25g Pe10b', 'Sensor de Temperatura Purificador Electrolux PA20G/PE25G/PE10B Compatível'),
    377: ('sensor de temperatura compativel para cervejeira 020104S015 Metal Frio', 'Sensor de Temperatura Cervejeira Metal Frio 020104S015 Compatível'),
    337: ('Sensor De Temperatura De Lavagem Lavadora Brastemp Bnq10a', 'Sensor de Temperatura de Lavagem Lavadora Brastemp BNQ10A'),
}


async def renomear_sensores_uma_vez():
    await renomear_uma_vez(MARCA, RENOMEAR, "sensores")
