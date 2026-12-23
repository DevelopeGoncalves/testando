"""Financeiro > Extrato Consórcio e Extrato Banescap (mesmas regras; cada um com a sua tabela).

Processamentos > "Extrato Consórcio": importa a planilha (só com Importados vazio). A pessoa escolhe as DUAS
colunas da chave, o campo da Produção que cada uma representa, e a coluna de valores, cuja soma é conferida com
a linha de total da planilha (essa linha não entra).
Formulários > "Extrato Consórcio Base": Importados -> Pendentes -> Pagos / Não Pagos. A separação é automática:
chave encontrada nos Emitidos do Consórcio (Produção) = pago; não encontrada = não pago; duplicado fica em Pendentes."""
import datetime
import os
import re
import uuid
from collections import Counter
from decimal import Decimal, InvalidOperation

import openpyxl

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_POST
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font

from .auditoria import registrar_auditoria_backend
from .clientes_sync import buscar_cliente, documento_canonico
from .models import ExtratoConsorcio, RegistroProducao
from .produtos_espelho import PRODUTOS
from .views import _texto_comparavel
from .views_consorcio import (EXTENSOES, TAMANHO_MAX, _abas, _ler, _ler_bruto, _letra,
                              _sugerir_linha_cabecalho)

SITUACOES = dict(ExtratoConsorcio.SITUACOES)     # iguais nos dois produtos
SLUGS = {'importados': 'IMPORTADOS', 'pendentes': 'PENDENTES', 'nao-pagos': 'NAO_PAGOS', 'pagos': 'PAGOS'}
# Colunas de data de cada card: (título, campo). A última é a do filtro por data.
# `enviado_em` guarda quando o registro entrou em Pagos, ou seja, a data do pagamento.
DATAS_DO_CARD = {
    'NAO_PAGOS': [('Importado em', 'importado_em')],
    'PAGOS': [('Importado em', 'importado_em'), ('Pagamento em', 'enviado_em')],
}

# Campos da Produção (Consórcio) com que uma coluna da chave pode ser comparada: nome -> (rótulo, caminho no banco)
CAMPOS_PRODUCAO = {
    'documento': ('Documento', 'documento'),
    'cpf_cnpj': ('CPF / CNPJ', 'cpf_cnpj'),
    'cliente': ('Cliente', 'cliente'),
    'seguradora': ('Seguradora', 'seguradora__seguradora'),
    'grupo_ramo': ('Grupo/Ramo', 'grupo_ramo__grupo_e_ramo'),
    'tipo_documento': ('Tipo Documento', 'tipo_documento__tipo_documento'),
}
PARAMETROS = ('aba', 'linha', 'coluna1', 'coluna2', 'campo1', 'campo2', 'coluna_valor')
SO_DUPLICADO = 'nenhum'      # opção da tela: a coluna não existe na Produção


def _nivel(user, campo):
    if user.is_superuser:
        return 3
    return int(getattr(getattr(user, 'perfil', None), campo, 0) or 0)


def _negado(request):
    messages.error(request, 'Acesso Negado.')
    return redirect('home')


def _pasta_temp(cfg):
    pasta = settings.BASE_DIR / 'anexos' / f'extrato_{cfg.chave}_tmp'
    os.makedirs(pasta, exist_ok=True)
    return pasta


def _caminho(cfg, user, token):
    """Planilha guardada entre a escolha das colunas e a importação (só a do próprio usuário)."""
    if not token.startswith(f'{user.id}-') or not token.replace('-', '').isalnum():
        return None
    return next((str(_pasta_temp(cfg) / (token + e)) for e in EXTENSOES if (_pasta_temp(cfg) / (token + e)).exists()), None)


def _contexto(cfg):
    """Nome do produto e endereços usados pelas três telas."""
    return {'linha_produto': cfg, **{f'rota_{n}': f'extrato_{cfg.chave}_{n}'
                                     for n in ('importacao', 'colunas', 'importar', 'painel', 'lista', 'exportar')}}


