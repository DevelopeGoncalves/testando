# ---------------------------------------------------------------------------
# Sincronizacao do card Clientes com os registos de producao (Odonto/Habitacional)
# ---------------------------------------------------------------------------
# Regras combinadas com o Alex:
#
# 1) O CPF/CNPJ e a chave que identifica a pessoa (isso nunca muda). Toda
#    importacao procura o cliente por esse numero antes de qualquer coisa.
# 2) O registo de producao guarda o ID do cadastro em `cliente_cadastro`
#    (Base > Formularios > Clientes) e apenas espelha nome, e-mail, telefones.
# 3) Se a planilha nova trouxer dados diferentes (mudou o e-mail, o sobrenome,
#    o celular...), o cadastro do cliente e ATUALIZADO - nao se cria um cliente
#    repetido para o mesmo CPF/CNPJ.
# 4) O card Clientes e a base: quando o cadastro muda ali, a alteracao desce na
#    hora para todos os registos de producao ligados aquele cliente (ver o
#    signal em core/signals.py). O mesmo vale para a ficha de Vendas (Novo,
#    Base Novo, Renovacao, Endosso): mudou nome/telefone/e-mail na base ou na
#    propria ficha, os dois lados ficam iguais. So muda o CPF/CNPJ que passa a
#    ser outra pessoa (outro vinculo), nao atualiza o que ja existia.

from django.db import IntegrityError, transaction
from validate_docbr import CNPJ, CPF

from django.db.models import Q

from .models import Cliente, RegistroProducao, TipoPessoa, Indicacao, IndicacaoRenovacao, IndicacaoEndosso, TRECHOS_SO_APOLICE
from .odonto import _sem_acento


def somente_digitos(valor):
    """Deixa so os numeros (tira ponto, traco, barra e espaco do CPF/CNPJ)."""
    if valor is None:
        return ''
    return ''.join(c for c in str(valor) if c.isdigit())


def cortar(valor, tamanho):
    """Corta o texto no limite do campo do card Clientes."""
    return str(valor or '').strip()[:tamanho]


def variantes_documento(cpf_cnpj):
    """Formas em que o mesmo CPF/CNPJ pode ter sido gravado no banco.

    Cadastros antigos guardaram o documento formatado (000.000.000-00), por
    isso a busca testa o numero limpo e tambem a mascara.
    """
    documento = somente_digitos(cpf_cnpj)[:14]
    if not documento:
        return []

    variantes = [documento]
    if len(documento) == 11:
        variantes.append(
            f'{documento[:3]}.{documento[3:6]}.{documento[6:9]}-{documento[9:]}'
        )
    elif len(documento) == 14:
        variantes.append(
            f'{documento[:2]}.{documento[2:5]}.{documento[5:8]}/'
            f'{documento[8:12]}-{documento[12:]}'
        )
    return variantes


def documento_canonico(valor, tipo_pessoa=''):
    """A forma única de um CPF (11 dígitos) ou CNPJ (14 dígitos), para nunca duplicar a mesma pessoa.

    As planilhas trazem o mesmo CPF de vários jeitos: com máscara, sem o zero da frente ou com zeros
    a mais ("00011702650731" é o CPF 11702650731). Decide pelo Tipo de Pessoa quando ele veio, confere
    pelo dígito verificador e, se nada resolver, usa o tamanho do número."""
    digitos = somente_digitos(valor)
    significativos = digitos.lstrip('0')
    if not significativos:
        return ''
    if len(significativos) > 14:
        return significativos[:14]
    if len(significativos) > 11:
        return significativos.zfill(14)

    cpf, cnpj = significativos.zfill(11), significativos.zfill(14)
    cpf_ok, cnpj_ok = CPF().validate(cpf), CNPJ().validate(cnpj)
    if cpf_ok != cnpj_ok:
        return cpf if cpf_ok else cnpj
    texto = _sem_acento(tipo_pessoa)
    if texto:
        return cnpj if texto.startswith('PJ') or 'JURID' in texto else cpf
    return cpf if len(digitos) <= 11 else cnpj


def buscar_cliente(cpf_cnpj, tipo_pessoa=''):
    """Devolve o cliente ja cadastrado com aquele CPF/CNPJ (ou None).

    Procura primeiro pela forma certa do numero; depois pelas formas em que cadastros antigos podem
    ter ficado gravados (sem os zeros da frente, ou CPF com zeros a mais)."""
    documento = documento_canonico(cpf_cnpj, tipo_pessoa)
    if not documento:
        return None
    cliente = Cliente.objects.filter(cpf_cnpj__in=variantes_documento(documento)).order_by('id').first()
    if cliente:
        return cliente
    outras = {somente_digitos(cpf_cnpj)[:14], documento.lstrip('0')}
    if len(documento) == 11:
        outras |= {documento.zfill(n) for n in (12, 13, 14)}
    outras.discard(documento)
    # "000" + CPF tambem poderia ser o CNPJ de uma empresa: cadastro de Pessoa Juridica nao serve aqui
    candidatos = Cliente.objects.filter(cpf_cnpj__in=outras).select_related('tipo_pessoa').order_by('id')
    for c in candidatos:
        if documento_canonico(c.cpf_cnpj, c.tipo_pessoa.tipo_pessoa if c.tipo_pessoa else '') == documento:
            return c
    return None


