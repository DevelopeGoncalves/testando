"""Clientes do Banco (Base > Formulários): a base do banco, a importação do arquivo e o cruzamento com Clientes Banescor."""
import json
import os
import re
import time
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import banestes1
from .auditoria import registrar_auditoria_backend
from .models import Cliente, ClienteBanestes1, LoteBanestes1
from .views_consulta_cnpj import _nivel

TAMANHO_MAX = 4 * 1024 ** 3
POR_PAGINA = 50                # o mesmo das outras telas
MAXIMO_MARCADOS = 5000
CONTAGENS = {
    LoteBanestes1.IMPORTACAO: [('lidos', 'lidos'), ('novos', 'novos'), ('alterados', 'alterados'), ('sem_mudanca', 'sem mudança'),
                               ('mais_antigos', 'mais antigos que a base (ignorados)'), ('sem_codigo', 'sem código GCB'),
                               ('linhas_invalidas', 'linhas fora do layout')],
    LoteBanestes1.ENVIO: [('criados', 'criados em Clientes'), ('atualizados', 'completados'), ('sem_mudanca', 'já estavam iguais'),
                          ('repetidos', 'CPF/CNPJ repetido (foi o cadastro mais atual)')],
    LoteBanestes1.CRUZAMENTO: [('atualizados', 'atualizados com dados do banco'), ('sem_mudanca', 'já estavam atualizados'),
                               ('nao_achou', 'CPF que não está no banco'), ('nome_diferente', 'nome diferente no banco (não mexi)'),
                               ('sem_cpf', 'CNPJ ou sem CPF')],
}


def _pedido(request):
    """O JSON que a tela manda, com os filtros das colunas conferidos."""
    try:
        dados = json.loads(request.body or '{}')
        colunas = {}
        for coluna, filtro in (dados.get('colunas') or {}).items():
            if coluna in banestes1.COLUNAS:
                colunas[coluna] = {'valores': [str(v) for v in filtro['valores']]} if 'valores' in filtro else {
                    'contem': str(filtro.get('contem') or '').strip()[:100], 'exceto': [str(v) for v in filtro.get('exceto') or []]}
    except (ValueError, TypeError, AttributeError):
        return {}, {}
    ultima = banestes1.ultima_importacao()
    return dados, {'colunas': colunas, 'lote': ultima.id if ultima else 0}


@login_required
def lista_banestes1(request):
    nivel = _nivel(request.user, 'base_form_banestes1')
    if nivel == 0:
        messages.error(request, 'Acesso Negado.')
        return redirect('home')
    banestes1.garantir_worker()          # retoma o trabalho se o sistema foi reiniciado no meio
    por_envio = dict(ClienteBanestes1.objects.order_by().values_list('envio').annotate(q=Count('id')))
    return render(request, 'core/base/formularios/banestes1.html', {
        'pode_editar': nivel >= 2, 'pode_excluir': nivel >= 3,
        'total': sum(por_envio.values()) - por_envio.get(ClienteBanestes1.REPETIDO, 0), 'colunas': banestes1.COLUNAS,
        'contagens': [('cruzados com Clientes Banescor', Cliente.objects.filter(banco__isnull=False).count()),
                      ('sem CPF/CNPJ válido', por_envio.get(ClienteBanestes1.SEM_DOC, 0)),
                      ('CNPJ com letras', por_envio.get(ClienteBanestes1.COM_LETRAS, 0)),
                      ('cadastros repetidos do banco (ocultos)', por_envio.get(ClienteBanestes1.REPETIDO, 0))],
    })