def montar_chave(valor1, valor2):
    """Maiúsculas/minúsculas e espaços sobrando não criam chave "diferente"."""
    return '|'.join(' '.join(str(v).split()).upper()[:200] for v in (valor1, valor2))


def ler_valor(texto):
    """"1.234,56", "R$ 10,00", "1234.56", "(5,00)" ou "-5" em Decimal; o que não é número devolve None."""
    t = re.sub(r'[R$\s\u00a0]', '', str(texto or ''))
    negativo = t.startswith('(') and t.endswith(')')
    t = t.strip('()')
    if ',' in t and t.rfind(',') > t.rfind('.'):
        t = t.replace('.', '').replace(',', '.')      # 1.234,56
    elif ',' in t or t.count('.') > 1:
        t = t.replace(',', '') if ',' in t else t.replace('.', '')
    if not re.fullmatch(r'[-+]?\d*\.?\d+(E[-+]?\d+)?', t, re.I):
        return None
    try:
        v = Decimal(t)
    except InvalidOperation:
        return None
    return -v if negativo else v


def comparavel(campo, valor):
    """O valor da planilha e o da Produção na mesma forma: sem acento, pontuação nem zeros à esquerda."""
    if campo == 'cpf_cnpj':
        return documento_canonico(valor)
    return re.sub(r'[^A-Z0-9]', '', _texto_comparavel(str(valor or ''))).lstrip('0')


def chave_comparavel(campo1, valor1, campo2, valor2):
    """A chave usada para achar duplicados: o mesmo CPF/CNPJ ou Documento escrito de outro jeito (com máscara,
    zeros na frente, traço) é a mesma linha, do mesmo modo que na comparação com a Produção."""
    partes = [comparavel(c, v) or v if c in CAMPOS_PRODUCAO else v for c, v in ((campo1, valor1), (campo2, valor2))]
    return montar_chave(*partes)


def linha_de_total(linhas, col1, col2, col_valor):
    """Posição da linha que soma o total (a última com valor), ou None se a planilha não tiver.

    É o total quando falta uma das chaves, quando a chave é a própria palavra "Total" ou quando o valor é a
    soma das linhas de cima. Uma última linha que é registro de verdade não se encaixa e é importada."""
    com_valor = [(i, ler_valor(d[col_valor])) for i, d in enumerate(linhas)]
    com_valor = [(i, v) for i, v in com_valor if v is not None]
    if not com_valor:
        return None
    pos, total = com_valor[-1]
    chaves = (linhas[pos][col1], linhas[pos][col2])
    acima = [v for i, v in com_valor[:-1] if linhas[i][col1] and linhas[i][col2]]
    eh_total = (not all(chaves)
                or any(re.fullmatch(r'(SUB)?\s*TOTAL(\s+GERAL)?\s*:?', _texto_comparavel(c)) for c in chaves)
                or (len(acima) > 1 and abs(sum(acima) - total) < Decimal('0.01')))
    return pos if eh_total else None


# Colunas que o cruzamento acrescenta à planilha, na ordem em que aparecem na tela e no Excel
COLUNAS_CRUZAMENTO = ['Cruzamento', 'CPF / CNPJ', 'Tipo de Pessoa', 'Cliente', 'Nome Social', 'Celular', 'Telefone',
                      'E-mail', 'CEP', 'Endereço', 'Número', 'Complemento', 'Bairro', 'Cidade', 'UF']


def _documento_de(registro):
    """O valor da chave que a pessoa disse ser o Documento."""
    for campo, valor in ((registro.campo1, registro.valor1), (registro.campo2, registro.valor2)):
        if campo == 'documento':
            return comparavel('documento', valor)
    return ''