CAMPOS_ENDERECO = (('cep', 9), ('logradouro', 100), ('numero', 10), ('complemento', 60),
                   ('bairro', 60), ('cidade', 60), ('uf', 2))


def _cidade(cidade, uf):
    """Cidade e UF na forma de comparar ("Vitória"/"VITORIA")."""
    return ' '.join(_sem_acento(cidade or '').upper().split()), (uf or '').upper()


def _aplicar_endereco(cliente, endereco, so_vazios=False):
    """Atualiza o endereco do cliente e devolve os campos que mudaram. Campo vazio nao apaga o que ja
    existe, a nao ser quando a pessoa mudou de endereco (outro CEP e outra rua): ai o numero e o
    complemento antigos nao valem mais."""
    novo = {campo: cortar(endereco.get(campo), limite) for campo, limite in CAMPOS_ENDERECO}
    mudou = (not so_vazios and novo['cep'] and novo['logradouro'] and cliente.cep
             and somente_digitos(novo['cep']) != somente_digitos(cliente.cep))
    cidade_antes = _cidade(cliente.cidade, cliente.uf)
    alterados = []
    for campo, valor in novo.items():
        atual = getattr(cliente, campo) or ''
        if valor == atual or (not valor and not mudou) or (so_vazios and atual):
            continue
        setattr(cliente, campo, valor)
        alterados.append(campo)

    # O código IBGE é da cidade: só entra se for da cidade que ficou no cadastro, e o antigo sai se ela mudou
    cidade = _cidade(cliente.cidade, cliente.uf)
    codigo = cortar(endereco.get('codigo_municipio_ibge'), 7)
    if not codigo or _cidade(novo['cidade'], novo['uf']) != cidade:
        codigo = cliente.codigo_municipio_ibge if cidade == cidade_antes or not cidade_antes[0] else ''
    if codigo != cliente.codigo_municipio_ibge:
        cliente.codigo_municipio_ibge = codigo
        alterados.append('codigo_municipio_ibge')
    return alterados


def completar_codigo_ibge(consulta):
    """Só o código IBGE de uma consulta já enviada antes: preenche o cliente que está sem, se a cidade for a mesma."""
    cliente = buscar_cliente(consulta.cnpj, 'Pessoa Jurídica')
    if (cliente and consulta.codigo_municipio_ibge and not cliente.codigo_municipio_ibge
            and _cidade(consulta.cidade, consulta.uf) == _cidade(cliente.cidade, cliente.uf)):
        cliente.codigo_municipio_ibge = consulta.codigo_municipio_ibge
        cliente.save(update_fields=['codigo_municipio_ibge'])


def tipo_pessoa_cliente(cpf_cnpj_digitos, tipo_pessoa_texto=''):
    """Acha o TipoPessoa cadastrado (Fisica / Juridica) para vincular ao cliente."""
    texto = _sem_acento(tipo_pessoa_texto)
    if texto:
        juridica = texto.startswith('PJ') or 'JURID' in texto
    else:
        juridica = len(cpf_cnpj_digitos) > 11
    procura = 'JURID' if juridica else 'FIS'
    for tp in TipoPessoa.objects.all():
        if procura in _sem_acento(tp.tipo_pessoa):
            return tp
    return None


