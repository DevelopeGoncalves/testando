"""ANBIMA: processamento com 3 arquivos. Código mantido do script original, em módulo separado
do processamento antigo (core/importacao_anbima_antigo.py), para não misturar os dois.

Arquivos de entrada:
  1. Relatório Cliente (planilha BASE)  - CPF, Certificado, Fundo, Reserva, Data de contratacao, Cidade e UF
  2. PPRVEIMPLN                         - tipo de contribuição e dados bancários, cruzando pelo CERTIFICADO
  3. Prev Movimentação                  - usada só na aba CAPTAÇÃO LÍQUIDA (Entrada / Saída)

Adaptações para rodar dentro do sistema (todas as funções e regras do script foram mantidas):
  - sem tkinter (a seleção dos arquivos e da data de corte é feita na tela do sistema);
  - o que o script mostrava na tela (print) agora é guardado como texto de conferência;
  - a planilha gerada é escrita em memória (BytesIO) em vez de salva ao lado do arquivo de entrada.
"""
import os
import sys
import math
import unicodedata
import pandas as pd
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

COLUNAS_ESPERADAS = [
    'Nome do Cliente', 'E-mail', 'CPF', 'Certificado', 'Produto', 'Fundo', 'Reserva',
    'Contribuicao', 'Regime de Tributacao', 'Data de contratacao', 'Status', 'Sexo',
    'Idade', 'Percentual de Alocacao', 'Angariador Origem', 'Login Angariador Origem',
    'PDV Origem', 'Descricao do PDV Origem', 'Angariador Atual', 'Login Angariador Atual',
    'PDV Atual', 'Descricao do PDV Atual', 'Rua', 'CEP', 'Bairro', 'Cidade', 'UF',
    'Assinatura Eletronica', 'Proposta', 'Data da Aposentadoria', 'Status do PDV Origem',
    'Status do PDV Atual'
]

# Planilha PPRVEIMPLN: o cabeçalho está sempre na linha 7 do Excel (as 6 primeiras são título)
LINHA_CABECALHO_PPRVEIMPLN = 6  # índice começando em 0 -> linha 7 do Excel

# Relatório Cliente = planilha BASE (cabeçalho na linha 1). Colunas usadas:
COLUNAS_PARA_EXTRACAO = ['CPF', 'Certificado', 'Fundo', 'Reserva', 'Data de contratacao', 'Cidade', 'UF']

# PPRVEIMPLN: só traz tipo de contribuição e dados bancários, cruzando pela coluna CERTIFICADO.
# Coluna da PPRVEIMPLN -> nome usado internamente pelo código
COLUNAS_PPRVEIMPLN = {
    'CERTIFICADO': 'Certificado',
    'TIPO DE CONTRIBUIÇÃO': 'Tipo de Contribuicao',
    'BANCO': 'Banco',
    'CONTA CORRENTE': 'Conta Corrente',
}

# Valores da coluna TIPO DE CONTRIBUIÇÃO (comparados sem acento, em maiúsculas e sem hífen)
TIPO_BOLETO = 'CARNE BOLETO COBRANCA'            # "CARNÊ - BOLETO COBRANÇA"
TIPO_CONTA_CORRENTE = 'DEBITO CONTA CORRENTE'    # "DÉBITO CONTA-CORRENTE"

# Prev Movimentação (aba CAPTAÇÃO LÍQUIDA): colunas usadas e tipos de movimento
COLUNAS_PREV = ['Data de Movimentacao', 'Movimento', 'Valor Movimento']
MOVIMENTOS_ENTRADA = ['APL', 'TEE']
MOVIMENTOS_SAIDA = ['RES', 'TES']

# UF vem do Relatório Cliente. UF vazia ou inválida é atribuída à UF abaixo.
UF_PADRAO = 'ES'

ESTADOS_FORMATADOS = {
    'RO': 'Rondônia', 'AC': 'Acre', 'AM': 'Amazonas', 'RR': 'Roraima', 'PA': 'Pará',
    'AP': 'Amapá', 'TO': 'Tocantins', 'MA': 'Maranhão', 'PI': 'Piauí', 'CE': 'Ceará',
    'RN': 'Rio Grande do Norte', 'PB': 'Paraíba', 'PE': 'Pernambuco', 'AL': 'Alagoas',
    'SE': 'Sergipe', 'BA': 'Bahia', 'MG': 'Minas Gerais', 'ES': 'Espírito Santo',
    'RJ': 'Rio de Janeiro', 'SP': 'São Paulo', 'PR': 'Paraná', 'SC': 'Santa Catarina',
    'RS': 'Rio Grande do Sul', 'MS': 'Mato Grosso do Sul', 'MT': 'Mato Grosso', 'GO': 'Goiás',
    'DF': 'Distrito Federal'
}

ORDEM_ESTADOS = [
    'RO', 'AC', 'AM', 'RR', 'PA', 'AP', 'TO', 'MA', 'PI', 'CE', 'RN', 'PB', 'PE',
    'AL', 'SE', 'BA', 'MG', 'ES', 'RJ', 'SP', 'PR', 'SC', 'RS', 'MS', 'MT', 'GO', 'DF'
]

FUNDOS_IGUAIS = {
    'CAPITÂNIA CREDPREVIDÊNCIA ICATU FIC DE FIRF CP': 'CAPITÂNIA CREDPREVIDÊNCIA ICATU FIC DE FIF RF CP RESP LTDA',
    'SCHRODER ICATU PREVIDÊNCIA LOW VOL FIF MULTIMERCADO RESP LTD': 'RIZA ICATU PREVIDÊNCIA LOW VOL FIF MULTIMERCADO RESP LTDA',
    'SCHRODER ICATU PREV LOW VOL FIM': 'RIZA ICATU PREVIDÊNCIA LOW VOL FIF MULTIMERCADO RESP LTDA',
    'JGP CRÉDITO PREV TIPO 1 ICATU FIC DE FIRF CP LONGO PRAZO': 'LETO PREVIDENCIÁRIO TIPO 1 ICATU FI EM COTAS DE FI RF CP LP'
}

