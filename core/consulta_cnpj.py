"""Consulta de CNPJ na BrasilAPI (gratuita, dados abertos da Receita Federal).

Usada no cadastro de Clientes: ao digitar um CNPJ que ainda não existe no sistema, os dados da
empresa vêm preenchidos. A consulta é feita pelo servidor (não pelo navegador). Não existe API
gratuita equivalente para CPF - os dados de pessoa física continuam sendo digitados à mão.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request

URL_BRASILAPI_CNPJ = 'https://brasilapi.com.br/api/cnpj/v1/{cnpj}'
TIMEOUT_SEGUNDOS = 8


class ConsultaCnpjErro(Exception):
    """Falha na consulta; a mensagem pode ser mostrada para a pessoa."""


class ConsultaCnpjNaoEncontrado(ConsultaCnpjErro):
    """A Receita não tem esse CNPJ."""


class ConsultaCnpjLimite(ConsultaCnpjErro):
    """A API gratuita pediu para esperar (limite de consultas)."""


def _buscar_json(cnpj):
    pedido = urllib.request.Request(URL_BRASILAPI_CNPJ.format(cnpj=cnpj),
                                    headers={'Accept': 'application/json', 'User-Agent': 'integra-banescor'})
    try:
        with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            raise ConsultaCnpjNaoEncontrado('CNPJ não encontrado na Receita Federal.')
        if e.code == 429:
            raise ConsultaCnpjLimite('Limite de consultas da API atingido. Aguardando para continuar.')
        raise ConsultaCnpjErro('Consulta da Receita indisponível no momento. Preencha os dados manualmente.')
    except ConsultaCnpjErro:
        raise
    except Exception:
        raise ConsultaCnpjErro('Consulta da Receita indisponível no momento. Preencha os dados manualmente.')


def _texto(valor, limite):
    return re.sub(r'\s+', ' ', str(valor or '')).strip()[:limite]


def _porte(dados):
    if dados.get('opcao_pelo_mei'):
        return 'MEI'
    desc = (dados.get('descricao_porte') or '').upper()
    if 'MICRO' in desc:
        return 'ME'
    if 'PEQUENO' in desc:
        return 'EPP'
    return ''


URL_VIACEP = 'https://viacep.com.br/ws/{cep}/json/'
URL_RECEITAWS = 'https://receitaws.com.br/v1/cnpj/{cnpj}'
INTERVALO_RECEITAWS = 21  # a ReceitaWS gratuita aceita 3 consultas por minuto
_trava_receitaws = threading.Lock()
_ultima_receitaws = 0.0


def _buscar_viacep(cep8):
    pedido = urllib.request.Request(URL_VIACEP.format(cep=cep8), headers={'Accept': 'application/json', 'User-Agent': 'integra-banescor'})
    with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as resp:
        return json.loads(resp.read().decode('utf-8'))


def _buscar_receitaws(cnpj):
    pedido = urllib.request.Request(URL_RECEITAWS.format(cnpj=cnpj), headers={'Accept': 'application/json', 'User-Agent': 'integra-banescor'})
    with urllib.request.urlopen(pedido, timeout=TIMEOUT_SEGUNDOS) as resp:
        return json.loads(resp.read().decode('utf-8'))


def completar_endereco_por_receitaws(campos, cnpj, esperar):
    """Empresário individual/MEI: a BrasilAPI (dados abertos) vem sem logradouro, número e complemento.
    A ReceitaWS (também gratuita) costuma trazê-los. Só entra quando o logradouro está vazio e só
    preenche o que estiver vazio. esperar=True (fila em segundo plano) respeita o limite de 3 consultas
    por minuto; esperar=False (tela de cadastro) não espera: se ainda estiver no intervalo, nem tenta."""
    global _ultima_receitaws
    if campos.get('logradouro'):
        return False
    with _trava_receitaws:
        faltam = INTERVALO_RECEITAWS - (time.time() - _ultima_receitaws)
        if faltam > 0:
            if not esperar:
                return False
            time.sleep(faltam)
        _ultima_receitaws = time.time()
        try:
            d = _buscar_receitaws(cnpj)
        except Exception:
            return False
    if not isinstance(d, dict) or str(d.get('status', '')).upper() == 'ERROR' or not d.get('logradouro'):
        return False
    campos['logradouro'] = _texto(d.get('logradouro'), 100)
    for chave, rws, lim in (('numero', 'numero', 10), ('complemento', 'complemento', 60), ('bairro', 'bairro', 60),
                            ('cidade', 'municipio', 60), ('uf', 'uf', 2)):
        if not campos.get(chave) and d.get(rws):
            campos[chave] = _texto(d.get(rws), lim)
    cep = re.sub(r'\D', '', str(d.get('cep') or ''))
    if not campos.get('cep') and len(cep) == 8:
        campos['cep'] = cep[:5] + '-' + cep[5:]
    return True


def completar_endereco_por_cep(campos):
    """Último recurso: se ainda não há logradouro mas existe CEP, a rua vem da ViaCEP (Correios).
    Só preenche o que está vazio; número e complemento não existem nessa fonte. Falhas são ignoradas.
    Devolve True se usou a ViaCEP."""
    cep = re.sub(r'\D', '', campos.get('cep') or '')
    if campos.get('logradouro') or len(cep) != 8:
        return False
    try:
        d = _buscar_viacep(cep)
    except Exception:
        return False
    if not isinstance(d, dict) or d.get('erro') or not d.get('logradouro'):
        return False
    campos['logradouro'] = _texto(d.get('logradouro'), 100)
    for chave, via in (('bairro', 'bairro'), ('cidade', 'localidade'), ('uf', 'uf')):
        if not campos.get(chave) and d.get(via):
            campos[chave] = _texto(d.get(via), 60 if chave != 'uf' else 2)
    return True


def completar_endereco(campos, cnpj, esperar=False):
    """BrasilAPI -> ReceitaWS (número e complemento) -> ViaCEP (rua). Devolve o texto de observação
    com as fontes usadas ('' se tudo veio da BrasilAPI)."""
    if completar_endereco_por_receitaws(campos, cnpj, esperar):
        return 'Endereço complementado pela ReceitaWS (a BrasilAPI veio sem logradouro).'
    if completar_endereco_por_cep(campos):
        return 'Logradouro obtido pelo CEP (ViaCEP). Número e complemento não informados pela Receita.'
    return ''


def _codigo(valor, tamanho):
    """Código numérico (município) como texto com zeros à esquerda; vazio se a API não trouxe."""
    digitos = re.sub(r'\D', '', str(valor if valor is not None else ''))
    return digitos.zfill(tamanho)[-tamanho:] if digitos and int(digitos) > 0 else ''


def mapear_dados(dados):
    """Converte a resposta da BrasilAPI nos campos do cadastro de Cliente."""
    logradouro = ' '.join(x for x in [_texto(dados.get('descricao_tipo_de_logradouro'), 20), _texto(dados.get('logradouro'), 100)] if x)
    cep = re.sub(r'\D', '', str(dados.get('cep') or ''))
    telefone = re.sub(r'\D', '', str(dados.get('ddd_telefone_1') or ''))[:10]
    socios = dados.get('qsa') or []
    resp = socios[0] if socios else {}
    return {
        'nome': _texto(dados.get('razao_social'), 150),
        'nome_fantasia': _texto(dados.get('nome_fantasia'), 60),
        'data_abertura': _texto(dados.get('data_inicio_atividade'), 10),
        'porte': _porte(dados),
        'atividade': _texto(dados.get('cnae_fiscal_descricao'), 80),
        'cep': (cep[:5] + '-' + cep[5:8]) if len(cep) == 8 else cep,
        'logradouro': _texto(logradouro, 100),
        'numero': _texto(dados.get('numero'), 10),
        'complemento': _texto(dados.get('complemento'), 60),
        'bairro': _texto(dados.get('bairro'), 60),
        'cidade': _texto(dados.get('municipio'), 60),
        'uf': _texto(dados.get('uf'), 2).upper(),
        'codigo_municipio_ibge': _codigo(dados.get('codigo_municipio_ibge'), 7),
        'telefone': telefone,
        'email': _texto(dados.get('email'), 80).lower(),
        'responsavel_nome': _texto(resp.get('nome_socio'), 60),
        'responsavel_cargo': _texto(resp.get('qualificacao_socio'), 40),
    }


def consultar_cnpj(cnpj, esperar=False):
    """cnpj: 14 dígitos. Devolve (campos_do_cliente, situacao_cadastral)."""
    dados = _buscar_json(cnpj)
    campos = mapear_dados(dados)
    completar_endereco(campos, cnpj, esperar=esperar)
    return campos, _texto(dados.get('descricao_situacao_cadastral'), 40)


def consultar_dados_base(cnpj):
    """Para a base Consulta CNPJ: só o que a API realmente trouxe (campo ausente fica vazio, nada é
    inventado). Levanta ConsultaCnpjNaoEncontrado / ConsultaCnpjLimite / ConsultaCnpjErro."""
    d = _buscar_json(cnpj)
    base = mapear_dados(d)
    observacao = completar_endereco(base, cnpj, esperar=True)
    return {
        'razao_social': _texto(d.get('razao_social'), 200),
        'nome_fantasia': _texto(d.get('nome_fantasia'), 200),
        'situacao': _texto(d.get('descricao_situacao_cadastral'), 40),
        'logradouro': base['logradouro'],
        'numero': base['numero'],
        'complemento': base['complemento'],
        'bairro': base['bairro'],
        'cep': base['cep'],
        'cidade': base['cidade'],
        'uf': base['uf'],
        'codigo_municipio_ibge': _codigo(d.get('codigo_municipio_ibge'), 7),
        '_observacao': observacao,
    }
