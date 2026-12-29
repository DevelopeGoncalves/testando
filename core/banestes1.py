"""Banestes 1: lê o arquivo de clientes do banco (layout em banestes1_layout.py) e envia para o card Clientes.

Os dois trabalhos rodam em segundo plano (LoteBanestes1), em blocos: cada bloco grava junto os clientes e a
posição em que parou, então se o sistema for reiniciado ele continua dali.

Importação: a chave é o código GCB. Arquivo novo cadastra quem não existe e atualiza quem mudou; cadastro com
data de manutenção mais antiga que a da base não sobrescreve o mais novo.

Envio para Clientes: quem não existe é criado. Em quem já existe só entra o que está vazio lá, ou o que o
próprio Banestes 1 tinha gravado e ninguém mexeu; o que foi editado em Clientes fica como está."""
import hashlib
import logging
import os
import re
import threading
import time
import zlib
from datetime import date, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, OperationalError, close_old_connections, connection, transaction
from django.db.models import Case, CharField, Count, F, IntegerField, Q, Value, When
from django.utils import timezone
from validate_docbr import CNPJ, CPF

from .banestes1_layout import CAMPOS, CODIGOS, TAMANHO_LINHA, TITULOS
from .clientes_sync import _cidade, buscar_cliente, cortar, tipo_pessoa_cliente, variantes_documento
from .models import (Cliente, ClienteBanestes1, Indicacao, IndicacaoEndosso, IndicacaoRenovacao, LoteBanestes1,
                     RegistroProducao)
from .odonto import _sem_acento

CLIENTES_POR_BLOCO = 1000
ENVIOS_POR_BLOCO = 300
SEM_SINAL = timedelta(minutes=2)      # processamento sem sinal por mais que isso = sistema reiniciado no meio

logger = logging.getLogger(__name__)
_trava = threading.Lock()
_thread = None


# ---------------------------------------------------------------- Leitura do layout
def _posicoes():
    mapa = {}
    for registro, campos in CAMPOS.items():
        inicio = 0
        for seq, _, tamanho, _ in campos:
            mapa[registro, seq] = (inicio, inicio + tamanho)
            inicio += tamanho
    return mapa


POSICOES = _posicoes()
_CONTROLE = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def _texto(linha, registro, seq):
    """O campo como texto. O arquivo completo traz lixo binário em alguns campos: caractere de controle vira espaço."""
    inicio, fim = POSICOES[registro, seq]
    return _CONTROLE.sub(' ', linha[inicio:fim].decode('latin-1')).strip()


def _digitos(linha, registro, seq):
    """Só aceita campo inteiramente numérico; vazio, zerado ou com lixo devolve ''."""
    valor = _texto(linha, registro, seq)
    return valor if valor.isascii() and valor.isdigit() and valor.strip('0') else ''


def _data(valor):
    try:
        lida = date(int(valor[:4]), int(valor[4:6]), int(valor[6:8])) if len(valor) == 8 else None
    except ValueError:
        return None
    return lida if lida and 1850 <= lida.year <= 2200 else None


def _fone(ddd, numero):
    numero = numero.lstrip('0')
    ddd = ddd.lstrip('0')
    if len(numero) < 8 or len(set(numero)) == 1:
        return ''
    return (ddd if len(ddd) == 2 else '') + numero


def formatar(tipo, valor):
    """O valor de um campo do layout como aparece na ficha ('' = não informado)."""
    if not valor:
        return ''
    if tipo in CODIGOS:
        nome = CODIGOS[tipo].get(valor)
        return nome if nome else ('' if not valor.strip('0') else f'Código {valor}')
    if tipo == 'texto':
        return valor
    if tipo == 'sim_nao':
        return {'S': 'Sim', 'N': 'Não'}.get(valor, valor)
    if tipo == 'documento':
        if not valor.strip('0'):
            return ''
        if valor.isdigit() and (len(valor) == 11 or valor.startswith('000')) and CPF().validate(valor[-11:]):
            d = valor[-11:]
            return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'
        return f'{valor[:2]}.{valor[2:5]}.{valor[5:8]}/{valor[8:12]}-{valor[12:]}' if len(valor) == 14 else valor
    # Daqui para baixo são campos numéricos: zerado é "não informado"
    if not (valor.isascii() and valor.isdigit()) or not valor.strip('0'):
        return ''
    if tipo == 'data':
        lida = _data(valor)
        return lida.strftime('%d/%m/%Y') if lida else ''
    if tipo == 'mesano':
        return f'{valor[:2]}/{valor[2:]}'
    if tipo == 'cep':
        return f'{valor[:5]}-{valor[5:]}'
    if tipo == 'decimal':
        inteiro = f'{int(valor[:-2]):,}'.replace(',', '.')
        return f'{inteiro},{valor[-2:]}'
    if tipo == 'numero':
        return str(int(valor))
    return valor                                     # codigo: mantém os zeros da frente