def _dados_do_sistema(emitido, cliente):
    """Dados do cliente para um registro encontrado: o cadastro (card Clientes) manda; o Emitido completa."""
    def pega(do_cadastro, do_registro=''):
        return (getattr(cliente, do_cadastro, '') if cliente else '') or do_registro or ''

    tipo = cliente.tipo_pessoa.tipo_pessoa if cliente and cliente.tipo_pessoa else emitido.tipo_pessoa
    documento = cliente.documento_formatado if cliente and cliente.cpf_cnpj else emitido.cpf_cnpj
    valores = ['Encontrado', documento, tipo, pega('nome', emitido.cliente), pega('nome_social', emitido.nome_social),
               pega('celular', emitido.celular), pega('telefone', emitido.telefone), pega('email', emitido.email),
               pega('cep'), pega('logradouro'), pega('numero'), pega('complemento'), pega('bairro'), pega('cidade'), pega('uf')]
    return {titulo: str(v or '') for titulo, v in zip(COLUNAS_CRUZAMENTO, valores)}


def cruzar(cfg, registros):
    """Procura o Documento de cada registro nos Emitidos do Consórcio e grava os dados do cliente nele.
    Devolve quantos foram encontrados."""
    registros = list(registros)
    documentos = {_documento_de(r) for r in registros} - {''}
    emitidos = {}
    consulta = (RegistroProducao.objects
                .filter(agrupamento=cfg.agrupamento(), agrupamento__isnull=False, fase__iexact='EMITIDOS')
                .select_related('cliente_cadastro__tipo_pessoa').order_by('id'))
    for e in consulta.iterator():
        chave = comparavel('documento', e.documento)
        # Documento repetido em Emitidos: vale o mais novo que tenha CPF/CNPJ
        if chave in documentos and (e.cpf_cnpj or chave not in emitidos or not emitidos[chave].cpf_cnpj):
            emitidos[chave] = e

    dados, achados = {}, 0
    for r in registros:
        chave = _documento_de(r)
        emitido = emitidos.get(chave)
        if emitido is None:
            r.cruzamento = {'Cruzamento': 'Não encontrado'}
            continue
        if chave not in dados:
            cliente = emitido.cliente_cadastro or buscar_cliente(emitido.cpf_cnpj, emitido.tipo_pessoa or '')
            dados[chave] = _dados_do_sistema(emitido, cliente)
        r.cruzamento = dados[chave]
        achados += 1
    cfg.Extrato.objects.bulk_update(registros, ['cruzamento'], batch_size=200)
    return achados


def _data_br(momento):
    return timezone.localtime(momento).strftime('%d/%m/%Y %H:%M') if momento else ''


def _tabela(registros, situacao):
    """(títulos, linhas) da planilha original, na mesma ordem, seguida das colunas do cruzamento.
    Cada linha é (registro, [(valor, é_a_coluna_de_valores)]). As datas do card vêm primeiro."""
    datas = DATAS_DO_CARD.get(situacao, [])
    originais = list(dict.fromkeys(c for r in registros for c in r.dados))
    extras = [c for c in COLUNAS_CRUZAMENTO if any(c in r.cruzamento for r in registros)]
    # Se a planilha já tem uma coluna com o mesmo nome (ex.: "Cliente"), a do sistema ganha "(sistema)"
    usados = {c.strip().upper() for c in originais}
    titulos = [t for t, _ in datas] + originais + [f'{c} (sistema)' if c.upper() in usados else c for c in extras]
    linhas = []
    for r in registros:
        celulas = [(_data_br(getattr(r, campo)), False) for _, campo in datas]
        celulas += [(r.valor, True) if c == r.coluna_valor and r.valor is not None else (r.dados.get(c, ''), False)
                    for c in originais]
        celulas += [(r.cruzamento.get(c, ''), False) for c in extras]
        linhas.append((r, celulas))
    return titulos, linhas


def _registros_do_card(cfg, request, situacao):
    """Registros do card, já com o filtro por data (?data=AAAA-MM-DD) nos cards Pagos / Não Pagos.
    Devolve (registros, data escolhida, datas disponíveis)."""
    registros = cfg.Extrato.objects.filter(situacao=situacao)
    if situacao not in DATAS_DO_CARD:
        return registros, '', []
    campo = DATAS_DO_CARD[situacao][-1][1]
    datas = sorted({timezone.localtime(d).date() for d in registros.exclude(**{f'{campo}__isnull': True})
                    .values_list(campo, flat=True)}, reverse=True)
    escolhida = request.GET.get('data', '')
    if escolhida == 'sem-data':
        registros = registros.filter(**{f'{campo}__isnull': True})
    elif escolhida:
        try:
            dia = datetime.date.fromisoformat(escolhida)
        except ValueError:
            escolhida = ''
        else:
            registros = registros.filter(**{f'{campo}__date': dia})
    return registros, escolhida, datas


