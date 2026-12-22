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
from django.urls import reverse
from django.views.decorators.http import require_POST
from validate_docbr import CNPJ

from .auditoria import registrar_auditoria_backend
from . import consulta_cnpj_fila
from .clientes_sync import dados_do_cliente, documento_canonico, sincronizar_cliente
from .models import (Agrupamento, Cliente, CompatibilidadeSeguradoraConsorcio, ParametrizacaoConsorcio, Produto, Ramo,
                     RegistroProducao, Seguradora, TipoDocumento)
from .views import _nivel_formulario, _texto_comparavel, ler_excel_robusto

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
    {'nome': 'cep', 'label': 'CEP do cliente'},
    {'nome': 'logradouro', 'label': 'Endereço do cliente (rua)'},
    {'nome': 'numero', 'label': 'Número'},
    {'nome': 'complemento', 'label': 'Complemento'},
    {'nome': 'bairro', 'label': 'Bairro'},
    {'nome': 'cidade', 'label': 'Cidade'},
    {'nome': 'uf', 'label': 'UF'},
    {'nome': 'observacoes', 'label': 'Observações'},
]
# Vão só para o card Clientes. A tela não sugere coluna para eles, porque "Cidade" ou "UF" da planilha
# pode ser da agência/revenda: quem importa escolhe.
CAMPOS_ENDERECO_CLIENTE = ['cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'uf']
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


def _letra(i):
    """Índice da coluna (0 = A) em letra de Excel: 0 -> A, 26 -> AA."""
    nome = ''
    i += 1
    while i:
        i, resto = divmod(i - 1, 26)
        nome = chr(65 + resto) + nome
    return nome


def _abas(caminho):
    """Nomes das abas do arquivo (CSV e arquivos sem abas devolvem uma só)."""
    ext = os.path.splitext(caminho)[1].lower()
    try:
        if ext == '.xlsx':
            import openpyxl
            wb = openpyxl.load_workbook(caminho, read_only=True)
            nomes = list(wb.sheetnames)
            wb.close()
            return nomes or ['Planilha']
        if ext == '.xls':
            import xlrd
            wb = xlrd.open_workbook(caminho, on_demand=True)
            nomes = list(wb.sheet_names())
            wb.release_resources()
            return nomes or ['Planilha']
    except Exception:
        pass
    return ['Planilha']


def _ler_bruto(caminho, aba):
    """A aba inteira como texto, SEM supor onde fica o cabeçalho (linhas e colunas como estão no Excel)."""
    ext = os.path.splitext(caminho)[1].lower()
    if ext == '.csv':
        for enc in ('utf-8-sig', 'latin-1'):
            try:
                return pd.read_csv(caminho, sep=None, engine='python', encoding=enc, dtype=str, header=None, keep_default_na=False).fillna('')
            except UnicodeDecodeError:
                continue
        raise ValueError('Não consegui ler o CSV.')
    try:
        return pd.read_excel(caminho, sheet_name=aba, header=None, dtype=str, keep_default_na=False).fillna('')
    except Exception:
        # arquivo ".xls" que na verdade é uma tabela HTML (alguns sistemas exportam assim): sem abas
        with open(caminho, 'rb') as f:
            df = ler_excel_robusto(f, dtype=str).fillna('')
        return pd.concat([pd.DataFrame([[str(c) for c in df.columns]]), pd.DataFrame(df.values.tolist())], ignore_index=True)


def _ler(caminho, aba=None, linha=1):
    """Lê a aba escolhida usando a linha informada (número da linha no Excel) como cabeçalho.
    Cabeçalho em branco vira "Coluna X" (letra do Excel) e coluna sem título e sem dados é descartada;
    título repetido ganha " (2)"."""
    bruto = _ler_bruto(caminho, aba)
    linha = max(1, int(linha or 1))
    if linha > len(bruto):
        raise ValueError('A linha do cabeçalho está além do fim da aba.')
    titulos = [str(v).strip() for v in bruto.iloc[linha - 1].tolist()]
    dados = bruto.iloc[linha:].reset_index(drop=True)
    nomes, usados, manter = [], {}, []
    for i, t in enumerate(titulos):
        if not t and not dados.iloc[:, i].astype(str).str.strip().ne('').any():
            continue                        # coluna sem título e vazia (sobra de célula mesclada)
        nome = t or f'Coluna {_letra(i)}'
        usados[nome] = usados.get(nome, 0) + 1
        if usados[nome] > 1:
            nome = f'{nome} ({usados[nome]})'
        nomes.append(nome)
        manter.append(i)
    df = dados.iloc[:, manter].copy()
    df.columns = nomes
    return df


def _sugerir_linha_cabecalho(bruto):
    """Primeira linha (dentre as 60 primeiras) com 4+ células preenchidas seguida de outra linha assim."""
    cheias = [sum(1 for v in bruto.iloc[i].tolist() if str(v).strip()) for i in range(min(60, len(bruto)))]
    for i in range(len(cheias) - 1):
        if cheias[i] >= 4 and cheias[i + 1] >= 4:
            return i + 1
    return 1


def _parametros_salvos():
    return {p.campo_sistema: {'col': p.coluna_excel or '', 'fixo': p.valor_fixo or ''} for p in ParametrizacaoConsorcio.objects.all()}


@login_required
def producao_consorcio_import(request):
    if _nivel_proc(request.user) == 0:
        messages.error(request, 'Acesso Negado.')
        return redirect('home')
    if request.method == 'POST' and request.POST.get('acao') == 'salvar_compatibilidade_seguradora':
        if _nivel_proc(request.user) < 2:
            messages.error(request, 'Seu nível de acesso permite apenas consultar.')
            return redirect('producao_consorcio_import')
        textos = request.POST.getlist('seg_planilha[]')
        ids = request.POST.getlist('seg_base[]')
        with transaction.atomic():
            CompatibilidadeSeguradoraConsorcio.objects.all().delete()
            vistos = set()
            for texto, seg_id in zip(textos, ids):
                chave = texto.strip().upper()
                if chave and seg_id and chave not in vistos:
                    vistos.add(chave)
                    CompatibilidadeSeguradoraConsorcio.objects.create(nome_planilha=chave[:150], seguradora_base_id=seg_id)
        messages.success(request, 'Relacionamentos de Seguradora salvos com sucesso!')
        return redirect(reverse('producao_consorcio_import') + '?area=seguradoras')

    ag = _agrupamento()
    produto = Produto.objects.filter(agrupamento=ag).first() if ag else None
    importados = RegistroProducao.objects.filter(agrupamento=ag, fase='IMPORTADOS').count() if ag else 0
    return render(request, 'core/producao/processamentos/importacao_consorcio.html', {
        'agrupamento': ag,
        'campos': CAMPOS_CONSORCIO,
        'campos_endereco': CAMPOS_ENDERECO_CLIENTE,
        'parametros': _parametros_salvos(),
        'pode_importar': _nivel_proc(request.user) >= 2,
        'pode_fechar_mes': _nivel_formulario(request.user, ag) >= 3 if ag else False,
        'mes_producao_atual': produto.mes_producao_em_aberto if produto else None,
        'importados': importados,
        'seguradoras_base': Seguradora.objects.all().order_by('seguradora'),
        'ramos_base': Ramo.objects.all().order_by('grupo_e_ramo'),
        'tipos_doc': TipoDocumento.objects.all().order_by('tipo_documento'),
        'regras_seg': CompatibilidadeSeguradoraConsorcio.objects.select_related('seguradora_base').order_by('id'),
    })


def _caminho_do_token(token):
    if not re.fullmatch(r'\d+-[0-9a-f]{32}', token or ''):
        return None
    return next((str(_pasta_temp() / (token + e)) for e in EXTENSOES if os.path.exists(_pasta_temp() / (token + e))), None)


@login_required
@require_POST
def consorcio_colunas(request):
    """1ª chamada: recebe a planilha, guarda e devolve as abas. Também serve para trocar a aba ou a linha do
    cabeçalho (manda o token de volta): devolve a prévia das primeiras linhas e as colunas daquele cabeçalho."""
    if _nivel_proc(request.user) < 2:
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
        nome_arquivo = arq.name
    else:
        token = request.POST.get('token', '')
        caminho = _caminho_do_token(token) if token.startswith(f'{request.user.id}-') else None
        nome_arquivo = request.POST.get('arquivo', '')
        if not caminho:
            return JsonResponse({'ok': False, 'erro': 'A planilha não foi encontrada. Escolha de novo.'}, status=400)

    parametros = _parametros_salvos()
    abas = _abas(caminho)
    aba = request.POST.get('aba') or (parametros.get('__aba', {}).get('fixo') if parametros.get('__aba', {}).get('fixo') in abas else abas[0])
    if aba not in abas:
        aba = abas[0]
    try:
        bruto = _ler_bruto(caminho, aba)
        linha_txt = request.POST.get('linha', '').strip()
        linha = int(linha_txt) if linha_txt.isdigit() and int(linha_txt) > 0 else None
        if linha is None:
            salvo = parametros.get('__linha', {}).get('fixo', '')
            linha = int(salvo) if salvo.isdigit() and int(salvo) > 0 else _sugerir_linha_cabecalho(bruto)
        try:
            df = _ler(caminho, aba, linha)
            aviso = ''
        except ValueError:
            # aba vazia ou linha além do fim: não é erro de arquivo, a pessoa escolhe outra aba/linha na tela
            df = pd.DataFrame()
            aviso = 'Essa aba não tem dados nessa linha. Escolha outra aba ou outra linha de cabeçalho.'
    except Exception as e:
        if arq:
            try: os.remove(caminho)
            except OSError: pass
        return JsonResponse({'ok': False, 'erro': str(e) if isinstance(e, ValueError) else 'Não consegui ler a planilha. Confira se o arquivo está íntegro e se a linha do cabeçalho está certa.'}, status=400)

    largura = min(bruto.shape[1], 14)
    previa = [{'n': i + 1, 'celulas': [str(v)[:40] for v in bruto.iloc[i, :largura].tolist()]} for i in range(min(40, len(bruto)))]
    colunas = [{'nome': c, 'exemplos': [str(v) for v in df[c].tolist() if str(v).strip()][:3]} for c in df.columns]
    return JsonResponse({'ok': True, 'token': token, 'arquivo': nome_arquivo, 'abas': abas, 'aba': aba, 'linha': linha,
                         'letras': [_letra(i) for i in range(largura)], 'previa': previa,
                         'linhas': len(df), 'colunas': colunas, 'parametros': parametros, 'aviso': aviso})


def _endereco(valor, row):
    """Endereço do cliente na linha da planilha, já no formato do card Clientes."""
    e = {campo: valor(row, campo) for campo in CAMPOS_ENDERECO_CLIENTE}
    cep = _so_digitos(e['cep'])
    cep = cep.zfill(8) if 7 <= len(cep) <= 8 else ''
    e['cep'] = f'{cep[:5]}-{cep[5:]}' if cep else ''
    e['uf'] = e['uf'].upper()
    if e['uf'] not in dict(Cliente.UF_CHOICES):
        e['uf'] = ''
    return e


def _so_digitos(v):
    return re.sub(r'\D', '', str(v or ''))


@login_required
@require_POST
def consorcio_importar(request):
    """Lê a planilha guardada com o mapeamento escolhido e cria os registros em IMPORTADOS."""
    if _nivel_proc(request.user) < 2:
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    token = request.POST.get('token', '')
    caminho = _caminho_do_token(token) if token.startswith(f'{request.user.id}-') else None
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

    aba, linha = request.POST.get('aba', ''), request.POST.get('linha', '').strip()
    try:
        df = _ler(caminho, aba if aba in _abas(caminho) else None, int(linha) if linha.isdigit() else 1)
    except Exception:
        return JsonResponse({'ok': False, 'erro': 'Não consegui ler a planilha com essa aba e linha de cabeçalho.'}, status=400)

    mapa = {}
    for c in CAMPOS_CONSORCIO:
        n = c['nome']
        col = request.POST.get(f'map_{n}', '').strip()
        mapa[n] = {'col': col if col in df.columns else '', 'fixo': request.POST.get(f'fixo_{n}', '').strip()}
    if not mapa['documento']['col'] and not mapa['documento']['fixo']:
        return JsonResponse({'ok': False, 'erro': 'Escolha a coluna do Documento (é obrigatório).'}, status=400)

    if request.POST.get('salvar') == '1':
        ParametrizacaoConsorcio.objects.update_or_create(campo_sistema='__aba', defaults={'coluna_excel': '', 'valor_fixo': aba[:150]})
        ParametrizacaoConsorcio.objects.update_or_create(campo_sistema='__linha', defaults={'coluna_excel': '', 'valor_fixo': linha[:10]})
        for n, m in mapa.items():
            ParametrizacaoConsorcio.objects.update_or_create(campo_sistema=n, defaults={'coluna_excel': m['col'], 'valor_fixo': m['fixo']})

    depara_seg = {_texto_comparavel(r.nome_planilha): r.seguradora_base for r in CompatibilidadeSeguradoraConsorcio.objects.select_related('seguradora_base')}
    limites = {f.name: f.max_length for f in RegistroProducao._meta.get_fields() if getattr(f, 'max_length', None)}

    def valor(row, campo):
        m = mapa[campo]
        v = str(row[m['col']]).strip() if m['col'] else ''
        return v or m['fixo']

    total = {'importados': 0, 'duplicados': 0, 'sem_documento': 0, 'sem_cpf_cnpj': 0, 'linhas_vazias': 0}
    cnpjs = set()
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
            seg = depara_seg.get(_texto_comparavel(seg_txt)) or (Seguradora.objects.filter(seguradora__iexact=seg_txt).first() if seg_txt else None)
            ramo = (Ramo.objects.filter(grupo_e_ramo__iexact=ramo_txt).first() or Ramo.objects.filter(ramo__iexact=ramo_txt).first()) if ramo_txt else None
            td = TipoDocumento.objects.filter(tipo_documento__iexact=td_txt).first() if td_txt else None
            if seg_txt and not seg: nao_achou['seguradora'].add(seg_txt)
            if ramo_txt and not ramo: nao_achou['grupo_ramo'].add(ramo_txt)
            if td_txt and not td: nao_achou['tipo_documento'].add(td_txt)

            tipo_txt = valor(row, 'tipo_pessoa')
            # A planilha traz CPF com zeros a mais ("00011702650731"): vira sempre 11 (CPF) ou 14 (CNPJ)
            # dígitos, para achar o cliente que já existe em vez de criar outro.
            digitos = documento_canonico(valor(row, 'cpf_cnpj'), tipo_txt)
            if digitos:
                tipo_txt = 'Pessoa Jurídica' if len(digitos) == 14 else 'Pessoa Física'
            else:
                total['sem_cpf_cnpj'] += 1
            if len(digitos) == 14 and CNPJ().validate(digitos):
                cnpjs.add(digitos)

            nome = valor(row, 'cliente')
            celular, telefone = _so_digitos(valor(row, 'celular')), _so_digitos(valor(row, 'telefone'))
            if len(telefone) == 11 and not celular:       # 11 dígitos = celular com DDD (Telefone guarda 10)
                celular, telefone = telefone, ''
            cliente_obj = sincronizar_cliente(
                cpf_cnpj=digitos, nome=nome, nome_social=valor(row, 'nome_social'),
                celular=celular, telefone=telefone, email=valor(row, 'email'), tipo_pessoa=tipo_txt,
                endereco=_endereco(valor, row), receita_manda_no_nome=True)
            dados_cliente = {
                'tipo_pessoa': tipo_txt[:50], 'cpf_cnpj': digitos[:50], 'cliente': nome[:200],
                'nome_social': valor(row, 'nome_social')[:200], 'celular': celular[:50],
                'telefone': telefone[:50], 'email': valor(row, 'email')[:150],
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
    # CNPJ: o card Clientes é atualizado direto da Receita, em segundo plano (respeita o limite da API)
    cnpjs_na_fila = consulta_cnpj_fila.enfileirar(
        cnpjs, 'Consórcio - ' + request.POST.get('arquivo', ''), request.user) if cnpjs else 0
    registrar_auditoria_backend(usuario=request.user, acao="Importou", detalhe=f"Consórcio ({total['importados']} registos)")
    return JsonResponse({'ok': True, **total, 'clientes_ligados': clientes_ligados, 'cnpjs_na_fila': cnpjs_na_fila,
                         'nao_achou': {k: sorted(v)[:15] for k, v in nao_achou.items() if v}})