def compactar(linhas):
    return zlib.compress(b'\n'.join(linha.rstrip(b' ') for linha in linhas))


def descompactar(conteudo):
    return [linha.ljust(TAMANHO_LINHA) for linha in zlib.decompress(bytes(conteudo)).split(b'\n')] if conteudo else []


def ficha(cliente):
    """Todos os dados do cliente, organizados como no layout: [{titulo, itens: [[{campo, valor}]]}]."""
    blocos = {}
    for linha in descompactar(cliente.linhas):
        registro = linha[:2].decode('latin-1')
        campos = []
        for seq, nome, _, tipo in CAMPOS[registro]:
            if tipo in ('interno', 'filler'):
                continue
            valor = formatar(tipo, _texto(linha, registro, seq))
            if valor:
                campos.append({'campo': nome, 'valor': valor})
        blocos.setdefault(registro, []).append(campos)
    return [{'titulo': TITULOS[r], 'itens': itens} for r, itens in sorted(blocos.items())]


def _documento(linha, registro):
    """(documento, situação do envio). CPF vem com três zeros na frente; CNPJ novo pode ter letras."""
    bruto = _texto(linha, registro, '03').upper()
    if registro == '10':
        documento = bruto[3:] if len(bruto) == 14 and bruto.startswith('000') else bruto
        valido = len(documento) == 11 and CPF().validate(documento)
    else:
        documento = bruto
        if re.fullmatch(r'[0-9A-Z]{12}[0-9]{2}', documento) and not documento.isdigit():
            return documento, ClienteBanestes1.COM_LETRAS
        valido = documento.isdigit() and len(documento) == 14 and CNPJ().validate(documento)
    if not documento.strip('0'):
        documento = ''
    return documento, ClienteBanestes1.PENDENTE if valido else ClienteBanestes1.SEM_DOC


def _endereco(linha, registro, seqs):
    """Endereço dos campos indicados, ou None se não veio um de verdade (o banco usa "X" como preenchimento)."""
    cep, rua, numero, complemento, bairro, cidade, uf = seqs
    logradouro = _texto(linha, registro, rua)
    cep = _digitos(linha, registro, cep)
    if len(logradouro) < 2:
        return None
    limpo = {campo: _texto(linha, registro, seq) for campo, seq in
             (('numero', numero), ('complemento', complemento), ('bairro', bairro), ('cidade', cidade), ('uf', uf))}
    for campo in ('complemento', 'bairro'):
        if limpo[campo] == 'X':
            limpo[campo] = ''
    limpo['numero'] = limpo['numero'].lstrip('0')
    if limpo['uf'] not in dict(Cliente.UF_CHOICES):
        limpo['uf'] = ''
    return {'cep': f'{cep[:5]}-{cep[5:]}' if len(cep) == 8 else '', 'logradouro': logradouro, **limpo}


RESIDENCIAL = ('23', '24', '25', '26', '27', '29', '30')
COMERCIAL_PF = ('33', '34', '35', '36', '37', '39', '40')
COMERCIAL_PJ = ('14', '15', '16', '17', '18', '20', '21')
OUTRO_PJ = ('25', '26', '27', '28', '29', '31', '32')


def _principal(linhas):
    linha = linhas[0]
    return linha, linha[:2].decode('latin-1')


def _contatos(linha, registro):
    fisica = registro == '10'
    par = lambda ddd, numero: _fone(_digitos(linha, registro, ddd), _digitos(linha, registro, numero))
    return {'celular': par('47', '48') if fisica else par('39', '40'),
            'telefone': (par('31', '32') or par('41', '42')) if fisica else (par('22', '23') or par('33', '34')),
            'email': _texto(linha, registro, '49' if fisica else '42')}


def _endereco_do_cliente(linha, registro):
    opcoes = (RESIDENCIAL, COMERCIAL_PF) if registro == '10' else (COMERCIAL_PJ, OUTRO_PJ)
    return next((e for e in (_endereco(linha, registro, o) for o in opcoes) if e), None)