@login_required
def exportar(request, slug, produto='consorcio'):
    """A mesma planilha que foi importada (as linhas deste card), com as colunas do cruzamento a mais."""
    cfg = PRODUTOS[produto]
    situacao = SLUGS.get(slug)
    if _nivel(request.user, 'fin_form') < 2 or not situacao:
        return _negado(request)
    consulta, escolhida, _ = _registros_do_card(cfg, request, situacao)
    registros = list(consulta)
    if not registros:
        messages.warning(request, 'Não há registos neste card para exportar.')
        return redirect(f'extrato_{cfg.chave}_lista', slug)

    titulos, linhas = _tabela(registros, situacao)
    livro = openpyxl.Workbook()
    aba = livro.active
    aba.title = SITUACOES[situacao]

    def escrever(n, coluna, valor, eh_valor):
        if eh_valor:
            aba.cell(n, coluna, float(valor)).number_format = '#,##0.00'
            return
        texto = ILLEGAL_CHARACTERS_RE.sub('', str(valor)).removesuffix(' 00:00:00')
        celula = aba.cell(n, coluna, texto)
        celula.data_type = 's'      # sempre texto: mantém zeros à esquerda e nunca vira fórmula

    for i, titulo in enumerate(titulos, 1):
        escrever(1, i, titulo, False)
        aba.cell(1, i).font = Font(bold=True)
        aba.column_dimensions[_letra(i - 1)].width = max(14, min(40, len(titulo) + 4))
    colunas_valor = {}
    for n, (_, celulas) in enumerate(linhas, 2):
        for i, (valor, eh_valor) in enumerate(celulas, 1):
            escrever(n, i, valor, eh_valor)
            if eh_valor:
                colunas_valor[i] = colunas_valor.get(i, Decimal(0)) + valor
    ultima = len(linhas) + 2
    for i, soma in colunas_valor.items():
        escrever(ultima, i, soma, True)
        aba.cell(ultima, i).font = Font(bold=True)
    if colunas_valor and 1 not in colunas_valor:
        escrever(ultima, 1, 'TOTAL', False)
        aba.cell(ultima, 1).font = Font(bold=True)
    aba.freeze_panes = 'A2'

    resposta = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    sufixo = f'_{escolhida}' if escolhida else ''
    resposta['Content-Disposition'] = f'attachment; filename="extrato_{cfg.chave}_{slug}{sufixo}.xlsx"'
    livro.save(resposta)
    registrar_auditoria_backend(usuario=request.user, acao="Exportou",
                                detalhe=f'Extrato {cfg.nome}: {len(linhas)} registos de {SITUACOES[situacao]}')
    return resposta


def _parametros(cfg):
    return dict(cfg.ParametrosExtrato.objects.values_list('campo', 'valor'))


@login_required
def importacao(request, produto='consorcio'):
    cfg = PRODUTOS[produto]
    nivel = _nivel(request.user, f'fin_proc_extrato_{cfg.chave}')
    if nivel == 0:
        return _negado(request)
    return render(request, 'core/financeiro/processamentos/extrato_consorcio.html', {
        'pode_importar': nivel >= 2,
        **_contexto(cfg),
        'importados': cfg.Extrato.objects.filter(situacao='IMPORTADOS').count(),
        'campos_producao': [(nome, rotulo) for nome, (rotulo, _) in CAMPOS_PRODUCAO.items()],
        'so_duplicado': SO_DUPLICADO,
    })


