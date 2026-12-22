"""Financeiro > Extrato Consórcio.

Processamentos > "Extrato Consórcio": importa a planilha; a pessoa escolhe as DUAS colunas que formam a chave
(linha com a mesma chave não entra de novo).
Formulários > "Extrato Consórcio Base": os cards Importados, Pendentes, Não Pagos e Pagos."""
import os
import uuid
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .auditoria import registrar_auditoria_backend
from .models import ExtratoConsorcio
from .views_consorcio import EXTENSOES, TAMANHO_MAX, _abas, _ler, _ler_bruto, _sugerir_linha_cabecalho

SITUACOES = dict(ExtratoConsorcio.SITUACOES)
SLUGS = {'importados': 'IMPORTADOS', 'pendentes': 'PENDENTES', 'nao-pagos': 'NAO_PAGOS', 'pagos': 'PAGOS'}


def _nivel(user, campo):
    if user.is_superuser:
        return 3
    return int(getattr(getattr(user, 'perfil', None), campo, 0) or 0)


def _negado(request):
    messages.error(request, 'Acesso Negado.')
    return redirect('home')


def _pasta_temp():
    pasta = settings.BASE_DIR / 'anexos' / 'extrato_consorcio_tmp'
    os.makedirs(pasta, exist_ok=True)
    return pasta


def _caminho(user, token):
    """Planilha guardada entre a escolha das colunas e a importação (só a do próprio usuário)."""
    if not token.startswith(f'{user.id}-') or not token.replace('-', '').isalnum():
        return None
    return next((str(_pasta_temp() / (token + e)) for e in EXTENSOES if (_pasta_temp() / (token + e)).exists()), None)


def montar_chave(valor1, valor2):
    """Maiúsculas/minúsculas e espaços sobrando não criam registro "novo"."""
    return '|'.join(' '.join(str(v).split()).upper()[:200] for v in (valor1, valor2))


@login_required
def importacao(request):
    if _nivel(request.user, 'fin_proc_extrato_consorcio') == 0:
        return _negado(request)
    return render(request, 'core/financeiro/processamentos/extrato_consorcio.html', {
        'pode_importar': _nivel(request.user, 'fin_proc_extrato_consorcio') >= 2,
    })


@login_required
@require_POST
def colunas(request):
    """Recebe a planilha (ou o token, ao trocar aba/linha do cabeçalho) e devolve as colunas."""
    if _nivel(request.user, 'fin_proc_extrato_consorcio') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    arq = request.FILES.get('arquivo')
    if arq:
        ext = os.path.splitext(arq.name)[1].lower()
        if ext not in EXTENSOES:
            return JsonResponse({'ok': False, 'erro': 'Envie uma planilha Excel (.xlsx, .xls) ou CSV.'}, status=400)
        if arq.size > TAMANHO_MAX:
            return JsonResponse({'ok': False, 'erro': 'A planilha passa de 60 MB. Divida em partes.'}, status=400)
        token = f'{request.user.id}-{uuid.uuid4().hex}'
        caminho = str(_pasta_temp() / (token + ext))
        with open(caminho, 'wb') as f:
            for parte in arq.chunks():
                f.write(parte)
    else:
        token = request.POST.get('token', '')
        caminho = _caminho(request.user, token)
        if not caminho:
            return JsonResponse({'ok': False, 'erro': 'A planilha não foi encontrada. Escolha de novo.'}, status=400)

    abas = _abas(caminho)
    aba = request.POST.get('aba')
    if aba not in abas:
        aba = abas[0]
    try:
        linha_txt = request.POST.get('linha', '').strip()
        linha = int(linha_txt) if linha_txt.isdigit() and int(linha_txt) > 0 else _sugerir_linha_cabecalho(_ler_bruto(caminho, aba))
        df = _ler(caminho, aba, linha)
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler essa aba com essa linha de cabeçalho.',
                             'token': token, 'abas': abas, 'aba': aba})
    ultimo = ExtratoConsorcio.objects.order_by('-id').first()
    return JsonResponse({
        'ok': True, 'token': token, 'abas': abas, 'aba': aba, 'linha': linha, 'linhas': len(df),
        'colunas': [{'nome': c, 'exemplos': [str(v) for v in df[c].tolist() if str(v).strip()][:3]} for c in df.columns],
        'sugestao': [ultimo.coluna1, ultimo.coluna2] if ultimo else [],
    })