def sincronizar_cliente(cpf_cnpj, nome, nome_social='', celular='', telefone='',
                        email='', tipo_pessoa='', endereco=None, receita_manda_no_nome=False):
    """Acha o cliente pelo CPF/CNPJ, atualiza o que mudou e devolve o cadastro.

    - Sem CPF/CNPJ na linha da planilha nao ha como identificar a pessoa: None.
    - Cliente novo: cadastra e devolve o registo recem-criado.
    - Cliente que ja existe: sobrescreve com os dados da planilha os campos que
      vieram preenchidos e estao diferentes (nome, nome social, celular,
      telefone, e-mail). Campo que veio vazio na planilha nao apaga o que ja
      estava no cadastro.
    - `endereco` (opcional, dict com cep/logradouro/numero/...): no CPF vale o
      que veio agora; no CNPJ quem manda e a Receita, entao so preenche vazio.
    - `receita_manda_no_nome`: CNPJ ja confirmado na Receita mantem a razao
      social de la, em vez do nome que veio na planilha.
    """
    documento = documento_canonico(cpf_cnpj, tipo_pessoa)
    if not documento:
        return None

    novos = {
        'nome': cortar(nome, 150),
        'nome_social': cortar(nome_social, 60),
        'celular': somente_digitos(celular)[:11],
        'telefone': somente_digitos(telefone)[:10],
        'email': cortar(email, 80),
    }

    cliente = buscar_cliente(cpf_cnpj, tipo_pessoa)

    if cliente is None:
        novo = Cliente(
            cpf_cnpj=documento,
            tipo_pessoa=tipo_pessoa_cliente(documento, tipo_pessoa),
            **{**novos, 'nome': novos['nome'] or documento},
        )
        _aplicar_endereco(novo, endereco or {})
        try:
            with transaction.atomic():
                novo.save()
                return novo
        except IntegrityError:
            # Outra linha da mesma planilha acabou de cadastrar esse CPF/CNPJ
            cliente = buscar_cliente(cpf_cnpj, tipo_pessoa)
            if cliente is None:
                return None

    # Ja existia: atualiza so o que veio preenchido e esta diferente
    cnpj = len(documento) == 14
    if receita_manda_no_nome and cnpj and cliente.situacao_cadastral:
        novos.pop('nome')
    alterados = _aplicar_endereco(cliente, endereco or {}, so_vazios=cnpj)
    for campo, valor in novos.items():
        if valor and valor != (getattr(cliente, campo) or ''):
            setattr(cliente, campo, valor)
            alterados.append(campo)

    # Cadastro antigo com o documento formatado: normaliza para so numeros
    if cliente.cpf_cnpj != documento and not Cliente.objects.filter(
        cpf_cnpj=documento
    ).exclude(id=cliente.id).exists():
        cliente.cpf_cnpj = documento
        alterados.append('cpf_cnpj')

    if cliente.tipo_pessoa_id is None:
        tp = tipo_pessoa_cliente(documento, tipo_pessoa)
        if tp:
            cliente.tipo_pessoa = tp
            alterados.append('tipo_pessoa')

    if alterados:
        # O save dispara o signal que espelha a mudanca nos registos de producao
        cliente.save(update_fields=alterados)

    return cliente


def atualizar_cliente_da_receita(consulta, criar=True):
    """Leva para o card Clientes o que a Receita informou de um CNPJ (`ConsultaCnpj`).

    Nunca duplica: acha o cliente pelo CNPJ. Quem ja e cliente recebe razao social, nome fantasia,
    situacao e endereco ATUAIS da Receita; celular, telefone, e-mail e observacoes nao sao tocados e o
    que a Receita nao informou nao apaga nada. Devolve 'criado', 'atualizado', 'sem_mudanca' ou None
    (nao e cliente e `criar` e False)."""
    endereco = {campo: getattr(consulta, campo) for campo, _ in CAMPOS_ENDERECO}
    endereco['codigo_municipio_ibge'] = consulta.codigo_municipio_ibge
    # Rua deduzida so pelo CEP (sem numero) nao e o endereco oficial: so preenche o que esta vazio
    completo = bool(consulta.logradouro and consulta.numero)
    oficiais = {
        'nome': cortar(consulta.razao_social, 150),
        'nome_fantasia': cortar(consulta.nome_fantasia, 60),
        'situacao_cadastral': cortar(consulta.situacao, 40),
    }
    cliente = buscar_cliente(consulta.cnpj, 'Pessoa Jurídica')
    if cliente is None:
        if not criar:
            return None
        cliente = Cliente(cpf_cnpj=consulta.cnpj, tipo_pessoa=tipo_pessoa_cliente(consulta.cnpj, 'Jurídica'),
                          **{**oficiais, 'nome': oficiais['nome'] or consulta.cnpj})
        _aplicar_endereco(cliente, endereco)
        cliente.save()
        return 'criado'

    alterados = _aplicar_endereco(cliente, endereco, so_vazios=not completo)
    for campo, valor in oficiais.items():
        if valor and valor != (getattr(cliente, campo) or ''):
            setattr(cliente, campo, valor)
            alterados.append(campo)
    if cliente.tipo_pessoa_id is None:
        tp = tipo_pessoa_cliente(consulta.cnpj, 'Jurídica')
        if tp:
            cliente.tipo_pessoa = tp
            alterados.append('tipo_pessoa')
    if not alterados:
        return 'sem_mudanca'
    cliente.save(update_fields=alterados)
    return 'atualizado'


def dados_do_cliente(cliente):
    """Como os campos do registo de producao ficam segundo o cadastro (a base)."""
    dados = {
        'cpf_cnpj': (cliente.cpf_cnpj or '')[:50],
        'cliente': (cliente.nome or '')[:200],
        'nome_social': (cliente.nome_social or '')[:200],
        'celular': (cliente.celular or '')[:50],
        'telefone': (cliente.telefone or '')[:50],
        'email': (cliente.email or '')[:150],
    }
    if cliente.tipo_pessoa_id:
        dados['tipo_pessoa'] = (cliente.tipo_pessoa.tipo_pessoa or '')[:50]
    return dados