ORDEM_FUNDOS = [
    'ICATU SEG COMPOSTO 20C FIC FI MULTIMERCADO', 
    'ICATU SEG MODERADO C FIC FI RENDA FIXA',
    'ICATU SEG COMPOSTO 20E FIC FI MULTIMERCADO', 
    'ICATU VANGUARDA FIC DE FIRF INFLAÇÃO LONGA PREV',
    'ICATU SEG DURATION FI RENDA FIXA', 
    'ICATU SEG COMPOSTO 49E FIC FI MULTIMERCADO',
    'ICATU SEG CLASSIC FIC DE FI RENDA FIXA', 
    'ICATU VANGUARDA MINHA APOSENTADORIA 2040 FIM PREV',
    'ICATU VANGUARDA MINHA APOSENTADORIA 2030 FIM PREV', 
    'ICATU SEG PRIVILEGE RENDA FIXA FIC DE FI',
    'ICATU SEG BRASIL TOTAL FIC FI MULTIMERCADO', 
    'ICATU VANGUARDA ABSOLUTO FI PREVIDENCIÁRIO RF CRÉDITO PRIV',
    'ATHENA ICATU PREV FUNDO DE INVESTIMENTO MULTIMERCADO 49', 
    'CAPITÂNIA CREDPREVIDÊNCIA ICATU FIC DE FIF RF CP RESP LTDA',
    'ICATU VANGUARDA MINHA APOSENTADORIA 2050 FC FIM PREV', 
    'LETO PREVIDENCIÁRIO TIPO 1 ICATU FI EM COTAS DE FI RF CP LP', 
    'ICATU VANGUARDA ABSOLUTO II FI RF CP PREV', 
    'ICATU VANGUARDA CRÉDITO GLOBAL PREV FIC FIM CP',
    'INTEGRAL ICATU PREVIDENCIARIO FICRF CP', 
    'ARX INCOME ICATU PREV FIF MULTIMERCADO RESP LTDA',
    'ARX INCOME ICATU PREV 100 FIC DE FIA', 
    'ICATU SEG MINHA APOSENTADORIA 2030 FIC FI MULTIMERCADO',
    'ARX INCOME ICATU PREVIDÊNCIA FI MULTIMERCADO', 
    'OCCAM ICATU PREVIDÊNCIA FIC DE FIM',
    'RIZA ICATU PREVIDÊNCIA LOW VOL FIF MULTIMERCADO RESP LTDA', 
    'OCCAM ICATU PREV FIC DE FIF MULTIMERCADO - RESP LTDA',
    'ICATU VANGUARDA IGARATÉ FIM PREVIDENCIÁRIO', 
    'ICATU VANGUARDA PRIVILEGE PLUS FIC DE FIM RF PREV',
    'ARX INCOME ICATU PREV 100 FIC DE FIF EM AÇÕES RESP LTDA', 
    'ICATU VANGUARDA DINÂMICO CDI FIC DE FIF MULT CRED PRIV PREV',
    # Fundos que passaram a aparecer na PPRVEIMPLN (CNPJ e código ANBIMA a preencher)
    'ICATU SEG MODERADO B FIC FI RENDA FIXA',
    'ICATU SEG COMPOSTO 20B FIC FI MULTIMERCADO',
    'ICATU SEG FOCO MINHA APOSENTADORIA 2040 FIC FI MULTI',
    'ICATU VANGUARDA FIC RF INFLAÇÃO CURTA PREVIDENCIÁRIO',
]

CODIGOS_ANBIMA = [
    'C0000061522', 'C0000061484', 'C0000083739', 'C0000099481', 'C0000100390', 'C0000101834',
    'C0000114715', 'C0000153321', 'C0000153338', 'C0000236403', 'C0000265225', 'C0000396389',
    'C0000440590', 'C0000441104', 'C0000567493', 'C0000623733', 'C0000678228', 'C0000555789',
    'C0000513792', 'C0000100676', '', '', '', '', 'C0000533629', 'C0000347264', 'C0000676195',
    'C0000722502', 'C0000557511', 'F0000770310',
    '', '', '', ''
]

CNPJ_FUNDOS = [
    '02.764.357/0001-71', '02.764.937/0001-69', '03.537.485/0001-45', '04.228.716/0001-00',
    '04.511.286/0001-20', '04.782.224/0001-53', '05.200.914/0001-10', '07.190.735/0001-74',
    '07.190.746/0001-54', '09.321.515/0001-68', '12.053.727/0001-16', '21.494.444/0001-09',
    '26.680.218/0001-28', '27.239.065/0001-40', '35.636.610/0001-60', '41.128.345/0001-02',
    '46.685.502/0001-02', '36.352.241/0001-47', '33.588.888/0001-84', '03.879.361/0001-48',
    '', '', '', '', '31.248.460/0001-67', '17.685.620/0001-04', '46.192.463/0001-01',
    '51.620.403/0001-74', '37.355.672/0001-20', '53.444.192/0001-91',
    '', '', '', ''
]

def _truncar_6_casas(valor):
    if pd.isna(valor) or valor is None:
        return 0
    return math.trunc(valor * 1_000_000) / 1_000_000

def _para_numero(serie):
    def conv(v):
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return 0.0
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        s = str(v).strip().replace(' ', '').replace('R$', '')
        if not s:
            return 0.0
        if ',' in s:
            s = s.replace('.', '').replace(',', '.')
        try:
            return float(s)
        except ValueError:
            return 0.0
    return serie.apply(conv)