def montar(linhas):
    """As colunas de ClienteBanestes1 a partir das linhas de um cliente (None se não tiver código GCB)."""
    linha, registro = _principal(linhas)
    fisica = registro == '10'
    codigo = _digitos(linha, registro, '105' if fisica else '63')
    if not codigo:
        return None
    documento, envio = _documento(linha, registro)
    endereco = _endereco_do_cliente(linha, registro) or {}
    outros = next((li for li in linhas if li[:2] == b'39'), None)
    return {
        'codigo_gcb': int(codigo), 'tipo': '1' if fisica else '2', 'documento': documento, 'envio': envio,
        'nome': _texto(linha, registro, '04'), **_contatos(linha, registro),
        'cidade': endereco.get('cidade', ''), 'uf': endereco.get('uf', ''),
        'classificacao': _texto(outros, '39', '04') if outros else '',
        'status': _texto(outros, '39', '05') if outros else '',
        'data_manutencao': _data(_digitos(linha, registro, '104' if fisica else '62')),
    }


# ---------------------------------------------------------------- Importação do arquivo
def conferir_inicio(pedaco):
    """Mensagem de erro se o começo do arquivo não for o do layout ('' = tudo certo)."""
    primeira = pedaco.split(b'\n', 1)[0].rstrip(b'\r')
    if not re.match(rb'00[0-9]{8}', primeira) or len(primeira) > TAMANHO_LINHA or b'\n' not in pedaco:
        return 'Este arquivo não é do layout do Banestes (a primeira linha deveria começar com 00 e a data).'
    return ''


def conferir_fim(caminho):
    """Lê a linha 99 (totais). Sem ela o arquivo está cortado. Devolve (total, PF, PJ) ou None."""
    with open(caminho, 'rb') as f:
        f.seek(max(0, os.path.getsize(caminho) - 3 * TAMANHO_LINHA))
        ultima = f.read().rstrip(b'\r\n \x1a').rsplit(b'\n', 1)[-1]
    achado = re.match(rb'99([0-9]{8})([0-9]{8})([0-9]{8})', ultima)
    return tuple(int(n) for n in achado.groups()) if achado else None


def _ler_clientes(f, avisos):
    """Percorre o arquivo e devolve (linhas do cliente, posição logo depois dele)."""
    posicao, grupo = f.tell(), []
    while bruta := f.readline():
        inicio, posicao = posicao, posicao + len(bruta)
        linha = bruta.rstrip(b'\r\n')
        registro = linha[:2].decode('latin-1')
        if registro in ('00', '99') or not linha.strip():
            continue
        if registro not in CAMPOS or not 17 < len(linha) <= TAMANHO_LINHA:
            avisos['linhas_invalidas'] = avisos.get('linhas_invalidas', 0) + 1
            continue
        linha = linha.ljust(TAMANHO_LINHA)
        if registro in ('10', '20'):
            if grupo:
                yield grupo, inicio
            grupo = [linha]
        elif grupo and linha[2:17] == grupo[0][2:17]:
            grupo.append(linha)
        else:                                        # complemento de um cliente que não é o que está aberto
            avisos['linhas_invalidas'] = avisos.get('linhas_invalidas', 0) + 1
    if grupo:
        yield grupo, posicao


COLUNAS_ATUALIZADAS = ['tipo', 'documento', 'nome', 'celular', 'telefone', 'email', 'cidade', 'uf', 'classificacao', 'status',
                       'data_manutencao', 'carga_completa', 'novidade', 'lote', 'atualizado_em', 'envio', 'assinatura', 'linhas']


