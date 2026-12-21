"""Produção > Processamentos > Consórcio: importa a planilha do Consórcio para a aba IMPORTADOS.

Como no Odonto e no Habitacional, a pessoa escolhe qual coluna da planilha alimenta cada campo do
Bloco Apólice (ou digita um valor fixo) e o padrão fica salvo. Os dados dos clientes vão para o card
Base > Formulários > Clientes (achados pelo CPF/CNPJ) e o registro do Consórcio aponta para esse cliente."""
import os
import re
import uuid

import pandas as pd
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .auditoria import registrar_auditoria_backend
from .clientes_sync import dados_do_cliente, sincronizar_cliente
from .models import (Agrupamento, CompatibilidadeSeguradora, ParametrizacaoConsorcio, Produto, Ramo,
                     RegistroProducao, Seguradora, TipoDocumento)
from .views import _nivel_formulario, ler_excel_robusto

CAMPOS_CONSORCIO = [
    {'nome': 'seguradora', 'label': 'Seguradora'},
    {'nome': 'grupo_ramo', 'label': 'Grupo/Ramo'},
    {'nome': 'tipo_documento', 'label': 'Tipo documento'},
    {'nome': 'documento', 'label': 'Documento (obrigatório)'},
    {'nome': 'tipo_pessoa', 'label': 'Tipo de pessoa (se vazio, pelo tamanho do CPF/CNPJ)'},
    {'nome': 'cpf_cnpj', 'label': 'CPF / CNPJ'},
    {'nome': 'cliente', 'label': 'Cliente'},
    {'nome': 'nome_social', 'label': 'Nome social'},
    {'nome': 'celular', 'label': 'Celular'},
    {'nome': 'telefone', 'label': 'Telefone'},
    {'nome': 'email', 'label': 'E-mail'},
    {'nome': 'observacoes', 'label': 'Observações'},
]
EXTENSOES = ('.xlsx', '.xls', '.csv')
TAMANHO_MAX = 60 * 1024 * 1024