@login_required
@require_POST
def banestes1_dados(request):
    """Uma página da tabela, com os filtros e a ordem dos cabeçalhos (são linhas demais para mandar todas)."""
    if _nivel(request.user, 'base_form_banestes1') == 0:
        return JsonResponse({'erro': 'Acesso negado.'}, status=403)
    dados, filtros = _pedido(request)
    try:
        inicio, ordem = max(0, int(dados.get('inicio') or 0)), str(dados.get('ordem') or '')
    except (ValueError, TypeError):
        return JsonResponse({'erro': 'Pedido inválido.'}, status=400)
    total = banestes1.visiveis().count()
    consulta = banestes1.filtrar(banestes1.visiveis(), filtros)
    filtrados = consulta.count() if filtros.get('colunas') else total
    campos = [banestes1.campo_da_coluna(c) for c in banestes1.COLUNAS]
    # Primeiro só os ids da página (rápido mesmo na última), depois os dados deles
    ids = list(banestes1.ordenar(consulta, ordem, bool(dados.get('decrescente'))).values_list('id', flat=True)[inicio:inicio + POR_PAGINA])
    achados = {li['id']: li for li in banestes1.filtrar(ClienteBanestes1.objects.filter(id__in=ids), {'lote': filtros.get('lote')})
               .order_by().values('id', *campos)}
    linhas = [{'id': id_, **{c: banestes1.mostrar(c, achados[id_][campo]) for c, campo in zip(banestes1.COLUNAS, campos)}}
              for id_ in ids if id_ in achados]
    return JsonResponse({'linhas': linhas, 'total': total, 'filtrados': filtrados})


@login_required
@require_POST
def banestes1_valores(request):
    """A lista de valores do filtro de uma coluna."""
    if _nivel(request.user, 'base_form_banestes1') == 0:
        return JsonResponse({'erro': 'Acesso negado.'}, status=403)
    dados, filtros = _pedido(request)
    if dados.get('coluna') not in banestes1.COLUNAS:
        return JsonResponse({'erro': 'Pedido inválido.'}, status=400)
    valores, tem_mais = banestes1.valores_da_coluna(dados['coluna'], str(dados.get('busca') or '').strip()[:100], filtros)
    return JsonResponse({'valores': valores, 'tem_mais': tem_mais})


@login_required
def banestes1_ficha(request, cliente_id):
    if _nivel(request.user, 'base_form_banestes1') == 0:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    cliente = get_object_or_404(ClienteBanestes1, id=cliente_id)
    return JsonResponse({'ok': True, 'nome': cliente.nome, 'documento': cliente.documento_formatado,
                         'blocos': banestes1.ficha(cliente)})


def _limpar_abandonados():
    """Envios que a pessoa começou e não terminou: somem depois de um dia."""
    em_uso = set(LoteBanestes1.objects.filter(status__in=[LoteBanestes1.NA_FILA, LoteBanestes1.PROCESSANDO]).values_list('caminho', flat=True))
    for item in os.scandir(banestes1.pasta_temp()):
        if item.is_file() and item.path not in em_uso and time.time() - item.stat().st_mtime > 86400:
            os.remove(item.path)


@login_required
@require_POST
def banestes1_enviar_parte(request):
    """Recebe o arquivo em pedaços (o completo passa de 600 MB e o servidor não aceita isso num envio só).
    No último pedaço confere o layout e coloca o arquivo na fila."""
    if _nivel(request.user, 'base_form_banestes1') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)

    def recusar(erro, caminho=None):
        if caminho and os.path.exists(caminho):
            os.remove(caminho)
        return JsonResponse({'ok': False, 'erro': erro}, status=400)

    parte = request.FILES.get('parte')
    try:
        inicio, total = int(request.POST.get('inicio', '')), int(request.POST.get('total', ''))
    except ValueError:
        return recusar('Envio inválido. Escolha o arquivo de novo.')
    if not parte or inicio < 0 or not inicio + parte.size <= total <= TAMANHO_MAX:
        return recusar('Envio inválido. Escolha o arquivo de novo.')

    token = request.POST.get('token', '')
    if inicio == 0:
        _limpar_abandonados()
        token = f'{request.user.id}-{uuid.uuid4().hex}'
        erro = banestes1.conferir_inicio(parte.read(8192))
        if erro:
            return recusar(erro)
        parte.seek(0)
    elif not re.fullmatch(rf'{request.user.id}-[0-9a-f]{{32}}', token):
        return recusar('Envio inválido. Escolha o arquivo de novo.')
    caminho = str(banestes1.pasta_temp() / f'{token}.txt')
    if inicio and (not os.path.exists(caminho) or os.path.getsize(caminho) != inicio
                   or LoteBanestes1.objects.filter(caminho=caminho).exists()):
        return recusar('O envio foi interrompido. Escolha o arquivo de novo.')
    with open(caminho, 'ab') as f:
        for pedaco in parte.chunks():
            f.write(pedaco)
    if inicio + parte.size < total:
        return JsonResponse({'ok': True, 'token': token})

    if banestes1.conferir_fim(caminho) is None:
        return recusar('O arquivo está incompleto: falta a última linha (99), com os totais. Baixe de novo do banco.', caminho)
    with open(caminho, 'rb') as f:
        completa = f.read(10) == b'0099999999'
    LoteBanestes1.objects.create(tipo=LoteBanestes1.IMPORTACAO, arquivo=request.POST.get('arquivo', '')[:200], caminho=caminho,
                                 carga_completa=completa, total=total, usuario=request.user)
    banestes1.garantir_worker()
    return JsonResponse({'ok': True, 'concluido': True})