@login_required
@require_POST
def colunas(request, produto='consorcio'):
    """Recebe a planilha (ou o token, ao trocar aba/linha do cabeçalho) e devolve a prévia e as colunas."""
    cfg = PRODUTOS[produto]
    if _nivel(request.user, f'fin_proc_extrato_{cfg.chave}') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    arq = request.FILES.get('arquivo')
    if arq:
        ext = os.path.splitext(arq.name)[1].lower()
        if ext not in EXTENSOES:
            return JsonResponse({'ok': False, 'erro': 'Envie uma planilha Excel (.xlsx, .xls) ou CSV.'}, status=400)
        if arq.size > TAMANHO_MAX:
            return JsonResponse({'ok': False, 'erro': 'A planilha passa de 60 MB. Divida em partes.'}, status=400)
        token = f'{request.user.id}-{uuid.uuid4().hex}'
        caminho = str(_pasta_temp(cfg) / (token + ext))
        with open(caminho, 'wb') as f:
            for parte in arq.chunks():
                f.write(parte)
    else:
        token = request.POST.get('token', '')
        caminho = _caminho(cfg, request.user, token)
        if not caminho:
            return JsonResponse({'ok': False, 'erro': 'A planilha não foi encontrada. Escolha de novo.'}, status=400)

    padrao = _parametros(cfg)
    abas = _abas(caminho)
    aba = next((a for a in (request.POST.get('aba'), padrao.get('aba')) if a in abas), abas[0])
    try:
        bruto = _ler_bruto(caminho, aba)
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha. Confira se o arquivo está íntegro.'}, status=400)
    # A linha salva só vale ao abrir o arquivo; trocando de aba, a tela manda vazio e a linha é sugerida
    linha_txt = request.POST.get('linha', padrao.get('linha', '') if aba == padrao.get('aba') else '').strip()
    linha = int(linha_txt) if linha_txt.isdigit() and int(linha_txt) > 0 else _sugerir_linha_cabecalho(bruto)
    largura = min(bruto.shape[1], 14)
    resposta = {
        'ok': True, 'token': token, 'abas': abas, 'aba': aba, 'linha': linha, 'padrao': padrao,
        'letras': [_letra(i) for i in range(largura)],
        'previa': [{'n': i + 1, 'celulas': [str(v)[:40] for v in bruto.iloc[i, :largura].tolist()]}
                   for i in range(min(40, len(bruto)))],
        'linhas': 0, 'colunas': [], 'aviso': '',
    }
    try:
        df = _ler(caminho, aba, linha)
        resposta['linhas'] = len(df)
        resposta['colunas'] = [{'nome': c, 'exemplos': [str(v) for v in df[c].tolist() if str(v).strip()][:3]} for c in df.columns]
    except ValueError:
        resposta['aviso'] = 'Essa aba não tem dados nessa linha. Escolha outra aba ou outra linha de cabeçalho.'
    return JsonResponse(resposta)