def _normalizar_tipo(v):
    """'CARNÊ - BOLETO COBRANÇA' -> 'CARNE BOLETO COBRANCA' (sem acento, sem hífen, maiúsculas)."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ''
    s = unicodedata.normalize('NFKD', str(v)).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(s.upper().replace('-', ' ').split())

def _limpar_texto_bancario(serie):
    def conv(v):
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return 'Boleto'
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        s = ' '.join(str(v).split())
        if s.endswith('-'):
            s = s[:-1].strip()
        return s if s else 'Boleto'
    return serie.apply(conv)

def ajustar_largura_colunas(sheet):
    for col in sheet.columns:
        max_length = 0
        column = col[0].column_letter
        for cell in col:
            try:
                if cell.value is not None:
                    cell_length = len(str(cell.value))
                    if cell_length > max_length:
                        max_length = cell_length
            except:
                pass
        adjusted_width = (max_length + 2)
        if adjusted_width > 100: 
            adjusted_width = 100
        sheet.column_dimensions[column].width = adjusted_width

def formatar_negrito_linha(sheet, linha):
    for col_idx in range(1, sheet.max_column + 1):
        cell = sheet.cell(linha, col_idx)
        if cell.value is not None:
            cell.font = Font(bold=True)

def formatar_colunas_numero(sheet):
    colunas_volume = [
        'Volume em R$/mil', 'Volume R$/mil', 'Volume Financeiro', 
        'Entrada', 'Saida', 'Volume de Investimento no Exterior', 
        'Volume Financeiro em Carteira Administrada',
        'SALDO EM PREVIDÊNCIA NO ÚLTIMO DIA ÚTIL DO MÊS DE REFERÊNCIA'
    ]
    colunas_qtd = [
        'Quantidade CPFs únicos', 'Quantidade por Contas', 
        'Numero de Contas', 'Total de CPF exclusivo'
    ]

    col_indices_vol = []
    col_indices_qtd = []
    
    for col_idx, cell in enumerate(sheet[1], 1):
        if cell.value in colunas_volume:
            col_indices_vol.append(col_idx)
        elif cell.value in colunas_qtd:
            col_indices_qtd.append(col_idx)

    for row_idx in range(2, sheet.max_row + 1):
        for col_idx in col_indices_vol:
            cell = sheet.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, (int, float)):
                cell.number_format = '#,##0.000000'

        for col_idx in col_indices_qtd:
            cell = sheet.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, (int, float)):
                cell.number_format = '#,##0'

def processar_arquivo(caminho_relatorio, caminho_pprveimpln, data_limite=None, caminho_prev=None,
                      saida=None, resultado=None):
    """Gera o arquivo ANBIMA.

    caminho_relatorio: Relatório Cliente (planilha BASE: CPF, Certificado, Fundo, Reserva,
        Data de contratacao, UF e Cidade).
    caminho_pprveimpln: PPRVEIMPLN, usada só para trazer TIPO DE CONTRIBUIÇÃO, BANCO e
        CONTA CORRENTE, cruzando pelo CERTIFICADO. Quem não tem dados bancários não é processado.
    caminho_prev: Prev Movimentação, usada apenas na aba CAPTAÇÃO LÍQUIDA (Entrada/Saída).
        Só entram movimentos do MÊS ANTERIOR à data de corte (corte 01/11/2026 -> mês 10/2026).
        Entrada = Movimento APL + TEE; Saída = Movimento RES + TES (soma de 'Valor Movimento').
        Sem essa planilha, Entrada e Saída ficam em branco.

    Uso dentro do sistema (adaptação): os 3 caminhos podem ser arquivos enviados (file-like).
    saida: BytesIO onde a planilha é gravada (sem ele, salva ao lado do arquivo de entrada, como o script).
    resultado: dict preenchido com 'log' (o texto que o script mostrava na tela) e 'nome_arquivo'.
    """
    linhas_log = []

    def print(*args, **kwargs):  # o que o script mostrava na tela vira texto de conferência
        linhas_log.append(' '.join(str(a) for a in args))

    try:
        # --- 1. RELATÓRIO CLIENTE (base) ---
        df = pd.read_excel(caminho_relatorio)
        df.columns = [str(c).strip() for c in df.columns]

        colunas_faltantes = [col for col in COLUNAS_PARA_EXTRACAO if col not in df.columns]
        if colunas_faltantes:
            print(f"ERRO: As seguintes colunas necessárias no Relatório Cliente estão faltando: {', '.join(colunas_faltantes)}")
            return False

        df_extraido = df[COLUNAS_PARA_EXTRACAO].copy()
        df_extraido['Fundo'] = df_extraido['Fundo'].astype(str).str.strip().replace(FUNDOS_IGUAIS)
        df_extraido['Data de contratacao'] = pd.to_datetime(df_extraido['Data de contratacao'], dayfirst=True, errors='coerce').dt.date
        df_extraido['Reserva'] = _para_numero(df_extraido['Reserva'])
        df_extraido['Certificado'] = pd.to_numeric(df_extraido['Certificado'], errors='coerce').astype('Int64')
        # CPF como texto de 11 dígitos (mantém os zeros à esquerda)
        df_extraido['CPF'] = (
            pd.to_numeric(df_extraido['CPF'], errors='coerce').fillna(0).astype('int64').astype(str).str.zfill(11)
        )
        df_extraido['Cidade'] = df_extraido['Cidade'].fillna('')

        # --- 2. PPRVEIMPLN: tipo de contribuição e dados bancários pelo CERTIFICADO ---
        df_pp = pd.read_excel(caminho_pprveimpln, sheet_name=0, header=LINHA_CABECALHO_PPRVEIMPLN)
        df_pp.columns = [str(c).strip() for c in df_pp.columns]

        colunas_faltantes = [col for col in COLUNAS_PPRVEIMPLN if col not in df_pp.columns]
        if colunas_faltantes:
            print(f"ERRO: As seguintes colunas não foram encontradas na linha {LINHA_CABECALHO_PPRVEIMPLN + 1} "
                  f"da planilha PPRVEIMPLN: {', '.join(colunas_faltantes)}")
            return False

        df_pp = df_pp[list(COLUNAS_PPRVEIMPLN)].rename(columns=COLUNAS_PPRVEIMPLN)
        df_pp['Certificado'] = pd.to_numeric(df_pp['Certificado'], errors='coerce').astype('Int64')
        # Linha sem certificado = linha TOTAL da planilha: descartada
        df_pp = df_pp.dropna(subset=['Certificado'])
        qtd_cert_repetido_pp = int(df_pp['Certificado'].duplicated().sum())
        df_pp = df_pp.drop_duplicates('Certificado')
        df_pp['_achou_pp'] = True

        df_extraido = df_extraido.merge(df_pp, on='Certificado', how='left')
        df_extraido['_achou_pp'] = df_extraido['_achou_pp'].fillna(False).astype(bool)

        # Tira espaços sobrando: '021  - BANCO ...      ' -> '021 - BANCO ...'
        for col in ['Banco', 'Conta Corrente']:
            df_extraido[col] = df_extraido[col].apply(
                lambda v: '' if pd.isna(v) else ' '.join(str(v).split())
            )

        # --- UF (vem do Relatório Cliente) ---
        # UF vazia ou inválida -> UF_PADRAO, para nenhum valor sair do total
        uf_limpa = df_extraido['UF'].fillna('').astype(str).str.strip().str.upper()
        sem_uf = ~uf_limpa.isin(ORDEM_ESTADOS)
        qtd_uf_padrao = int(sem_uf.sum())
        reserva_uf_padrao = round(float(df_extraido.loc[sem_uf, 'Reserva'].sum()), 2)
        # Só para CONFERÊNCIA (não muda nenhum cálculo): guarda quem estava sem UF e a UF que veio na planilha.
        df_sem_uf = df_extraido.loc[sem_uf, ['CPF', 'Certificado', 'Fundo', 'Reserva', 'Data de contratacao', 'Cidade']].copy()
        df_sem_uf['UF informada'] = df_extraido.loc[sem_uf, 'UF'].fillna('').astype(str).str.strip()
        df_extraido['UF'] = uf_limpa.where(~sem_uf, UF_PADRAO)

        df_filtrado = df_extraido.copy()

        if data_limite:
            df_filtrado = df_filtrado[df_filtrado['Data de contratacao'].apply(lambda x: x is not None and x < data_limite)]
        else:
            mes_actual = datetime.now().month
            ano_actual = datetime.now().year
            df_filtrado = df_filtrado[df_filtrado['Data de contratacao'].apply(lambda x: x is not None and (x.month != mes_actual or x.year != ano_actual))]

        qtd_apos_data = len(df_filtrado)

        # Só é processado quem tem dados bancários: Banco e Conta Corrente preenchidos
        # (ou boleto, que não tem conta). Fora disso, a linha NÃO entra em nenhuma aba.
        tipo_norm = df_filtrado['Tipo de Contribuicao'].apply(_normalizar_tipo)
        eh_boleto = tipo_norm.eq(TIPO_BOLETO)
        tem_dados_bancarios = df_filtrado['Banco'].ne('') & df_filtrado['Conta Corrente'].ne('')
        achou_pp = df_filtrado['_achou_pp']
        manter = achou_pp & (eh_boleto | tem_dados_bancarios)

        qtd_sem_certificado_pp = int((~achou_pp).sum())
        reserva_sem_certificado_pp = round(float(df_filtrado.loc[~achou_pp, 'Reserva'].sum()), 2)
        sem_dados = achou_pp & ~manter
        qtd_sem_dados_bancarios = int(sem_dados.sum())
        reserva_sem_dados_bancarios = round(float(df_filtrado.loc[sem_dados, 'Reserva'].sum()), 2)

        df_filtrado = df_filtrado[manter].copy()
        tipo_norm = tipo_norm[manter]

        # Boleto: BANCO e CONTA CORRENTE recebem o nome que vem da PPRVEIMPLN na coluna
        # TIPO DE CONTRIBUIÇÃO ("CARNÊ - BOLETO COBRANÇA"), em vez da palavra "Boleto".
        mask_boleto = tipo_norm.eq(TIPO_BOLETO)
        nome_tipo_boleto = df_filtrado.loc[mask_boleto, 'Tipo de Contribuicao'].apply(lambda v: ' '.join(str(v).split()))
        df_filtrado.loc[mask_boleto, 'Banco'] = nome_tipo_boleto
        df_filtrado.loc[mask_boleto, 'Conta Corrente'] = nome_tipo_boleto

        # ID da conta = Banco + Conta Corrente + CPF/CNPJ (é a linha da aba DETALHAMENTO DOS CLIENTES).
        # Conta sem saldo (soma da Reserva = 0) não é processada em NENHUMA aba; assim a quantidade
        # de contas e de CPFs bate entre VOLUME E CONTAS PF, DETALHE DO ATIVO e DETALHAMENTO.
        df_filtrado['ID_conta'] = df_filtrado['Banco'] + '|' + df_filtrado['Conta Corrente'] + '|' + df_filtrado['CPF']
        saldo_por_id = df_filtrado.groupby('ID_conta')['Reserva'].transform('sum').round(2)
        saldo_zero = saldo_por_id.eq(0)
        qtd_registros_saldo_zero = int(saldo_zero.sum())
        qtd_contas_saldo_zero = int(df_filtrado.loc[saldo_zero, 'ID_conta'].nunique())
        df_filtrado = df_filtrado[~saldo_zero].copy()
        tipo_norm = tipo_norm[~saldo_zero]

        qtd_boleto = int(tipo_norm.eq(TIPO_BOLETO).sum())
        qtd_conta_corrente = int(tipo_norm.eq(TIPO_CONTA_CORRENTE).sum())
        eh_outro_tipo = ~(tipo_norm.eq(TIPO_BOLETO) | tipo_norm.eq(TIPO_CONTA_CORRENTE))
        qtd_outro_tipo = int(eh_outro_tipo.sum())
        tipos_outros = sorted(
            df_filtrado.loc[eh_outro_tipo, 'Tipo de Contribuicao'].fillna('(vazio)').astype(str).str.strip().unique()
        )

        fundos_na_planilha_filtrada = df_filtrado['Fundo'].unique()
        fundos_conhecidos = set(ORDEM_FUNDOS)
        fundos_desconhecidos = [fundo for fundo in fundos_na_planilha_filtrada if fundo not in fundos_conhecidos]

        if fundos_desconhecidos:
            print("ERRO: Fundos desconhecidos encontrados:")
            for fundo in fundos_desconhecidos[:10]:
                print(f"- {fundo}")
            if len(fundos_desconhecidos) > 10:
                print("...")
            print("\nPor favor, atualize as listas ORDEM_FUNDOS, CODIGOS_ANBIMA e CNPJ_FUNDOS no código.")
            return False

        df_filtrado['UF'] = df_filtrado['UF'].astype(str).str.strip().str.upper()
        df_filtrado = df_filtrado[df_filtrado['UF'].isin(set(ORDEM_ESTADOS))]

        # --- 1. PROCESSAMENTO DA TABELA AGREGADA POR UF ---
        dados_agregados = []
        for uf_sigla in ORDEM_ESTADOS:
            df_uf = df_filtrado[df_filtrado['UF'] == uf_sigla]
            vol_mil = _truncar_6_casas(df_uf['Reserva'].sum() / 1000)
            contagem_cpf = int(df_uf['CPF'].nunique())
            quantidade_contas = int(df_uf['ID_conta'].nunique())
            
            if vol_mil != 0:
                dados_agregados.append({
                    'LOCAL': ESTADOS_FORMATADOS[uf_sigla],
                    'Soma_de_Reserva': vol_mil,
                    'Contagem_de_CPF': contagem_cpf,
                    'Quantidade_por_contas': quantidade_contas
                })

        df_agregado_estados = pd.DataFrame(dados_agregados)

        df_sp = df_filtrado[df_filtrado['UF'] == 'SP'].copy()
        is_capital = df_sp['Cidade'].astype(str).str.lower().str.strip().isin(['são paulo', 'sao paulo'])
        
        df_sp_capital = df_sp[is_capital].copy()
        df_sp_interior = df_sp[~is_capital].copy()

        vol_mil_sp_capital = _truncar_6_casas(df_sp_capital['Reserva'].sum() / 1000)
        contagem_cpf_sp_capital = int(df_sp_capital['CPF'].nunique())
        qtd_contas_sp_capital = int(df_sp_capital['ID_conta'].nunique())

        vol_mil_sp_interior = _truncar_6_casas(df_sp_interior['Reserva'].sum() / 1000)
        contagem_cpf_sp_interior = int(df_sp_interior['CPF'].nunique())
        qtd_contas_sp_interior = int(df_sp_interior['ID_conta'].nunique())

        lista_sp_res = []
        if vol_mil_sp_capital != 0:
            lista_sp_res.append({'LOCAL': '    SP - Região Metropolitana', 'Soma_de_Reserva': vol_mil_sp_capital, 'Contagem_de_CPF': contagem_cpf_sp_capital, 'Quantidade_por_contas': qtd_contas_sp_capital})
        if vol_mil_sp_interior != 0:
            lista_sp_res.append({'LOCAL': '    SP - São Paulo Interior', 'Soma_de_Reserva': vol_mil_sp_interior, 'Contagem_de_CPF': contagem_cpf_sp_interior, 'Quantidade_por_contas': qtd_contas_sp_interior})
            
        df_sp_resultados = pd.DataFrame(lista_sp_res)

        try:
            indice_sp = df_agregado_estados[df_agregado_estados['LOCAL'] == 'São Paulo'].index[0]
            df_agregado_final_uf = pd.concat([
                df_agregado_estados.iloc[:indice_sp],
                df_sp_resultados,
                df_agregado_estados.iloc[indice_sp + 1:]
            ], ignore_index=True)
        except IndexError:
            df_agregado_final_uf = pd.concat([df_agregado_estados, df_sp_resultados], ignore_index=True)

        total_soma_reserva_estados = _truncar_6_casas(df_agregado_final_uf['Soma_de_Reserva'].sum())
        total_contagem_cpf_estados = int(df_agregado_final_uf['Contagem_de_CPF'].sum())
        total_quantidade_contas_estados = int(df_agregado_final_uf['Quantidade_por_contas'].sum())
        
        df_total_uf = pd.DataFrame([{
            'LOCAL': 'Total Previdência Aberta', 
            'Soma_de_Reserva': total_soma_reserva_estados, 
            'Contagem_de_CPF': total_contagem_cpf_estados,
            'Quantidade_por_contas': total_quantidade_contas_estados
        }])

        df_agregado_uf = pd.concat([df_total_uf, df_agregado_final_uf], ignore_index=True)

        df_agregado_uf.rename(columns={
            'LOCAL': 'Estado (UF)',
            'Soma_de_Reserva': 'Volume em R$/mil',
            'Contagem_de_CPF': 'Quantidade CPFs únicos',
            'Quantidade_por_contas': 'Quantidade por Contas'
        }, inplace=True)

        # --- 2. PROCESSAMENTO DA TABELA POR FUNDO ---
        df_valores_por_fundo = df_filtrado.groupby('Fundo', as_index=False).agg(
            Soma_de_Reserva=('Reserva', 'sum'),
            Contagem_de_CPF=('CPF', 'nunique'),
            Quantidade_por_contas=('ID_conta', 'nunique')
        )
        
        df_ordem_fundos = pd.DataFrame({'Fundo': ORDEM_FUNDOS})
        df_valores_ordenados = pd.merge(df_ordem_fundos, df_valores_por_fundo, on='Fundo', how='left').fillna({'Soma_de_Reserva': 0, 'Contagem_de_CPF': 0, 'Quantidade_por_contas': 0})
        
        df_valores_ordenados['Volume R$/mil'] = (df_valores_ordenados['Soma_de_Reserva'] / 1000).apply(_truncar_6_casas)
        df_valores_ordenados['Quantidade CPFs únicos'] = df_valores_ordenados['Contagem_de_CPF'].astype(int)
        df_valores_ordenados['Quantidade por Contas'] = df_valores_ordenados['Quantidade_por_contas'].astype(int)

        df_valores_ordenados = df_valores_ordenados[df_valores_ordenados['Volume R$/mil'] != 0].reset_index(drop=True)

        diferenca_volume = _truncar_6_casas(total_soma_reserva_estados - df_valores_ordenados['Volume R$/mil'].sum())
        if diferenca_volume != 0 and not df_valores_ordenados.empty:
            idx_max_vol = df_valores_ordenados['Volume R$/mil'].idxmax()
            df_valores_ordenados.at[idx_max_vol, 'Volume R$/mil'] = _truncar_6_casas(df_valores_ordenados.at[idx_max_vol, 'Volume R$/mil'] + diferenca_volume)

        diferenca_cpf = total_contagem_cpf_estados - df_valores_ordenados['Quantidade CPFs únicos'].sum()
        if diferenca_cpf != 0 and not df_valores_ordenados.empty:
            idx_max_cpf = df_valores_ordenados['Quantidade CPFs únicos'].idxmax()
            df_valores_ordenados.at[idx_max_cpf, 'Quantidade CPFs únicos'] += diferenca_cpf

        diferenca_contas = total_quantidade_contas_estados - df_valores_ordenados['Quantidade por Contas'].sum()
        if diferenca_contas != 0 and not df_valores_ordenados.empty:
            idx_max_contas = df_valores_ordenados['Quantidade por Contas'].idxmax()
            df_valores_ordenados.at[idx_max_contas, 'Quantidade por Contas'] += diferenca_contas

        total_reserva_fundo = _truncar_6_casas(df_valores_ordenados['Volume R$/mil'].sum())
        total_cpf_fundo = int(df_valores_ordenados['Quantidade CPFs únicos'].sum())
        total_contas_fundo = int(df_valores_ordenados['Quantidade por Contas'].sum())
        
        df_total_fundo = pd.DataFrame([{
            'Fundo': 'Total Previdência Aberta', 
            'Volume R$/mil': total_reserva_fundo, 
            'Quantidade CPFs únicos': total_cpf_fundo,
            'Quantidade por Contas': total_contas_fundo
        }])
        
        codigos_anbima_dict = {fundo: codigo for fundo, codigo in zip(ORDEM_FUNDOS, CODIGOS_ANBIMA)}
        cnpj_dict = {fundo: cnpj for fundo, cnpj in zip(ORDEM_FUNDOS, CNPJ_FUNDOS)}

        df_valores_ordenados['CÓDIGO ANBIMA'] = df_valores_ordenados['Fundo'].map(codigos_anbima_dict)
        df_valores_ordenados['CNPJ Fundo'] = df_valores_ordenados['Fundo'].map(cnpj_dict)

        df_total_fundo['CÓDIGO ANBIMA'] = ''
        df_total_fundo['CNPJ Fundo'] = ''

        df_valores_por_fundo_final = pd.concat([df_total_fundo, df_valores_ordenados], ignore_index=True)

        df_valores_por_fundo_final = df_valores_por_fundo_final[['CNPJ Fundo', 'Fundo', 'CÓDIGO ANBIMA', 'Volume R$/mil', 'Quantidade CPFs únicos', 'Quantidade por Contas']]
        df_valores_por_fundo_final.rename(columns={'Fundo': 'Nome do Fundo'}, inplace=True)

        # --- 3. PROCESSAMENTO DA TABELA CAPTAÇÃO LÍQUIDA ---
        entrada_mil = saida_mil = None
        resumo_prev = None
        if caminho_prev:
            df_prev = pd.read_excel(caminho_prev)
            df_prev.columns = [str(c).strip() for c in df_prev.columns]
            faltantes_prev = [c for c in COLUNAS_PREV if c not in df_prev.columns]
            if faltantes_prev:
                print(f"ERRO: As seguintes colunas não foram encontradas na Prev Movimentação: {', '.join(faltantes_prev)}")
                return False

            # Mês de referência = mês anterior à data de corte (01/11/2026 -> 10/2026)
            data_ref_prev = (data_limite or datetime.now().date()) - relativedelta(months=1)
            df_prev['_data'] = pd.to_datetime(df_prev['Data de Movimentacao'], dayfirst=True, errors='coerce')
            qtd_prev_total = len(df_prev)
            qtd_prev_sem_data = int(df_prev['_data'].isna().sum())
            df_prev = df_prev[
                (df_prev['_data'].dt.month == data_ref_prev.month) & (df_prev['_data'].dt.year == data_ref_prev.year)
            ].copy()
            df_prev['_valor'] = _para_numero(df_prev['Valor Movimento'])
            df_prev['_mov'] = df_prev['Movimento'].astype(str).str.strip().str.upper()

            mov_entrada = df_prev['_mov'].isin(MOVIMENTOS_ENTRADA)
            mov_saida = df_prev['_mov'].isin(MOVIMENTOS_SAIDA)
            entrada_rs = round(float(df_prev.loc[mov_entrada, '_valor'].sum()), 2)
            saida_rs = round(float(df_prev.loc[mov_saida, '_valor'].sum()), 2)
            # Mesma unidade das outras abas: R$/mil, 6 casas
            entrada_mil = _truncar_6_casas(entrada_rs / 1000)
            saida_mil = _truncar_6_casas(saida_rs / 1000)
            resumo_prev = {
                'mes': data_ref_prev.strftime('%m/%Y'), 'total': qtd_prev_total, 'sem_data': qtd_prev_sem_data,
                'no_mes': len(df_prev), 'qtd_entrada': int(mov_entrada.sum()), 'qtd_saida': int(mov_saida.sum()),
                'entrada_rs': entrada_rs, 'saida_rs': saida_rs,
                'por_mov': df_prev.groupby('_mov')['_valor'].agg(['count', 'sum']),
            }

        df_captacao = pd.DataFrame([{
            'Agrupamento de Produto': 'Previdência Aberta',
            'Produto': 'Previdência Aberta',
            'Segmento': 'Varejo Tradicional',
            'Entrada': entrada_mil,
            'Saida': saida_mil
        }])

        # --- 4. NOVA ABA: DETALHAMENTO DOS CLIENTES ---
        # Banco e Conta vêm da PPRVEIMPLN, cruzados pelo certificado.
        df_detalhamento = df_filtrado[['Tipo de Contribuicao', 'Banco', 'Conta Corrente', 'CPF', 'Reserva']].copy()

        # ID da linha: Banco + Conta Corrente + CPF/CNPJ
        df_agrupado_detalhe = df_detalhamento.groupby(
            ['Banco', 'Conta Corrente', 'CPF'],
            as_index=False
        )['Reserva'].sum()
        df_agrupado_detalhe = df_agrupado_detalhe[df_agrupado_detalhe['Reserva'].round(2) != 0]
        # Saldo em R$/mil com 6 casas, igual à aba DETALHE DO ATIVO (R$ 18.442,50 -> 18,442500).
        # Os valores de origem têm centavos, então /1000 é exato em 5 casas (nada se perde).
        df_agrupado_detalhe['Reserva'] = (df_agrupado_detalhe['Reserva'] / 1000).round(6)

        df_agrupado_detalhe = df_agrupado_detalhe[df_agrupado_detalhe['Reserva'] != 0].reset_index(drop=True)

        df_agrupado_detalhe.rename(columns={
            'CPF': 'CPF / CNPJ',
            'Reserva': 'SALDO EM PREVIDÊNCIA NO ÚLTIMO DIA ÚTIL DO MÊS DE REFERÊNCIA'
        }, inplace=True)

        df_detalhamento = df_agrupado_detalhe[[
            'Banco',
            'Conta Corrente',
            'CPF / CNPJ', 
            'SALDO EM PREVIDÊNCIA NO ÚLTIMO DIA ÚTIL DO MÊS DE REFERÊNCIA'
        ]].copy()

        colunas_id = ['Banco', 'Conta Corrente', 'CPF / CNPJ']
        ids_repetidos = int(df_detalhamento.duplicated(subset=colunas_id).sum())
        total_detalhamento = round(float(df_detalhamento['SALDO EM PREVIDÊNCIA NO ÚLTIMO DIA ÚTIL DO MÊS DE REFERÊNCIA'].sum()) * 1000, 2)
        total_reserva = round(float(df_filtrado['Reserva'].sum()), 2)
        total_volume_uf = round(total_soma_reserva_estados * 1000, 2)

        # --- GERAR NOME DE ARQUIVO E SALVAR ---
        if data_limite:
            data_para_nome = data_limite - relativedelta(months=1)
            mes_ano_nome = data_para_nome.strftime("%m_%Y")
        else:
            data_atual = datetime.now()
            data_para_nome = data_atual - relativedelta(months=1)
            mes_ano_nome = data_para_nome.strftime("%m_%Y")
        
        if saida is not None:
            # No sistema: a planilha vai para a memória (e o usuário baixa) - não salva em pasta.
            nome_arquivo_saida = f"ANBIMA_{mes_ano_nome}.xlsx"
            caminho_saida = nome_arquivo_saida
            destino_excel = saida
        else:
            diretorio_entrada = os.path.dirname(caminho_relatorio)
            nome_arquivo_saida = f"ANBIMA_{mes_ano_nome}.xlsx"
            caminho_saida = os.path.join(diretorio_entrada, nome_arquivo_saida)

            contador = 1
            while os.path.exists(caminho_saida):
                nome_arquivo_saida = f"ANBIMA_{mes_ano_nome}_{contador}.xlsx"
                caminho_saida = os.path.join(diretorio_entrada, nome_arquivo_saida)
                contador += 1
            destino_excel = caminho_saida

        if resultado is not None:
            resultado['nome_arquivo'] = nome_arquivo_saida

        # Conferência da UF: dos registros sem UF, só os que entraram no processamento (passaram pelos filtros)
        # foram somados em UF_PADRAO. Eles ganham uma aba própria na planilha, para você ver cada um.
        df_sem_uf_proc = df_sem_uf[df_sem_uf.index.isin(df_filtrado.index)].copy()
        df_sem_uf_proc['Reserva'] = df_sem_uf_proc['Reserva'].astype(float)
        qtd_sem_uf_proc = len(df_sem_uf_proc)
        reserva_sem_uf_proc = round(float(df_sem_uf_proc['Reserva'].sum()), 2) if qtd_sem_uf_proc else 0.0
        if resultado is not None:
            resultado['sem_uf'] = {'qtd': qtd_sem_uf_proc, 'reserva': reserva_sem_uf_proc, 'uf_padrao': UF_PADRAO}

        with pd.ExcelWriter(destino_excel, engine='openpyxl') as writer:
            df_agregado_uf.to_excel(writer, sheet_name='VOLUME E CONTAS PF', index=False)
            df_valores_por_fundo_final.to_excel(writer, sheet_name='DETALHE DO ATIVO', index=False)
            df_captacao.to_excel(writer, sheet_name='CAPTAÇÃO LÍQUIDA', index=False)
            df_detalhamento.to_excel(writer, sheet_name='DETALHAMENTO DOS CLIENTES', index=False)
            if qtd_sem_uf_proc:
                df_aba_sem_uf = df_sem_uf_proc.rename(columns={'Reserva': 'Reserva (R$)'})
                df_aba_sem_uf['Data de contratacao'] = df_aba_sem_uf['Data de contratacao'].apply(
                    lambda d: d.strftime('%d/%m/%Y') if d is not None and not pd.isna(d) else '')
                df_aba_sem_uf['Atribuído a'] = ESTADOS_FORMATADOS[UF_PADRAO]
                df_aba_sem_uf.to_excel(writer, sheet_name='SEM UF (ATRIBUÍDOS AO ES)', index=False)

            workbook = writer.book

            for ws_name in workbook.sheetnames:
                ws = workbook[ws_name]
                ajustar_largura_colunas(ws)
                
                if ws_name in ['VOLUME E CONTAS PF', 'DETALHE DO ATIVO', 'DETALHAMENTO DOS CLIENTES']:
                    formatar_negrito_linha(ws, 2 if ws_name != 'DETALHAMENTO DOS CLIENTES' else 1)
                else:
                    formatar_negrito_linha(ws, 1)

                formatar_colunas_numero(ws)

        print("\n" + "="*80)
        print(f"PROCESSAMENTO CONCLUÍDO!")
        print("="*80)
        print(f"- Foram processados {len(df_filtrado)} registros (após data e dados bancários).")
        
        if data_limite:
            print(f"- Data de corte aplicada: {data_limite.strftime('%d/%m/%Y')}")
            print(f"- Nome do arquivo baseado no mês anterior: {data_para_nome.strftime('%m/%Y')}")
        else:
            print("- Filtro padrão aplicado (removido mês atual)")
            print(f"- Nome do arquivo baseado no mês anterior: {data_para_nome.strftime('%m/%Y')}")
        
        print("\n- Arquivo Excel único gerado com sucesso contendo as 4 abas:")
        print("  1. VOLUME E CONTAS PF")
        print("  2. DETALHE DO ATIVO")
        print("  3. CAPTAÇÃO LÍQUIDA")
        print("  4. DETALHAMENTO DOS CLIENTES (Saldo pela Reserva, agrupado por conta e CPF)")

        print("\n- Conferência da aba DETALHAMENTO DOS CLIENTES (calculada, sem ajuste):")
        print(f"  Soma dos saldos da aba (x 1000) ...: R$ {total_detalhamento:,.2f}")
        print(f"  Soma da Reserva (processada) ......: R$ {total_reserva:,.2f}")
        print(f"  Total Previdência Aberta (x 1000) .: R$ {total_volume_uf:,.2f}")
        print(f"  Linhas (IDs) na aba ...............: {len(df_detalhamento)}")
        print(f"  IDs repetidos (Banco+Conta+CPF) .....: {ids_repetidos}")
        print(f"  Contas na aba VOLUME E CONTAS PF ..: {total_quantidade_contas_estados}")
        print(f"  Contas na aba DETALHE DO ATIVO ....: {total_contas_fundo}")
        print(f"  CPFs únicos nas abas (UF / Ativo) .: {total_contagem_cpf_estados} / {total_cpf_fundo}")
        print(f"  CPFs únicos na aba DETALHAMENTO ...: {df_detalhamento['CPF / CNPJ'].nunique()}")
        if total_quantidade_contas_estados == total_contas_fundo == len(df_detalhamento):
            print("  CONTAS: OK - as 3 abas batem.")
        else:
            print("  CONTAS: ATENÇÃO - quantidade de contas diferente entre as abas.")
        if ids_repetidos == 0 and abs(total_detalhamento - total_reserva) < 0.01 and abs(total_detalhamento - total_volume_uf) < 0.01:
            print("  RESULTADO: OK - valores batem e cada ID aparece uma única vez.")
        else:
            print("  RESULTADO: ATENÇÃO - há diferença; confira os números acima.")

        print("\n- CAPTAÇÃO LÍQUIDA (Prev Movimentação):")
        if resumo_prev is None:
            print("  Prev Movimentação não informada: Entrada e Saída ficaram em branco.")
        else:
            print(f"  Mês de referência (anterior à data de corte) .: {resumo_prev['mes']}")
            print(f"  Linhas da planilha / do mês ..................: {resumo_prev['total']} / {resumo_prev['no_mes']}")
            for mov, linha in resumo_prev['por_mov'].iterrows():
                marca = 'Entrada' if mov in MOVIMENTOS_ENTRADA else ('Saída' if mov in MOVIMENTOS_SAIDA else 'ignorado')
                print(f"    {mov:<4} {int(linha['count']):>6} linhas  R$ {linha['sum']:>16,.2f}  ({marca})")
            print(f"  Entrada (APL + TEE) ..........: R$ {resumo_prev['entrada_rs']:,.2f}  ->  {entrada_mil:,.6f} R$/mil")
            print(f"  Saída (RES + TES) ............: R$ {resumo_prev['saida_rs']:,.2f}  ->  {saida_mil:,.6f} R$/mil")
            if resumo_prev['no_mes'] == 0:
                print("  ATENÇÃO: nenhuma movimentação encontrada no mês de referência.")
            if resumo_prev['sem_data']:
                print(f"  ATENÇÃO: {resumo_prev['sem_data']} linhas com Data de Movimentacao inválida (ignoradas).")

        print("\n- Cruzamento com a PPRVEIMPLN (pelo CERTIFICADO) e dados bancários:")
        print(f"  Registros do Relatório Cliente (após data) .: {qtd_apos_data}")
        print(f"  Processados (com saldo) ....................: {len(df_filtrado)}")
        print(f"    Boleto (CARNÊ - BOLETO COBRANÇA) .........: {qtd_boleto}")
        print(f"    Conta corrente (DÉBITO CONTA-CORRENTE) ...: {qtd_conta_corrente}")
        print(f"  NÃO processados - sem dados bancários ......: {qtd_sem_dados_bancarios} "
              f"(R$ {reserva_sem_dados_bancarios:,.2f})")
        print(f"  NÃO processados - saldo zero ...............: {qtd_registros_saldo_zero} registros "
              f"({qtd_contas_saldo_zero} contas com Reserva somando R$ 0,00)")
        print(f"  NÃO processados - certificado fora da PPRVEIMPLN: {qtd_sem_certificado_pp} "
              f"(R$ {reserva_sem_certificado_pp:,.2f})")
        if qtd_cert_repetido_pp:
            print(f"  ATENÇÃO: {qtd_cert_repetido_pp} certificados repetidos na PPRVEIMPLN (usada a 1ª ocorrência).")
        if qtd_outro_tipo:
            print(f"  ATENÇÃO: {qtd_outro_tipo} linhas com tipo de contribuição não reconhecido "
                  f"(mantidas, pois têm dados bancários): {', '.join(tipos_outros)}")

        print("\n- UF e Cidade (aba VOLUME E CONTAS PF) - origem: Relatório Cliente")
        if qtd_uf_padrao:
            print(f"  ATENÇÃO: {qtd_sem_uf_proc} registros processados sem UF válida (R$ {reserva_sem_uf_proc:,.2f}) "
                  f"foram atribuídos a {ESTADOS_FORMATADOS[UF_PADRAO]} - lista na aba 'SEM UF (ATRIBUÍDOS AO ES)'. "
                  f"(No arquivo de origem há {qtd_uf_padrao} registros sem UF, contando os que ficaram fora pelos filtros.)")

        fundos_sem_cadastro = [
            f for f in df_valores_por_fundo_final['Nome do Fundo'].iloc[1:]
            if not cnpj_dict.get(f) or not codigos_anbima_dict.get(f)
        ]
        if fundos_sem_cadastro:
            print("\n- ATENÇÃO: fundos sem CNPJ e/ou código ANBIMA (preencher CODIGOS_ANBIMA e CNPJ_FUNDOS):")
            for f in fundos_sem_cadastro:
                print(f"  - {f}")
        print(f"\nArquivo gerado: {caminho_saida}")
        print("="*80)
        
        return True

    except FileNotFoundError:
        print("ERRO: Arquivo não encontrado.")
        return False
    except KeyError as e:
        print(f"ERRO: Erro ao processar colunas. Verifique se a planilha possui a coluna '{e}'.")
        return False
    except Exception as e:
        print(f"UMA EXCEÇÃO: {str(e)}")
        return False
    finally:
        if resultado is not None:
            resultado['log'] = '\n'.join(linhas_log)
