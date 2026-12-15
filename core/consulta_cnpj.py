"""Consulta de CNPJ na BrasilAPI (gratuita, dados abertos da Receita Federal).

Usada no cadastro de Clientes: ao digitar um CNPJ que ainda não existe no sistema, os dados da
empresa vêm preenchidos. A consulta é feita pelo servidor (não pelo navegador). Não existe API
gratuita equivalente para CPF - os dados de pessoa física continuam sendo digitados à mão.
"""
import json
import re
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


def mapear_dados(dados):
    """Converte a resposta da BrasilAPI nos campos do cadastro de Cliente."""
    logradouro = ' '.join(x for x in [_texto(dados.get('descricao_tipo_de_logradouro'), 20), _texto(dados.get('logradouro'), 100)] if x)
    cep = re.sub(r'\D', '', str(dados.get('cep') or ''))
    telefone = re.sub(r'\D', '', str(dados.get('ddd_telefone_1') or ''))[:10]
    socios = dados.get('qsa') or []
    resp = socios[0] if socios else {}
    return {
        'nome': _texto(dados.get('razao_social'), 60),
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
        'telefone': telefone,
        'email': _texto(dados.get('email'), 80).lower(),
        'responsavel_nome': _texto(resp.get('nome_socio'), 60),
        'responsavel_cargo': _texto(resp.get('qualificacao_socio'), 40),
    }


def consultar_cnpj(cnpj):
    """cnpj: 14 dígitos. Devolve (campos_do_cliente, situacao_cadastral)."""
    dados = _buscar_json(cnpj)
    return mapear_dados(dados), _texto(dados.get('descricao_situacao_cadastral'), 40)


def consultar_dados_base(cnpj):
    """Para a base Consulta CNPJ: só o que a API realmente trouxe (campo ausente fica vazio, nada é
    inventado). Levanta ConsultaCnpjNaoEncontrado / ConsultaCnpjLimite / ConsultaCnpjErro."""
    d = _buscar_json(cnpj)
    base = mapear_dados(d)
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
    }