def _comparar_bloco(grupos, lote, resumo):
    """Decide o que fazer com cada cliente do bloco e devolve (novos, alterados), sem gravar."""
    lidos = {}
    for linhas in grupos:
        dados = montar(linhas)
        if dados is None:
            _somar(resumo, 'sem_codigo')
            continue
        lidos[dados['codigo_gcb']] = (dados, linhas)
    base = {c.codigo_gcb: c for c in ClienteBanestes1.objects.filter(codigo_gcb__in=list(lidos)).only(
        'codigo_gcb', 'assinatura', 'data_manutencao', 'carga_completa', 'linhas')}
    novos, alterados, agora = [], [], timezone.now()
    for codigo, (dados, linhas) in lidos.items():
        atual = base.get(codigo)
        if atual and lote.carga_completa:
            # O arquivo completo não traz todos os registros (fontes pagadoras, veículos...): mantém os que já temos
            vieram = {li[:2] for li in linhas}
            linhas = linhas + [li for li in descompactar(atual.linhas) if li[:2] not in vieram and li[:2] not in (b'10', b'20')]
        assinatura = hashlib.sha1(b'\n'.join(sorted(linhas))).hexdigest()
        if atual and atual.assinatura == assinatura:
            _somar(resumo, 'sem_mudanca')
            continue
        if atual and dados['data_manutencao'] and atual.data_manutencao:
            mesma_data = dados['data_manutencao'] == atual.data_manutencao
            if dados['data_manutencao'] < atual.data_manutencao or (mesma_data and lote.carga_completa and not atual.carga_completa):
                _somar(resumo, 'mais_antigos')
                continue
        registro = ClienteBanestes1(**dados, carga_completa=lote.carga_completa, lote=lote, atualizado_em=agora,
                                    assinatura=assinatura, linhas=compactar(linhas),
                                    novidade=ClienteBanestes1.ALTERADO if atual else ClienteBanestes1.NOVO)
        (alterados if atual else novos).append(registro)
    _somar(resumo, 'novos', len(novos))
    _somar(resumo, 'alterados', len(alterados))
    return novos, alterados


def _somar(resumo, chave, qtd=1):
    resumo[chave] = resumo.get(chave, 0) + qtd


def _gravar(operacao):
    """Roda a gravação de um bloco; se o banco estiver ocupado com outra pessoa, espera e tenta de novo."""
    for tentativa in range(8):
        try:
            with transaction.atomic():
                return operacao()
        except OperationalError as e:
            if 'locked' not in str(e).lower() or tentativa == 7:
                raise
            time.sleep(1 + tentativa)


def _marcar(lote, **campos):
    for campo, valor in campos.items():
        setattr(lote, campo, valor)
    lote.batimento = timezone.now()
    lote.save(update_fields=[*campos, 'batimento'])


def importar(lote):
    totais = conferir_fim(lote.caminho)
    with open(lote.caminho, 'rb') as f:
        f.seek(lote.posicao)
        # As contagens só valem depois de gravado o bloco (senão contariam em dobro ao continuar)
        resumo, bloco = dict(lote.resumo), []
        leitor = _ler_clientes(f, resumo)

        def fechar(posicao):
            novos, alterados = _comparar_bloco(bloco, lote, resumo)
            _somar(resumo, 'lidos', len(bloco))

            def gravar():
                ClienteBanestes1.objects.bulk_create(novos, batch_size=250)
                ClienteBanestes1.objects.bulk_create(alterados, batch_size=250, update_conflicts=True,
                                                     unique_fields=['codigo_gcb'], update_fields=COLUNAS_ATUALIZADAS)
                _marcar(lote, posicao=posicao, resumo=dict(resumo))
            _gravar(gravar)
            bloco.clear()

        posicao = lote.posicao
        for linhas, posicao in leitor:
            bloco.append(linhas)
            if len(bloco) >= CLIENTES_POR_BLOCO:
                fechar(posicao)
        fechar(posicao)
    marcar_repetidos()
    if totais and totais[0] != resumo.get('lidos', 0):
        return f'O arquivo informa {totais[0]} clientes, mas foram lidos {resumo.get("lidos", 0)}. Confira com o banco.'
    return ''


# ---------------------------------------------------------------- Colunas da tela (filtro tipo Excel, também usado no envio)
VAZIO = '-'                            # como a tela mostra um campo em branco
VALORES_NA_LISTA = 300
TIPOS_NOMES = {'1': 'Física', '2': 'Jurídica'}
NOMES = {'tipo': TIPOS_NOMES, 'classificacao': CODIGOS['CLASSIFICACAO'], 'status': CODIGOS['STATUS'],
         'envio': dict(ClienteBanestes1.ENVIO_CHOICES)}
COLUNAS = ('codigo_gcb', 'documento', 'tipo', 'nome', 'celular', 'telefone', 'email', 'cidade', 'uf', 'classificacao', 'status',
           'data_manutencao', 'novidade', 'envio')