@login_required
@require_POST
def importar(request):
    if _nivel(request.user, 'fin_proc_extrato_consorcio') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    caminho = _caminho(request.user, request.POST.get('token', ''))
    if not caminho:
        return JsonResponse({'ok': False, 'erro': 'A planilha não foi encontrada. Escolha de novo.'}, status=400)
    linha = request.POST.get('linha', '').strip()
    try:
        df = _ler(caminho, request.POST.get('aba', ''), int(linha) if linha.isdigit() else 1)
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha com essa aba e linha de cabeçalho.'}, status=400)
    col1, col2 = request.POST.get('coluna1', ''), request.POST.get('coluna2', '')
    if col1 not in df.columns or col2 not in df.columns or col1 == col2:
        return JsonResponse({'ok': False, 'erro': 'Escolha duas colunas diferentes para a chave.'}, status=400)

    arquivo = os.path.basename(request.POST.get('arquivo', ''))[:255]
    novos, duplicados, sem_chave = [], 0, 0
    with transaction.atomic():
        existentes = set(ExtratoConsorcio.objects.values_list('chave', flat=True))
        for valores in df.itertuples(index=False, name=None):
            dados = {c: str(v).strip() for c, v in zip(df.columns, valores)}
            if not any(dados.values()):
                continue
            if not dados[col1] or not dados[col2]:
                sem_chave += 1
                continue
            chave = montar_chave(dados[col1], dados[col2])
            if chave in existentes:
                duplicados += 1
                continue
            existentes.add(chave)
            novos.append(ExtratoConsorcio(
                chave=chave, coluna1=col1[:150], coluna2=col2[:150], valor1=dados[col1][:200], valor2=dados[col2][:200],
                dados=dados, busca=' '.join(dados.values()).lower(), arquivo=arquivo, usuario=request.user.username[:150]))
        ExtratoConsorcio.objects.bulk_create(novos, batch_size=500)

    try:
        os.remove(caminho)
    except OSError:
        pass
    registrar_auditoria_backend(usuario=request.user, acao="Importou", detalhe=f"Extrato Consórcio ({len(novos)} registos)")
    return JsonResponse({'ok': True, 'importados': len(novos), 'duplicados': duplicados, 'sem_chave': sem_chave})


@login_required
def painel(request):
    if _nivel(request.user, 'fin_form') == 0:
        return _negado(request)
    totais = dict(ExtratoConsorcio.objects.values_list('situacao').annotate(total=Count('id')).order_by())
    icones = {'importados': ('fa-file-import', 'primary'), 'pendentes': ('fa-hourglass-half', 'warning'),
              'nao-pagos': ('fa-times-circle', 'danger'), 'pagos': ('fa-check-circle', 'success')}
    cards = [{'slug': slug, 'titulo': SITUACOES[sit], 'total': totais.get(sit, 0),
              'icone': icones[slug][0], 'cor': icones[slug][1]} for slug, sit in SLUGS.items()]
    return render(request, 'core/financeiro/formularios/extrato_consorcio_painel.html', {'cards': cards})


@login_required
def lista(request, slug):
    nivel = _nivel(request.user, 'fin_form')
    situacao = SLUGS.get(slug)
    if nivel == 0 or not situacao:
        return _negado(request)
    q = (request.POST.get('q') if request.method == 'POST' else request.GET.get('q')) or ''
    registros = ExtratoConsorcio.objects.filter(situacao=situacao)
    if q.strip():
        registros = registros.filter(busca__contains=q.strip().lower())

    if request.method == 'POST':
        acao = request.POST.get('acao', '')
        if nivel < (3 if acao == 'apagar' else 2):
            messages.error(request, 'Seu nível de acesso não permite essa ação.')
        else:
            alvo = registros
            if request.POST.get('todos') != '1':
                alvo = alvo.filter(id__in=[i for i in request.POST.getlist('ids') if i.isdigit()])
            destino = SLUGS.get(acao.removeprefix('mover:')) if acao.startswith('mover:') else None
            if destino:
                qtd = alvo.update(situacao=destino)
                messages.success(request, f'{qtd} registo(s) enviados para {SITUACOES[destino]}.')
                registrar_auditoria_backend(usuario=request.user, acao="Editou",
                                            detalhe=f'Extrato Consórcio: {qtd} de {SITUACOES[situacao]} para {SITUACOES[destino]}')
            elif acao == 'apagar':
                qtd = alvo.delete()[0]
                messages.success(request, f'{qtd} registo(s) apagados.')
                registrar_auditoria_backend(usuario=request.user, acao="Apagou",
                                            detalhe=f'Extrato Consórcio: {qtd} de {SITUACOES[situacao]}')
        url = reverse('extrato_consorcio_lista', args=[slug])
        return redirect(f'{url}?{urlencode({"q": q})}' if q else url)

    pagina = Paginator(registros, 100).get_page(request.GET.get('page'))
    colunas_planilha = list(dict.fromkeys(c for r in pagina for c in r.dados))
    return render(request, 'core/financeiro/formularios/extrato_consorcio_lista.html', {
        'titulo': SITUACOES[situacao], 'q': q, 'pagina': pagina, 'colunas': colunas_planilha,
        'linhas': [(r, [r.dados.get(c, '') for c in colunas_planilha]) for r in pagina],
        'destinos': [(s, SITUACOES[sit]) for s, sit in SLUGS.items() if sit != situacao],
        'pode_mover': nivel >= 2, 'pode_apagar': nivel >= 3,
    })