@login_required
@require_POST
def banestes1_cruzar(request):
    """Botão "Cruzar com o banco" de Clientes Banescor (o cruzamento também roda sozinho a cada importação)."""
    if _nivel(request.user, 'base_form_clientes') < 2:
        return JsonResponse({'ok': False, 'erro': 'Seu nível de acesso permite apenas consultar.'}, status=403)
    if not ClienteBanestes1.objects.exists():
        return JsonResponse({'ok': False, 'erro': 'O card Clientes do Banco ainda está vazio. Importe o arquivo do banco primeiro.'}, status=400)
    banestes1.pedir_cruzamento(request.user)
    banestes1.garantir_worker()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def banestes1_excluir(request):
    """Botão Excluir: os marcados na tela, ou todos os do filtro quando a caixinha do topo está marcada."""
    if _nivel(request.user, 'base_form_banestes1') < 3:
        return JsonResponse({'ok': False, 'erro': 'Só quem tem nível Gestor pode excluir.'}, status=403)
    if LoteBanestes1.objects.filter(status__in=[LoteBanestes1.NA_FILA, LoteBanestes1.PROCESSANDO]).exists():
        return JsonResponse({'ok': False, 'erro': 'Tem uma importação ou um cruzamento em andamento. Espere terminar.'}, status=409)
    dados, filtros = _pedido(request)
    if dados.get('todos') is True:
        consulta = banestes1.filtrar(banestes1.visiveis(), filtros)
    else:
        ids = [x for x in dados.get('ids') or [] if isinstance(x, int)][:MAXIMO_MARCADOS]
        consulta = banestes1.visiveis().filter(id__in=ids)
    qtd = banestes1.excluir(consulta)
    if not qtd:
        return JsonResponse({'ok': False, 'erro': 'Nenhum cliente marcado.'}, status=400)
    registrar_auditoria_backend(usuario=request.user, acao='Excluiu', detalhe=f'Clientes do Banco ({qtd} registos)')
    return JsonResponse({'ok': True, 'total': qtd})


@login_required
def banestes1_progresso(request):
    consulta = LoteBanestes1.objects.select_related('usuario')
    if _nivel(request.user, 'base_form_banestes1') == 0:
        if _nivel(request.user, 'base_form_clientes') == 0:
            return JsonResponse({'ok': False}, status=403)
        consulta = consulta.filter(tipo=LoteBanestes1.CRUZAMENTO)       # quem só vê Clientes Banescor
    banestes1.garantir_worker()
    lotes = []
    for lote in consulta[:6]:
        feito = lote.posicao if lote.tipo == LoteBanestes1.IMPORTACAO else lote.resumo.get('lidos', 0)
        terminou = lote.status == LoteBanestes1.CONCLUIDO
        lotes.append({
            'titulo': lote.arquivo if lote.tipo == LoteBanestes1.IMPORTACAO else lote.get_tipo_display(),
            'detalhe': ('Base completa' if lote.carga_completa else 'Alterações') if lote.tipo == LoteBanestes1.IMPORTACAO else '',
            'quando': lote.criado_em.astimezone().strftime('%d/%m/%Y %H:%M'), 'usuario': lote.usuario.username if lote.usuario else '',
            'tipo': lote.tipo, 'status': lote.status, 'status_nome': lote.get_status_display(), 'mensagem': lote.mensagem,
            'pct': 100 if terminou else min(99, feito * 100 // lote.total) if lote.total else 0,
            'contagens': [[nome, lote.resumo[chave]] for chave, nome in CONTAGENS[lote.tipo] if lote.resumo.get(chave)],
        })
    ativo = consulta.filter(status__in=[LoteBanestes1.NA_FILA, LoteBanestes1.PROCESSANDO]).exists()
    return JsonResponse({'ok': True, 'lotes': lotes, 'ativo': ativo})
