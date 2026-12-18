"""Consulta CNPJ: Base > Formulários (a base com os dados) e Base > Processamentos (importar a planilha
com os CNPJs e consultar a API aos poucos)."""
import csv
import os
import re
import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from validate_docbr import CNPJ

from . import consulta_cnpj_fila
from .clientes_sync import buscar_cliente, tipo_pessoa_cliente
from .models import Cliente, ConsultaCnpj, LoteConsultaCnpj

EXTENSOES = ('.xlsx', '.xls', '.csv')
TAMANHO_MAX = 60 * 1024 * 1024


def _nivel(user, campo):
    if user.is_superuser:
        return 3
    perfil = getattr(user, 'perfil', None)
    try:
        return int(getattr(perfil, campo, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _pasta_temp():
    pasta = settings.BASE_DIR / 'anexos' / 'consulta_cnpj'
    os.makedirs(pasta, exist_ok=True)
    return pasta


# ---------------------------------------------------------------- Base > Formulários
@login_required
def lista_consulta_cnpj(request):
    nivel = _nivel(request.user, 'base_form_consulta_cnpj')
    if nivel == 0:
        messages.error(request, 'Acesso Negado.')
        return redirect('home')
    if request.method == 'POST':
        acao = request.POST.get('acao')
        if acao == 'reprocessar' and nivel >= 2:
            qtd = ConsultaCnpj.objects.filter(status=ConsultaCnpj.ERRO).update(status=ConsultaCnpj.PENDENTE, tentativas=0)
            consulta_cnpj_fila.garantir_worker()
            messages.success(request, f'{qtd} CNPJ(s) com erro voltaram para a fila de consulta.')
        elif acao == 'reconsultar_incompletos' and nivel >= 2:
            qtd = ConsultaCnpj.objects.filter(status=ConsultaCnpj.OK).filter(Q(logradouro='') | Q(numero='') | Q(codigo_municipio_ibge='')).update(status=ConsultaCnpj.PENDENTE, tentativas=0)
            consulta_cnpj_fila.garantir_worker()
            messages.success(request, f'{qtd} CNPJ(s) com endereço incompleto voltaram para a fila para nova consulta.')
        elif acao == 'excluir' and nivel >= 3:
            ids = request.POST.getlist('ids_excluir')
            if ids:
                ConsultaCnpj.objects.filter(id__in=ids).delete()
                messages.success(request, 'Registro(s) excluído(s) com sucesso!')
        return redirect('lista_consulta_cnpj')
    consulta_cnpj_fila.garantir_worker()   # retoma a fila se o sistema foi reiniciado
    resumo = dict(ConsultaCnpj.objects.values_list('status').annotate(q=Count('id')))
    return render(request, 'core/base/formularios/consulta_cnpj.html', {
        'itens': ConsultaCnpj.objects.all().order_by('-id'),
        'nivel': nivel,
        'a_transferir': ConsultaCnpj.objects.filter(status=ConsultaCnpj.OK, transferido_em__isnull=True).count(),
        'pode_transferir': nivel >= 2 and _nivel(request.user, 'base_form_clientes') >= 2,
        'resumo': {k: resumo.get(k, 0) for k, _ in ConsultaCnpj.STATUS_CHOICES},
        'status_nomes': dict(ConsultaCnpj.STATUS_CHOICES),
    })


@login_required
def exportar_consulta_cnpj(request):
    """CSV com TODA a base (inclusive planilhas grandes), sem passar pela tela."""
    if _nivel(request.user, 'base_form_consulta_cnpj') < 3:
        return HttpResponse('Acesso negado.', status=403)

    class Eco:
        def write(self, v):
            return v

    escritor = csv.writer(Eco(), delimiter=';')
    cab = ['CNPJ', 'Razão social', 'Nome fantasia', 'Situação cadastral', 'Logradouro', 'Número', 'Complemento',
           'Bairro', 'CEP', 'Cidade', 'UF', 'Cód. município (IBGE)', 'Cód. município (Receita)', 'Status da consulta', 'Observação']
    nomes = dict(ConsultaCnpj.STATUS_CHOICES)

    def linhas():
        yield '﻿' + escritor.writerow(cab)
        for c in ConsultaCnpj.objects.all().order_by('id').iterator(chunk_size=2000):
            yield escritor.writerow([c.cnpj_formatado, c.razao_social, c.nome_fantasia, c.situacao, c.logradouro, c.numero,
                                     c.complemento, c.bairro, c.cep, c.cidade, c.uf, c.codigo_municipio_ibge, c.codigo_municipio_rf, nomes.get(c.status, c.status), c.mensagem])
    resp = StreamingHttpResponse(linhas(), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = 'attachment; filename="consulta_cnpj.csv"'
    return resp


# ---------------------------------------------------------------- Base > Processamentos
def _ler_planilha(caminho, so_cabecalho=False):
    import pandas as pd
    ext = os.path.splitext(caminho)[1].lower()
    nrows = 5 if so_cabecalho else None
    if ext == '.csv':
        return pd.read_csv(caminho, dtype=str, sep=None, engine='python', encoding='utf-8-sig', nrows=nrows, keep_default_na=False)
    return pd.read_excel(caminho, dtype=str, nrows=nrows, keep_default_na=False)


def normalizar_cnpj(valor):
    """Devolve os 14 dígitos do CNPJ (com os zeros que o Excel comeu) ou '' se não for um CNPJ válido."""
    texto = str(valor or '').strip()
    if not texto:
        return ''
    if re.fullmatch(r'[0-9]+([.,][0-9]+)?[eE][+-]?[0-9]+|[0-9]+[.,]0+', texto):   # 1.1222333000181E13 / 11222333000181.0
        try:
            texto = str(int(Decimal(texto.replace(',', '.'))))
        except (InvalidOperation, ValueError):
            return ''
    digitos = re.sub(r'\D', '', texto)
    if not digitos or len(digitos) > 14:
        return ''
    digitos = digitos.zfill(14)
    return digitos if CNPJ().validate(digitos) else ''


@login_required
def processar_consulta_cnpj(request):
    if _nivel(request.user, 'base_proc_consulta_cnpj') == 0:
        messages.error(request, 'Acesso Negado.')
        return redirect('home')
    consulta_cnpj_fila.garantir_worker()
    return render(request, 'core/base/processamentos/consulta_cnpj.html', {
        'pode_processar': _nivel(request.user, 'base_proc_consulta_cnpj') >= 2,
    })


@login_required
@require_POST
def consulta_cnpj_previa(request):
    """Recebe a planilha, guarda e devolve as colunas para a pessoa escolher onde está o CNPJ."""
    if _nivel(request.user, 'base_proc_consulta_cnpj') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    arq = request.FILES.get('arquivo')
    if not arq:
        return JsonResponse({'ok': False, 'erro': 'Escolha a planilha.'}, status=400)
    ext = os.path.splitext(arq.name)[1].lower()
    if ext not in EXTENSOES:
        return JsonResponse({'ok': False, 'erro': 'Envie uma planilha Excel (.xlsx, .xls) ou CSV.'}, status=400)
    if arq.size > TAMANHO_MAX:
        return JsonResponse({'ok': False, 'erro': 'A planilha passa de 60 MB. Divida em partes.'}, status=400)
    token = f'{request.user.id}-{uuid.uuid4().hex}'
    caminho = _pasta_temp() / (token + ext)
    with open(caminho, 'wb') as f:
        for parte in arq.chunks():
            f.write(parte)
    try:
        previa = _ler_planilha(str(caminho), so_cabecalho=True)
    except Exception:
        os.remove(caminho)
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha. Confira se o arquivo não está corrompido.'}, status=400)
    colunas, sugestao = [], 0
    for i, nome in enumerate(previa.columns):
        exemplos = [str(v) for v in previa.iloc[:, i].tolist() if str(v).strip()][:3]
        colunas.append({'indice': i, 'nome': str(nome), 'exemplos': exemplos})
        if 'cnpj' in str(nome).lower() and not sugestao:
            sugestao = i
    if not sugestao:
        for c in colunas:
            if c['exemplos'] and all(normalizar_cnpj(x) for x in c['exemplos']):
                sugestao = c['indice']
                break
    return JsonResponse({'ok': True, 'token': token, 'arquivo': arq.name, 'colunas': colunas, 'sugestao': sugestao})


@login_required
@require_POST
def consulta_cnpj_iniciar(request):
    """Lê a coluna escolhida, coloca os CNPJs na fila e liga o trabalhador em segundo plano."""
    if _nivel(request.user, 'base_proc_consulta_cnpj') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    token = request.POST.get('token', '')
    if not re.fullmatch(rf'{request.user.id}-[0-9a-f]{{32}}', token):
        return JsonResponse({'ok': False, 'erro': 'Envio inválido. Escolha a planilha de novo.'}, status=400)
    caminho = next((str(_pasta_temp() / (token + e)) for e in EXTENSOES if os.path.exists(_pasta_temp() / (token + e))), None)
    if not caminho:
        return JsonResponse({'ok': False, 'erro': 'A planilha enviada não foi encontrada. Escolha de novo.'}, status=400)
    try:
        indice = int(request.POST.get('coluna', ''))
        tabela = _ler_planilha(caminho)
        nome_coluna = str(tabela.columns[indice])
        valores = tabela.iloc[:, indice].tolist()
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a coluna escolhida.'}, status=400)

    vistos, invalidos, repetidos = set(), 0, 0
    for v in valores:
        c = normalizar_cnpj(v)
        if not c:
            invalidos += 1
        elif c in vistos:
            repetidos += 1
        else:
            vistos.add(c)
    ja_na_base = set(ConsultaCnpj.objects.filter(cnpj__in=list(vistos)).values_list('cnpj', flat=True)) if len(vistos) < 900 else \
        {c for lote in _em_lotes(sorted(vistos), 900) for c in ConsultaCnpj.objects.filter(cnpj__in=lote).values_list('cnpj', flat=True)}
    novos = sorted(vistos - ja_na_base)
    lote = LoteConsultaCnpj.objects.create(
        arquivo=request.POST.get('arquivo', '')[:200], coluna=nome_coluna[:200], usuario=request.user,
        total_linhas=len(valores), invalidos=invalidos, repetidos=repetidos,
        ja_existentes=len(ja_na_base), enfileirados=len(novos))
    for parte in _em_lotes(novos, 1000):
        ConsultaCnpj.objects.bulk_create([ConsultaCnpj(cnpj=c, lote=lote) for c in parte], ignore_conflicts=True)
    try:
        os.remove(caminho)
    except OSError:
        pass
    consulta_cnpj_fila.garantir_worker()
    return JsonResponse({'ok': True, 'lote': lote.id, 'enfileirados': len(novos), 'invalidos': invalidos,
                         'repetidos': repetidos, 'ja_existentes': len(ja_na_base), 'total': len(valores)})


def _em_lotes(lista, tamanho):
    for i in range(0, len(lista), tamanho):
        yield lista[i:i + tamanho]


@login_required
def consulta_cnpj_progresso(request):
    """Andamento da fila e dos últimos lotes (a tela consulta isto a cada poucos segundos)."""
    if _nivel(request.user, 'base_proc_consulta_cnpj') == 0 and _nivel(request.user, 'base_form_consulta_cnpj') == 0:
        return JsonResponse({'ok': False}, status=403)
    consulta_cnpj_fila.garantir_worker()
    geral = dict(ConsultaCnpj.objects.values_list('status').annotate(q=Count('id')))
    lotes = []
    for lote in LoteConsultaCnpj.objects.all()[:8]:
        por = dict(lote.cnpjs.values_list('status').annotate(q=Count('id')))
        lotes.append({
            'id': lote.id, 'arquivo': lote.arquivo, 'quando': lote.criado_em.astimezone().strftime('%d/%m/%Y %H:%M'),
            'total_linhas': lote.total_linhas, 'invalidos': lote.invalidos, 'repetidos': lote.repetidos,
            'ja_existentes': lote.ja_existentes, 'enfileirados': lote.enfileirados,
            'ok': por.get('OK', 0), 'nao_encontrado': por.get('NAO_ENCONTRADO', 0), 'erro': por.get('ERRO', 0),
            'na_fila': por.get('PENDENTE', 0) + por.get('PROCESSANDO', 0),
            'a_transferir': lote.cnpjs.filter(status=ConsultaCnpj.OK, transferido_em__isnull=True).count(),
            'transferidos': lote.cnpjs.filter(transferido_em__isnull=False).count(),
        })
    return JsonResponse({'ok': True, 'lotes': lotes, 'na_fila': geral.get('PENDENTE', 0) + geral.get('PROCESSANDO', 0),
                         'erros': geral.get('ERRO', 0), 'trabalhador_ativo': consulta_cnpj_fila.worker_ativo()})


@login_required
@require_POST
def consulta_cnpj_reprocessar(request):
    if _nivel(request.user, 'base_proc_consulta_cnpj') < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    qtd = ConsultaCnpj.objects.filter(status=ConsultaCnpj.ERRO).update(status=ConsultaCnpj.PENDENTE, tentativas=0)
    consulta_cnpj_fila.garantir_worker()
    return JsonResponse({'ok': True, 'qtd': qtd})


# ---------------------------------------------------------------- Enviar para o card Clientes
CAMPOS_ENDERECO = (('nome_fantasia', 60), ('logradouro', 100), ('numero', 10), ('complemento', 60),
                   ('bairro', 60), ('cep', 9), ('cidade', 60), ('uf', 2))


def transferir_para_clientes(consultas):
    """Leva os dados consultados para o cadastro de Clientes (CNPJ e CPF ficam na mesma coluna).

    - CNPJ que ainda não é cliente: cadastra como Pessoa Jurídica.
    - CNPJ que já é cliente: SÓ preenche o que estiver vazio (nome, celular, e-mail, observações e
      qualquer endereço já digitado nunca são trocados). A situação cadastral é sempre atualizada,
      pois é dado da Receita e não digitado pela equipe.
    Devolve os totais."""
    total = {'criados': 0, 'atualizados': 0, 'sem_mudanca': 0, 'erros': 0}
    for c in consultas.iterator(chunk_size=500):
        try:
            with transaction.atomic():
                novos = {campo: (getattr(c, campo) or '')[:lim] for campo, lim in CAMPOS_ENDERECO}
                cliente = buscar_cliente(c.cnpj)
                if cliente is None:
                    Cliente.objects.create(cpf_cnpj=c.cnpj, tipo_pessoa=tipo_pessoa_cliente(c.cnpj, 'Jurídica'),
                                           nome=(c.razao_social or c.cnpj)[:150], situacao_cadastral=c.situacao[:40], **novos)
                    total['criados'] += 1
                else:
                    alterados = []
                    for campo, valor in novos.items():
                        if valor and not getattr(cliente, campo):
                            setattr(cliente, campo, valor)
                            alterados.append(campo)
                    if c.razao_social and not cliente.nome:
                        cliente.nome = c.razao_social[:150]
                        alterados.append('nome')
                    if cliente.tipo_pessoa_id is None:
                        tp = tipo_pessoa_cliente(c.cnpj, 'Jurídica')
                        if tp:
                            cliente.tipo_pessoa = tp
                            alterados.append('tipo_pessoa')
                    if c.situacao and c.situacao[:40] != cliente.situacao_cadastral:
                        cliente.situacao_cadastral = c.situacao[:40]
                        alterados.append('situacao_cadastral')
                    if alterados:
                        cliente.save(update_fields=alterados)
                        total['atualizados'] += 1
                    else:
                        total['sem_mudanca'] += 1
                c.transferido_em = timezone.now()
                c.save(update_fields=['transferido_em'])
        except IntegrityError:
            total['erros'] += 1
    return total


@login_required
@require_POST
def consulta_cnpj_transferir(request):
    """Botão "Enviar para Clientes" do lote (ou de tudo que já foi consultado e ainda não foi enviado)."""
    if _nivel(request.user, 'base_proc_consulta_cnpj') < 2 or _nivel(request.user, 'base_form_clientes') < 2:
        return JsonResponse({'ok': False, 'erro': 'Você precisa de permissão de edição em Consulta CNPJ (Processamentos) e em Clientes.'}, status=403)
    ids = [int(x) for x in request.POST.get('ids', '').split(',') if x.strip().isdigit()]
    if ids:
        # Selecionados na tela: envia exatamente esses (só os já consultados; reenviar é seguro, só completa campos vazios)
        escolhidos = ConsultaCnpj.objects.filter(id__in=ids)
        nao_consultados = escolhidos.exclude(status=ConsultaCnpj.OK).count()
        total = transferir_para_clientes(escolhidos.filter(status=ConsultaCnpj.OK).order_by('id'))
        total['nao_consultados'] = nao_consultados
        return JsonResponse({'ok': True, **total})
    consultas = ConsultaCnpj.objects.filter(status=ConsultaCnpj.OK, transferido_em__isnull=True)
    lote_id = request.POST.get('lote', '')
    if lote_id.isdigit():
        consultas = consultas.filter(lote_id=int(lote_id))
    total = transferir_para_clientes(consultas.order_by('id'))
    return JsonResponse({'ok': True, **total})