@login_required
@require_POST
def importar(request, produto='consorcio'):
    def erro(texto):
        return JsonResponse({'ok': False, 'erro': texto}, status=400)

    cfg = PRODUTOS[produto]
    if _nivel(request.user, f'fin_proc_extrato_{cfg.chave}') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    if cfg.Extrato.objects.filter(situacao='IMPORTADOS').exists():
        return erro('O card "Importados" já possui registros. Envie-os para Pendentes ou apague-os antes de importar outra planilha.')
    caminho = _caminho(cfg, request.user, request.POST.get('token', ''))
    if not caminho:
        return erro('A planilha não foi encontrada. Escolha de novo.')
    escolhas = {p: request.POST.get(p, '').strip() for p in PARAMETROS}
    try:
        df = _ler(caminho, escolhas['aba'], int(escolhas['linha']) if escolhas['linha'].isdigit() else 1)
    except Exception:
        return erro('Não consegui ler a planilha com essa aba e linha de cabeçalho.')
    col1, col2, col_valor = escolhas['coluna1'], escolhas['coluna2'], escolhas['coluna_valor']
    if not {col1, col2, col_valor} <= set(df.columns) or len({col1, col2, col_valor}) < 3:
        return erro('Escolha as duas colunas da chave e a coluna de valores (três colunas diferentes).')
    campos = [escolhas['campo1'], escolhas['campo2']]
    if any(c not in CAMPOS_PRODUCAO and c != SO_DUPLICADO for c in campos):
        return erro('Informe a que campo da Produção cada chave corresponde.')
    campos = ['' if c == SO_DUPLICADO else c for c in campos]
    if 'documento' not in campos or campos[0] == campos[1]:
        return erro('Uma das chaves precisa ser o Documento (é com ele que se faz o cruzamento), e as duas não podem apontar para o mesmo campo.')

    linhas = [{c: str(v).strip() for c, v in zip(df.columns, valores)} for valores in df.itertuples(index=False, name=None)]
    linhas = [d for d in linhas if any(d.values())]
    pos_total = linha_de_total(linhas, col1, col2, col_valor)
    total_planilha = ler_valor(linhas[pos_total][col_valor]) if pos_total is not None else None

    arquivo = os.path.basename(request.POST.get('arquivo', ''))[:255]
    novos, sem_chave, sem_valor = [], 0, 0
    for i, dados in enumerate(linhas):
        if i == pos_total:
            continue
        if not dados[col1] or not dados[col2]:
            sem_chave += 1
            continue
        valor = ler_valor(dados[col_valor])
        sem_valor += valor is None
        novos.append(cfg.Extrato(
            chave=chave_comparavel(campos[0], dados[col1], campos[1], dados[col2]), coluna1=col1[:150], coluna2=col2[:150],
            valor1=dados[col1][:200], valor2=dados[col2][:200], campo1=campos[0], campo2=campos[1],
            coluna_valor=col_valor[:150], valor=valor, dados=dados,
            arquivo=arquivo, usuario=request.user.username[:150]))
    if not novos:
        return erro('Nenhuma linha com as duas chaves preenchidas. Confira a aba, a linha do cabeçalho e as colunas.')
    soma = sum((r.valor for r in novos if r.valor is not None), Decimal(0))
    with transaction.atomic():
        cfg.Extrato.objects.bulk_create(novos, batch_size=500)
        if request.POST.get('salvar') == '1':
            for campo, valor in escolhas.items():
                cfg.ParametrosExtrato.objects.update_or_create(campo=campo, defaults={'valor': valor[:150]})

    try:
        os.remove(caminho)
    except OSError:
        pass
    registrar_auditoria_backend(usuario=request.user, acao="Importou", detalhe=f"Extrato {cfg.nome} ({len(novos)} registos)")
    diferenca = (soma - total_planilha).quantize(Decimal('0.01')) if total_planilha is not None else None
    return JsonResponse({
        'ok': True, 'importados': len(novos), 'sem_chave': sem_chave, 'sem_valor': sem_valor,
        'duplicados': len(_ids_duplicados(cfg, 'IMPORTADOS')), 'soma': float(soma),
        'total_planilha': None if total_planilha is None else float(total_planilha),
        'diferenca': None if diferenca is None else float(diferenca),
        'bateu': None if diferenca is None else diferenca == 0,
    })


def _ids_duplicados(cfg, situacao):
    """Chave repetida dentro do próprio card, ou que já está nos cards da frente."""
    frente = {'IMPORTADOS': ['PENDENTES', 'NAO_PAGOS', 'PAGOS'], 'PENDENTES': ['NAO_PAGOS', 'PAGOS']}.get(situacao)
    if not frente:
        return set()
    # A chave é refeita aqui (e não lida do banco) para valer também nos registros importados antes da regra
    campos = ('id', 'campo1', 'valor1', 'campo2', 'valor2')
    registros = [(r[0], chave_comparavel(*r[1:])) for r in cfg.Extrato.objects.filter(situacao=situacao).values_list(*campos)]
    vezes = Counter(chave for _, chave in registros)
    ja_existe = {chave_comparavel(*r[1:]) for r in cfg.Extrato.objects.filter(situacao__in=frente).values_list(*campos)}
    return {id_ for id_, chave in registros if vezes[chave] > 1 or chave in ja_existe}