def com_nomes(consulta, ultima):
    """Acrescenta as colunas que a tela mostra por extenso (status_nome...), para ordenar e filtrar pelo que se vê."""
    nomes = {f'{campo}_nome': Case(*[When(**{campo: codigo}, then=Value(nome)) for codigo, nome in opcoes.items()],
                                   default=F(campo), output_field=CharField()) for campo, opcoes in NOMES.items()}
    nomes['novidade_nome'] = Case(When(lote_id=ultima or 0, novidade=ClienteBanestes1.NOVO, then=Value('Novo')),
                                  When(lote_id=ultima or 0, novidade=ClienteBanestes1.ALTERADO, then=Value('Alterado')),
                                  default=Value(''), output_field=CharField())
    return consulta.annotate(**nomes)


def campo_da_coluna(coluna):
    return f'{coluna}_nome' if coluna in NOMES or coluna == 'novidade' else coluna


def mostrar(coluna, valor):
    """O valor como aparece na tela."""
    if valor in (None, ''):
        return VAZIO
    if coluna == 'data_manutencao':
        return valor.strftime('%d/%m/%Y')
    return ClienteBanestes1(documento=valor).documento_formatado if coluna == 'documento' else str(valor)


def _do_que_mostra(coluna, texto):
    """O caminho de volta: do texto da tela para o valor do banco."""
    if texto == VAZIO:
        return None if coluna == 'data_manutencao' else ''
    if coluna == 'data_manutencao':
        partes = texto.split('/')
        return _data(''.join(reversed(partes)))
    if coluna == 'codigo_gcb':
        return int(texto) if texto.isascii() and texto.isdigit() and len(texto) < 19 else None
    return re.sub(r'[.\-/]', '', texto) if coluna == 'documento' else texto


def _contem(consulta, coluna, texto):
    """"Buscar na lista": quem tem o texto na coluna."""
    if coluna == 'data_manutencao':
        datas = consulta.order_by().values_list(coluna, flat=True).distinct()
        return Q(data_manutencao__in=[d for d in datas if d and texto in mostrar(coluna, d)])
    if coluna in ('documento', 'celular', 'telefone'):
        texto = re.sub(r'[.\-/()\s]', '', texto)
    elif coluna in ('nome', 'cidade'):
        texto = _sem_acento(texto)                    # o arquivo do banco vem sem acento
    return Q(**{f'{campo_da_coluna(coluna)}__icontains': texto})


def filtrar(consulta, filtros):
    """`filtros`: {'lote': última importação, 'colunas': {coluna: {'valores': [...]} ou {'contem': '', 'exceto': [...]}}}."""
    consulta = com_nomes(consulta, filtros.get('lote'))
    for coluna, filtro in (filtros.get('colunas') or {}).items():
        campo = campo_da_coluna(coluna)

        def estes(textos):
            valores = [_do_que_mostra(coluna, texto) for texto in textos]
            return Q(**{f'{campo}__in': [v for v in valores if v is not None]}) | (
                Q(**{f'{campo}__isnull': True}) if None in valores and coluna == 'data_manutencao' else Q(pk__in=[]))
        if 'valores' in filtro:
            consulta = consulta.filter(estes(filtro['valores']))
            continue
        if filtro.get('contem'):
            consulta = consulta.filter(_contem(consulta, coluna, filtro['contem']))
        if filtro.get('exceto'):
            consulta = consulta.exclude(estes(filtro['exceto']))
    return consulta


def ordenar(consulta, coluna='', decrescente=False):
    """Sem ordem escolhida: por nome, com os cadastros sem nome de verdade (vazio, "0000"...) no fim."""
    if coluna not in COLUNAS:
        return consulta.order_by(Case(When(nome__gte='A', then=0), default=1, output_field=IntegerField()), 'nome', 'id')
    sinal = '-' if decrescente else ''
    return consulta.order_by(sinal + campo_da_coluna(coluna), sinal + 'id')


def valores_da_coluna(coluna, busca, filtros):
    """Os valores para marcar no filtro da coluna, entre as linhas que passam nos filtros das OUTRAS colunas."""
    outras = {c: f for c, f in (filtros.get('colunas') or {}).items() if c != coluna}
    consulta = filtrar(ClienteBanestes1.objects.all(), {**filtros, 'colunas': outras})
    if busca:
        consulta = consulta.filter(_contem(consulta, coluna, busca))
    campo = campo_da_coluna(coluna)
    achados = list(consulta.order_by(campo).values_list(campo, flat=True).distinct()[:VALORES_NA_LISTA + 1])
    return [mostrar(coluna, v) for v in achados[:VALORES_NA_LISTA]], len(achados) > VALORES_NA_LISTA