# Produtos em que o card Clientes só recebe o registro quando ele é enviado para Emitidos: em Importados
# e Pendentes os dados ainda estão sendo tratados. (Consórcio e Banescap: TRECHOS_SO_APOLICE.)
FASES_EM_TRATAMENTO = ['IMPORTADOS', 'PENDENTES']


def so_vai_para_clientes_ao_emitir(agrupamento):
    nome = _sem_acento(getattr(agrupamento, 'agrupamento', '')).lower()
    return any(trecho in nome for trecho in TRECHOS_SO_APOLICE)


def sem_os_em_tratamento(registros):
    """Tira da consulta os registros que ainda não podem tocar no card Clientes (nem ser tocados por ele)."""
    do_fluxo = Q()
    for trecho in TRECHOS_SO_APOLICE:
        do_fluxo |= Q(agrupamento__agrupamento__icontains=trecho)
    return registros.exclude(do_fluxo & Q(fase__in=FASES_EM_TRATAMENTO))


def levar_registro_para_clientes(registro):
    """Cadastra/atualiza o cliente de um registro que acabou de ser emitido, liga os dois e espelha os
    dados no registro (sem salvar o registro: quem chama salva). Devolve o cliente, ou None sem CPF/CNPJ."""
    cliente = sincronizar_cliente(
        cpf_cnpj=registro.cpf_cnpj, nome=registro.cliente, nome_social=registro.nome_social,
        celular=registro.celular, telefone=registro.telefone, email=registro.email,
        tipo_pessoa=registro.tipo_pessoa or '', endereco=(registro.dados_para_clientes or {}),
        receita_manda_no_nome=True)
    registro.cliente_cadastro = cliente
    if cliente:
        for campo, valor in dados_do_cliente(cliente).items():
            setattr(registro, campo, valor)
        registro.dados_para_clientes = None
    return cliente


def propagar_para_registros(cliente):
    """Desce os dados do cadastro para os registos de producao ligados a ele.

    Tambem adota os registos antigos que foram importados antes do vinculo
    existir: quem tem o mesmo CPF/CNPJ e ainda esta sem `cliente_cadastro`
    passa a apontar para este cadastro.
    """
    if cliente is None or cliente.pk is None:
        return 0

    dados = dados_do_cliente(cliente)
    total = sem_os_em_tratamento(RegistroProducao.objects.filter(cliente_cadastro=cliente)).update(**dados)

    variantes = variantes_documento(cliente.cpf_cnpj)
    if variantes:
        total += sem_os_em_tratamento(RegistroProducao.objects.filter(
            cliente_cadastro__isnull=True, cpf_cnpj__in=variantes
        )).update(cliente_cadastro=cliente, **dados)

    return total


def dados_do_cliente_indicacao(cliente):
    """Como os campos da ficha de Vendas (Novo/Renovação/Endosso) ficam segundo
    o cadastro do card Clientes. Essa ficha so tem um telefone (nao separa
    celular de telefone fixo como o card Clientes), por isso usa o celular e,
    na falta dele, o telefone fixo."""
    return {
        'cpf_cliente': (cliente.cpf_cnpj or '')[:18],
        'nome_cliente': (cliente.nome or '')[:150],
        'telefone_cliente': (cliente.celular or cliente.telefone or '')[:20],
        'email_cliente': (cliente.email or '')[:254],
    }


def propagar_para_indicacoes(cliente):
    """Desce os dados do cadastro para as fichas de Vendas (Novo, Base Novo,
    Renovação/Base Renovação, Endosso/Base Endosso) ligadas a este cliente.

    Mesma regra do `propagar_para_registros`: quem ja tem o vinculo recebe os
    dados atualizados; quem tem o mesmo CPF e ainda nao tinha o vinculo (ficha
    antiga, de antes dessa sincronizacao existir) é adotado agora. So o CPF em
    si nunca é sobrescrito por aqui — mudar o CPF na ficha de Vendas é outra
    pessoa, tratado na hora de salvar (ver `sincronizar_cliente` em views.py).
    """
    if cliente is None or cliente.pk is None:
        return 0

    dados = dados_do_cliente_indicacao(cliente)
    variantes = variantes_documento(cliente.cpf_cnpj)
    total = 0

    for Modelo in (Indicacao, IndicacaoRenovacao, IndicacaoEndosso):
        total += Modelo.objects.filter(cliente_cadastro=cliente).update(**dados)
        if variantes:
            total += Modelo.objects.filter(
                cliente_cadastro__isnull=True, cpf_cliente__in=variantes
            ).update(cliente_cadastro=cliente, **dados)

    return total