def _separar_pagos(cfg, situacao):
    """Compara as chaves com os Emitidos do Consórcio (Produção) e move cada registro para Pagos ou Não Pagos.
    Devolve (pagos, não pagos, duplicados que ficaram) ou None se não há Emitidos para comparar."""
    emitidos = RegistroProducao.objects.filter(agrupamento=cfg.agrupamento(), agrupamento__isnull=False, fase__iexact='EMITIDOS')
    if not emitidos.exists():
        return None
    duplicados = _ids_duplicados(cfg, situacao)
    na_producao, pagos, nao_pagos = {}, [], []
    with transaction.atomic():
        registros = cfg.Extrato.objects.filter(situacao=situacao).only('id', 'valor1', 'valor2', 'campo1', 'campo2')
        for r in registros:
            if r.id in duplicados:
                continue
            pares = [(c, v) for c, v in ((r.campo1, r.valor1), (r.campo2, r.valor2)) if c in CAMPOS_PRODUCAO]
            campos = tuple(c for c, _ in pares)
            if campos and campos not in na_producao:
                na_producao[campos] = {
                    tuple(comparavel(c, v) for c, v in zip(campos, valores))
                    for valores in emitidos.values_list(*[CAMPOS_PRODUCAO[c][1] for c in campos])}
            alvo = tuple(comparavel(c, v) for c, v in pares)
            achou = bool(campos) and all(alvo) and alvo in na_producao[campos]
            (pagos if achou else nao_pagos).append(r.id)
        agora = timezone.now()
        for ids, destino in ((pagos, 'PAGOS'), (nao_pagos, 'NAO_PAGOS')):
            for i in range(0, len(ids), 500):
                cfg.Extrato.objects.filter(id__in=ids[i:i + 500]).update(
                    situacao=destino, enviado_em=agora if destino == 'PAGOS' else None)
    return len(pagos), len(nao_pagos), len(duplicados)


@login_required
def painel(request, produto='consorcio'):
    cfg = PRODUTOS[produto]
    nivel = _nivel(request.user, 'fin_form')
    if nivel == 0:
        return _negado(request)
    totais = {t['situacao']: t for t in cfg.Extrato.objects.order_by().values('situacao').annotate(qtd=Count('id'), valor=Sum('valor'))}
    visual = {'importados': ('fa-file-import', 'primary', 'Linhas novas do extrato'),
              'pendentes': ('fa-exclamation-triangle', 'warning', 'Aguardando conferência'),
              'nao-pagos': ('fa-times-circle', 'danger', 'Não encontrados na Produção'),
              'pagos': ('fa-check-circle', 'success', 'Pagamento confirmado')}
    cards = []
    for slug, sit in SLUGS.items():
        t = totais.get(sit, {})
        icone, cor, legenda = visual[slug]
        cards.append({'slug': slug, 'titulo': SITUACOES[sit], 'qtd': t.get('qtd', 0), 'valor': t.get('valor') or 0,
                      'icone': icone, 'cor': cor, 'legenda': legenda,
                      'pode_apagar': nivel >= 2 and t.get('qtd') and slug in ('importados', 'pendentes')})
    return render(request, 'core/financeiro/formularios/extrato_consorcio_painel.html', {'cards': cards, **_contexto(cfg)})