def ultima_importacao():
    return LoteBanestes1.objects.filter(tipo=LoteBanestes1.IMPORTACAO, status=LoteBanestes1.CONCLUIDO).order_by('-id').first()


# ---------------------------------------------------------------- Envio para o card Clientes
ENDERECO = ('cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'uf')


def dados_para_clientes(registro_banestes):
    """O que vai para o card Clientes, já no formato e no tamanho dos campos de lá (só o que veio preenchido).

    Responsável, sócios, cônjuge e imóveis não vão: no arquivo completo esses campos vêm com valores fixos de
    teste (a mesma pessoa em todos). "Outros / União estável" também não: não dá para saber qual dos dois é."""
    linhas = descompactar(registro_banestes.linhas)
    linha, registro = _principal(linhas)
    contatos = _contatos(linha, registro)
    try:
        validate_email(contatos['email'])
    except ValidationError:
        contatos['email'] = ''
    nome = _texto(linha, registro, '04')              # há cadastros com "0000" no lugar do nome
    dados = {'nome': cortar(nome, 150) if any(ch.isalpha() for ch in nome) else '', 'celular': contatos['celular'][:11],
             'telefone': contatos['telefone'] if len(contatos['telefone']) <= 10 else '', 'email': contatos['email']}
    if registro == '10':
        dados.update({
            'nome_social': _texto(linha, registro, '05'),
            'data_nascimento': _data(_digitos(linha, registro, '12')),
            'sexo': {'1': 'M', '2': 'F'}.get(_texto(linha, registro, '11'), ''),
            'estado_civil': {'1': 'SOLTEIRO', '2': 'CASADO', '3': 'SEPARADO', '4': 'VIUVO', '5': 'DIVORCIADO'}.get(
                _texto(linha, registro, '17'), ''),
            'nome_mae': _texto(linha, registro, '16'),
        })
        if _texto(linha, registro, '06') == '1':      # só a carteira de identidade é RG
            dados['rg'] = _texto(linha, registro, '07').lstrip('0')
            if dados['rg']:
                dados['orgao_emissor'] = '/'.join(p for p in (_texto(linha, registro, '10'), _texto(linha, registro, '09')) if p)
        fontes = sorted((li for li in linhas if li[:2] == b'12'), key=lambda li: _texto(li, '12', '06') != '1')
        if fontes:
            dados['profissao'] = cortar(_texto(fontes[0], '12', '08'), 60)
    else:
        dados['nome_fantasia'] = _texto(linha, registro, '05')
        dados['data_abertura'] = _data(_digitos(linha, registro, '12')) or _data(_digitos(linha, registro, '09'))
        mercantil = next((li for li in linhas if li[:2] == b'21'), None)
        if mercantil:                                 # "Demais" da Receita junta médio e grande: não dá para escolher
            dados['porte'] = {'1': 'ME', '2': 'EPP'}.get(_texto(mercantil, '21', '33'), '')
    return {k: v for k, v in dados.items() if v}, _endereco_do_cliente(linha, registro) or {}


def _igual(a, b):
    return str(a or '') == str(b or '')


def _completar(cliente, dados, endereco, enviado):
    """Aplica no cliente o que pode entrar (vazio lá, ou gravado antes pelo Banestes e não mexido). Devolve os campos."""
    alterados = []
    for campo, valor in dados.items():
        atual = getattr(cliente, campo)
        if not _igual(valor, atual) and (not atual or (campo in enviado and _igual(atual, enviado[campo]))):
            setattr(cliente, campo, valor)
            alterados.append(campo)
    # O endereço entra inteiro ou não entra, para não misturar a rua de um com o número de outro
    if endereco:
        livre = not any(getattr(cliente, c) for c in ENDERECO)
        intacto = 'logradouro' in enviado and all(_igual(getattr(cliente, c), enviado.get(c)) for c in ENDERECO)
        if (livre or intacto) and any(not _igual(getattr(cliente, c), endereco[c]) for c in ENDERECO):
            cidade_antes = _cidade(cliente.cidade, cliente.uf)
            for c in ENDERECO:
                setattr(cliente, c, endereco[c])
            alterados += ENDERECO
            if cliente.codigo_municipio_ibge and _cidade(cliente.cidade, cliente.uf) != cidade_antes:
                cliente.codigo_municipio_ibge = ''    # o código é da cidade antiga
                alterados.append('codigo_municipio_ibge')
    return alterados


def _principais(documentos):
    """Para cada CPF/CNPJ, qual cadastro vale: o mais atualizado (data da última manutenção no banco).
    Na mesma data, o que está válido no banco; depois, o de código maior."""
    melhores = {}
    for c in ClienteBanestes1.objects.filter(documento__in=documentos).values('id', 'documento', 'status', 'data_manutencao', 'codigo_gcb'):
        nota = (c['data_manutencao'] or date.min, c['status'] in ('V', 'VA', 'VD', 'VR', 'VS'), c['codigo_gcb'])
        if c['documento'] not in melhores or nota > melhores[c['documento']][0]:
            melhores[c['documento']] = (nota, c['id'])
    return {documento: id_ for documento, (_, id_) in melhores.items()}


def marcar_repetidos():
    """Deixa "A transferir" só o cadastro mais atualizado de cada CPF/CNPJ; os outros ficam como repetidos."""
    situacoes = (ClienteBanestes1.PENDENTE, ClienteBanestes1.REPETIDO)
    documentos = list(ClienteBanestes1.objects.exclude(documento='').order_by().values('documento').annotate(
        q=Count('id')).filter(q__gt=1).values_list('documento', flat=True))
    for i in range(0, len(documentos), 500):
        parte = documentos[i:i + 500]
        principais = list(_principais(parte).values())

        def gravar():
            base = ClienteBanestes1.objects.filter(documento__in=parte)
            base.filter(envio=situacoes[0]).exclude(id__in=principais).update(envio=situacoes[1])
            base.filter(envio=situacoes[1], id__in=principais).update(envio=situacoes[0])
        _gravar(gravar)


def _formas(documento):
    """Todas as formas em que `buscar_cliente` acha esse documento (com máscara, sem os zeros da frente...)."""
    formas = {*variantes_documento(documento), documento.lstrip('0')}
    return formas | {documento.zfill(n) for n in (12, 13, 14)} if len(documento) == 11 else formas


def _ja_usados(modelo, campo, formas):
    return set(modelo.objects.filter(**{f'{campo}__in': formas}).values_list(campo, flat=True))


def enviar_bloco(registros, resumo, em_massa=True):
    """Envia um bloco de ClienteBanestes1 para Clientes. Chamar dentro de uma transação."""
    agora = timezone.now()
    documentos = {r.documento for r in registros}
    principais = _principais(documentos)
    # Outro cadastro do mesmo CPF/CNPJ que já tinha ido e agora ficou para trás: este mais novo assume o lugar dele
    substituidos = {c.documento: c for c in ClienteBanestes1.objects.filter(documento__in=documentos, envio=ClienteBanestes1.ENVIADO)
                    if principais.get(c.documento) != c.id}
    formas = {d: _formas(d) for d in documentos}
    todas = set().union(*formas.values()) if formas else set()
    cadastrados = _ja_usados(Cliente, 'cpf_cnpj', todas)
    # Quem já tem produção ou venda precisa do save() normal, que liga esses registros ao cliente novo
    com_historico = _ja_usados(RegistroProducao, 'cpf_cnpj', todas)
    for modelo in (Indicacao, IndicacaoRenovacao, IndicacaoEndosso):
        com_historico |= _ja_usados(modelo, 'cpf_cliente', todas)
    tipos = {'1': tipo_pessoa_cliente('', 'Física'), '2': tipo_pessoa_cliente('', 'Jurídica')}
    novos = []
    for r in registros:
        r.enviado_em = agora
        if principais.get(r.documento) != r.id:
            r.envio, r.enviado_em = ClienteBanestes1.REPETIDO, None
            _somar(resumo, 'repetidos')
            continue
        dados, endereco = dados_para_clientes(r)
        cliente = buscar_cliente(r.documento, 'Física' if r.tipo == '1' else 'Jurídica') if formas[r.documento] & cadastrados else None
        if cliente is None:
            cliente = Cliente(cpf_cnpj=r.documento, tipo_pessoa=tipos[r.tipo], **{'nome': r.documento, **dados}, **endereco)
            if em_massa and not formas[r.documento] & com_historico:
                novos.append(cliente)
            else:
                cliente.save()
            _somar(resumo, 'criados')
        else:
            anterior = substituidos.get(r.documento)
            alterados = _completar(cliente, dados, endereco, r.enviado or (anterior.enviado if anterior else {}))
            if cliente.tipo_pessoa_id is None and tipos[r.tipo]:
                cliente.tipo_pessoa = tipos[r.tipo]
                alterados.append('tipo_pessoa')
            if alterados:
                cliente.save(update_fields=alterados)
            _somar(resumo, 'atualizados' if alterados else 'sem_mudanca')
        r.envio = ClienteBanestes1.ENVIADO
        r.enviado = {c: str(v) for c, v in {**dados, **endereco}.items() if _igual(getattr(cliente, c), v)}
    ClienteBanestes1.objects.filter(id__in=[c.id for c in substituidos.values()]).update(envio=ClienteBanestes1.REPETIDO, enviado={})
    Cliente.objects.bulk_create(novos, batch_size=250)
    ClienteBanestes1.objects.bulk_update(registros, ['envio', 'enviado_em', 'enviado'], batch_size=100)


def a_enviar(filtros):
    consulta = ClienteBanestes1.objects.filter(envio=ClienteBanestes1.PENDENTE)
    if filtros.get('ids'):
        return consulta.filter(id__in=filtros['ids'])
    return filtrar(consulta, filtros)


def enviar(lote):
    marcar_repetidos()
    while True:
        ids = list(a_enviar(lote.filtros).filter(id__gt=lote.posicao).order_by('id').values_list('id', flat=True)[:ENVIOS_POR_BLOCO])
        if not ids:
            return ''
        antes = dict(lote.resumo)

        def gravar(em_massa=True):                    # tudo é lido de novo aqui: o bloco pode ser repetido
            resumo = dict(antes)
            enviar_bloco(list(ClienteBanestes1.objects.filter(id__in=ids).order_by('id')), resumo, em_massa)
            _somar(resumo, 'lidos', len(ids))
            _marcar(lote, posicao=ids[-1], resumo=resumo)
        try:
            _gravar(gravar)
        except IntegrityError:                        # alguém cadastrou um desses clientes neste instante
            _gravar(lambda: gravar(em_massa=False))
        time.sleep(0.02)                              # deixa os outros usuários gravarem entre um bloco e outro


# ---------------------------------------------------------------- Trabalhador em segundo plano
def _parados():
    return Q(status=LoteBanestes1.NA_FILA) | Q(status=LoteBanestes1.PROCESSANDO, batimento__lt=timezone.now() - SEM_SINAL)


def garantir_worker():
    """Liga o trabalhador (nesta aplicação) se houver trabalho esperando e ele ainda não estiver rodando."""
    global _thread
    with _trava:
        if (_thread and _thread.is_alive()) or not LoteBanestes1.objects.filter(_parados()).exists():
            return
        _thread = threading.Thread(target=_laco, name='banestes1', daemon=True)
        _thread.start()


def _reservar():
    """Um trabalho por vez no sistema todo, mesmo com vários processos do servidor."""
    if LoteBanestes1.objects.filter(status=LoteBanestes1.PROCESSANDO, batimento__gte=timezone.now() - SEM_SINAL).exists():
        return None
    id_ = LoteBanestes1.objects.filter(_parados()).order_by('id').values_list('id', flat=True).first()
    if id_ and LoteBanestes1.objects.filter(_parados(), id=id_).update(status=LoteBanestes1.PROCESSANDO, batimento=timezone.now()):
        return LoteBanestes1.objects.get(id=id_)
    return None


def processar(lote):
    try:
        mensagem = importar(lote) if lote.tipo == LoteBanestes1.IMPORTACAO else enviar(lote)
        status = LoteBanestes1.CONCLUIDO
    except Exception:
        logger.exception('Banestes 1: falha no processamento %s', lote.pk)
        status, mensagem = LoteBanestes1.ERRO, 'O processamento parou por um erro. O que já foi gravado continua; tente de novo.'
    _gravar(lambda: _marcar(lote, status=status, mensagem=mensagem, concluido_em=timezone.now()))
    if lote.caminho:                                  # o arquivo tem dados pessoais: não fica guardado
        try:
            os.remove(lote.caminho)
        except OSError:
            pass


def _laco():
    try:
        close_old_connections()
        while lote := _reservar():
            processar(lote)
    except Exception:
        logger.exception('Banestes 1: trabalhador interrompido')
    finally:
        connection.close()


def pasta_temp():
    pasta = settings.BASE_DIR / 'anexos' / 'banestes1'
    os.makedirs(pasta, exist_ok=True)
    return pasta