def _nivel_proc(user):
    if user.is_superuser:
        return 3
    perfil = getattr(user, 'perfil', None)
    try:
        return int(getattr(perfil, 'prod_proc_consorcio', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _agrupamento():
    return Agrupamento.objects.filter(agrupamento__icontains='cons').first()


def _pasta_temp():
    pasta = settings.BASE_DIR / 'anexos' / 'consorcio_tmp'
    os.makedirs(pasta, exist_ok=True)
    return pasta


def _ler(caminho):
    ext = os.path.splitext(caminho)[1].lower()
    if ext == '.csv':
        for enc in ('utf-8-sig', 'latin-1'):
            try:
                df = pd.read_csv(caminho, sep=None, engine='python', encoding=enc, dtype=str, keep_default_na=False)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError('Não consegui ler o CSV.')
    else:
        with open(caminho, 'rb') as f:
            df = ler_excel_robusto(f, dtype=str)
    df = df.fillna('')
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _parametros_salvos():
    return {p.campo_sistema: {'col': p.coluna_excel or '', 'fixo': p.valor_fixo or ''} for p in ParametrizacaoConsorcio.objects.all()}


@login_required
def producao_consorcio_import(request):
    if _nivel_proc(request.user) == 0:
        messages.error(request, 'Acesso Negado.')
        return redirect('home')
    ag = _agrupamento()
    produto = Produto.objects.filter(agrupamento=ag).first() if ag else None
    importados = RegistroProducao.objects.filter(agrupamento=ag, fase='IMPORTADOS').count() if ag else 0
    return render(request, 'core/producao/processamentos/importacao_consorcio.html', {
        'agrupamento': ag,
        'campos': CAMPOS_CONSORCIO,
        'parametros': _parametros_salvos(),
        'pode_importar': _nivel_proc(request.user) >= 2,
        'pode_fechar_mes': _nivel_formulario(request.user, ag) >= 3 if ag else False,
        'mes_producao_atual': produto.mes_producao_em_aberto if produto else None,
        'importados': importados,
    })


@login_required
@require_POST
def consorcio_colunas(request):
    """Recebe a planilha, guarda e devolve as colunas (com exemplos) para a pessoa escolher o mapeamento."""
    if _nivel_proc(request.user) < 2:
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
        df = _ler(str(caminho))
    except Exception:
        os.remove(caminho)
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha. Confira se o arquivo está íntegro.'}, status=400)
    colunas = []
    for c in df.columns:
        exemplos = [str(v) for v in df[c].tolist() if str(v).strip()][:3]
        colunas.append({'nome': c, 'exemplos': exemplos})
    return JsonResponse({'ok': True, 'token': token, 'arquivo': arq.name, 'linhas': len(df), 'colunas': colunas,
                         'parametros': _parametros_salvos()})


def _so_digitos(v):
    return re.sub(r'\D', '', str(v or ''))


@login_required
@require_POST
def consorcio_importar(request):
    """Lê a planilha guardada com o mapeamento escolhido e cria os registros em IMPORTADOS."""
    if _nivel_proc(request.user) < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    token = request.POST.get('token', '')
    if not re.fullmatch(rf'{request.user.id}-[0-9a-f]{{32}}', token):
        return JsonResponse({'ok': False, 'erro': 'Envio inválido. Escolha a planilha de novo.'}, status=400)
    caminho = next((str(_pasta_temp() / (token + e)) for e in EXTENSOES if os.path.exists(_pasta_temp() / (token + e))), None)
    if not caminho:
        return JsonResponse({'ok': False, 'erro': 'A planilha não foi encontrada. Escolha de novo.'}, status=400)

    ag = _agrupamento()
    if not ag:
        return JsonResponse({'ok': False, 'erro': 'Cadastre o Agrupamento "Consórcio" (Base > Formulários) antes de importar.'}, status=400)
    produto = Produto.objects.filter(agrupamento=ag).first()
    if not produto or not produto.mes_producao_em_aberto:
        return JsonResponse({'ok': False, 'erro': 'Defina o "Mês Prod." do Produto Consórcio (Base > Formulários > Produtos) antes de importar.'}, status=400)
    if RegistroProducao.objects.filter(agrupamento=ag, fase='IMPORTADOS').exists():
        return JsonResponse({'ok': False, 'erro': 'A aba "IMPORTADOS" já possui registros do Consórcio. Valide ou apague-os antes de importar outra planilha.'}, status=400)
    mes_producao = produto.mes_producao_em_aberto.strftime('%m/%Y')

    try:
        df = _ler(caminho)
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha.'}, status=400)

    mapa = {}
    for c in CAMPOS_CONSORCIO:
        n = c['nome']
        col = request.POST.get(f'map_{n}', '').strip()
        mapa[n] = {'col': col if col in df.columns else '', 'fixo': request.POST.get(f'fixo_{n}', '').strip()}
    if not mapa['documento']['col'] and not mapa['documento']['fixo']:
        return JsonResponse({'ok': False, 'erro': 'Escolha a coluna do Documento (é obrigatório).'}, status=400)

    if request.POST.get('salvar') == '1':
        for n, m in mapa.items():
            ParametrizacaoConsorcio.objects.update_or_create(campo_sistema=n, defaults={'coluna_excel': m['col'], 'valor_fixo': m['fixo']})

    depara_seg = {r.nome_planilha.upper(): r.seguradora_base for r in CompatibilidadeSeguradora.objects.select_related('seguradora_base')}
    limites = {f.name: f.max_length for f in RegistroProducao._meta.get_fields() if getattr(f, 'max_length', None)}

    def valor(row, campo):
        m = mapa[campo]
        v = str(row[m['col']]).strip() if m['col'] else ''
        return v or m['fixo']

    total = {'importados': 0, 'duplicados': 0, 'sem_documento': 0, 'linhas_vazias': 0}
    nao_achou = {'seguradora': set(), 'grupo_ramo': set(), 'tipo_documento': set()}
    clientes_ligados = 0
    with transaction.atomic():
        for _, row in df.iterrows():
            if all(not str(v).strip() for v in row.tolist()):
                total['linhas_vazias'] += 1
                continue
            documento = valor(row, 'documento')
            if not documento:
                total['sem_documento'] += 1
                continue

            seg_txt, ramo_txt, td_txt = valor(row, 'seguradora'), valor(row, 'grupo_ramo'), valor(row, 'tipo_documento')
            seg = depara_seg.get(seg_txt.upper()) or (Seguradora.objects.filter(seguradora__iexact=seg_txt).first() if seg_txt else None)
            ramo = (Ramo.objects.filter(grupo_e_ramo__iexact=ramo_txt).first() or Ramo.objects.filter(ramo__iexact=ramo_txt).first()) if ramo_txt else None
            td = TipoDocumento.objects.filter(tipo_documento__iexact=td_txt).first() if td_txt else None
            if seg_txt and not seg: nao_achou['seguradora'].add(seg_txt)
            if ramo_txt and not ramo: nao_achou['grupo_ramo'].add(ramo_txt)
            if td_txt and not td: nao_achou['tipo_documento'].add(td_txt)

            tipo_txt = valor(row, 'tipo_pessoa')
            digitos = _so_digitos(valor(row, 'cpf_cnpj'))
            juridica = ('JURID' in tipo_txt.upper() or tipo_txt.upper().startswith('PJ')) if tipo_txt else len(digitos) > 11
            if digitos:
                digitos = digitos.zfill(14 if juridica else 11)
            if not tipo_txt and digitos:
                tipo_txt = 'Pessoa Jurídica' if len(digitos) > 11 else 'Pessoa Física'

            nome = valor(row, 'cliente')
            cliente_obj = sincronizar_cliente(
                cpf_cnpj=digitos, nome=nome, nome_social=valor(row, 'nome_social'),
                celular=valor(row, 'celular'), telefone=valor(row, 'telefone'),
                email=valor(row, 'email'), tipo_pessoa=tipo_txt)
            dados_cliente = {
                'tipo_pessoa': tipo_txt[:50], 'cpf_cnpj': digitos[:50], 'cliente': nome[:200],
                'nome_social': valor(row, 'nome_social')[:200], 'celular': _so_digitos(valor(row, 'celular'))[:50],
                'telefone': _so_digitos(valor(row, 'telefone'))[:50], 'email': valor(row, 'email')[:150],
            }
            if cliente_obj:
                dados_cliente.update(dados_do_cliente(cliente_obj))
                clientes_ligados += 1
            try:
                with transaction.atomic():
                    RegistroProducao.objects.create(
                        agrupamento=ag, fase='IMPORTADOS', usuario_cadastro=request.user.username,
                        mes_producao=mes_producao, seguradora=seg, grupo_ramo=ramo, tipo_documento=td,
                        documento=documento[:limites.get('documento', 100)], endosso='',
                        observacoes=valor(row, 'observacoes'), cliente_cadastro=cliente_obj, **dados_cliente)
                    total['importados'] += 1
            except IntegrityError:
                total['duplicados'] += 1

    try:
        os.remove(caminho)
    except OSError:
        pass
    registrar_auditoria_backend(usuario=request.user, acao="Importou", detalhe=f"Consórcio ({total['importados']} registos)")
    return JsonResponse({'ok': True, **total, 'clientes_ligados': clientes_ligados,
                         'nao_achou': {k: sorted(v)[:15] for k, v in nao_achou.items() if v}})