def _executar_acao(cfg, request, situacao, nivel):
    """Ações da lista e do painel. Devolve True se a pessoa deve voltar para o painel."""
    acao = request.POST.get('acao', '')
    ids = [i for i in request.POST.get('ids', '').split(',') if i.isdigit()]
    registros = cfg.Extrato.objects.filter(situacao=situacao)
    if nivel < (3 if acao == 'excluir' else 2):
        messages.error(request, 'Seu nível de acesso não permite essa ação.')
    elif acao == 'validar' and situacao == 'IMPORTADOS':
        with transaction.atomic():
            achados = cruzar(cfg, registros)
            qtd = registros.update(situacao='PENDENTES')
        messages.success(request, f'{qtd} registo(s) enviados para Pendentes.')
        if qtd:
            messages.info(request, f'Cruzamento pelo Documento: {achados} encontrado(s) nos Emitidos do {cfg.nome} e '
                                   f'{qtd - achados} não encontrado(s).')
        registrar_auditoria_backend(usuario=request.user, acao="Editou", detalhe=f'Extrato {cfg.nome}: {qtd} de Importados para Pendentes')
    elif acao == 'separar' and situacao in ('PENDENTES', 'NAO_PAGOS'):
        with transaction.atomic():
            cruzar(cfg, registros)      # atualiza os dados do cliente antes de separar
            resultado = _separar_pagos(cfg, situacao)
        if resultado is None:
            messages.error(request, f'Não há Emitidos do {cfg.nome} em Produção para comparar. Nada foi movido.')
            return False
        pagos, nao_pagos, duplicados = resultado
        messages.success(request, f'{pagos} registo(s) em Pagos e {nao_pagos} em Não Pagos.')
        if duplicados:
            messages.warning(request, f'{duplicados} registo(s) duplicado(s) ficaram em Pendentes (em vermelho). Apague os que sobram e envie de novo.')
        registrar_auditoria_backend(usuario=request.user, acao="Editou",
                                    detalhe=f'Extrato {cfg.nome}: {pagos} pagos, {nao_pagos} não pagos, {duplicados} duplicados')
    elif acao == 'apagar_todos' and situacao in ('IMPORTADOS', 'PENDENTES'):
        qtd = registros.delete()[0]
        messages.success(request, f'{qtd} registo(s) de {SITUACOES[situacao]} apagado(s) com sucesso!')
        registrar_auditoria_backend(usuario=request.user, acao="Excluiu", detalhe=f'Extrato {cfg.nome}: todos os {SITUACOES[situacao]} ({qtd} registos)')
        return True
    elif acao == 'pagar' and situacao == 'NAO_PAGOS':
        qtd = registros.filter(id__in=ids).update(situacao='PAGOS', enviado_em=timezone.now())
        if qtd:
            messages.success(request, f'{qtd} registo(s) transferido(s) para Pagos.')
            registrar_auditoria_backend(usuario=request.user, acao="Editou", detalhe=f'Extrato {cfg.nome}: {qtd} de Não Pagos para Pagos')
        else:
            messages.warning(request, 'Nenhum registo selecionado.')
    elif acao == 'excluir':
        qtd = registros.filter(id__in=ids).delete()[0]
        if qtd:
            messages.success(request, f'{qtd} registo(s) apagado(s) com sucesso!')
            registrar_auditoria_backend(usuario=request.user, acao="Excluiu", detalhe=f'Extrato {cfg.nome}: {qtd} de {SITUACOES[situacao]}')
        else:
            messages.warning(request, 'Nenhum registo selecionado.')
    return False


@login_required
@gzip_page
def lista(request, slug, produto='consorcio'):
    cfg = PRODUTOS[produto]
    nivel = _nivel(request.user, 'fin_form')
    situacao = SLUGS.get(slug)
    if nivel == 0 or not situacao:
        return _negado(request)
    if request.method == 'POST':
        voltar_ao_painel = _executar_acao(cfg, request, situacao, nivel)
        return redirect(f'extrato_{cfg.chave}_painel') if voltar_ao_painel else redirect(f'extrato_{cfg.chave}_lista', slug)

    consulta, escolhida, datas = _registros_do_card(cfg, request, situacao)
    titulos, linhas = _tabela(list(consulta), situacao)
    return render(request, 'core/financeiro/formularios/extrato_consorcio_lista.html', {
        'slug': slug, 'titulo': SITUACOES[situacao], 'titulos': titulos, 'linhas': linhas,
        'titulo_data': DATAS_DO_CARD[situacao][-1][0] if situacao in DATAS_DO_CARD else '',
        'datas': datas, 'data': escolhida,
        'total_filtrado': sum((r.valor for r, _ in linhas if r.valor is not None), Decimal(0)),
        **_contexto(cfg), 'ids_duplicados': _ids_duplicados(cfg, situacao), 'pode_editar': nivel >= 2, 'pode_excluir': nivel >= 3,
        'pode_marcar': nivel >= 3 or (nivel == 2 and situacao == 'NAO_PAGOS'),
    })
