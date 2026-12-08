"""Links favoritos: card fixo da página inicial com logos clicáveis (ex.: seguradoras) que levam
direto ao site. Todos os usuários veem e clicam; só gestor/superuser cadastra, edita e apaga."""
import os
import unicodedata

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, render
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from .models import LinkFavorito, PerfilUsuario

# Grupos (sub-cards) da página "Links favoritos". Por enquanto só o COCEN.
GRUPOS_LINKS = {
    'cocen': {'titulo': 'COCEN', 'subtitulo': 'Acesso rápido aos sites das seguradoras', 'icone': 'fas fa-building'},
}

LOGO_TIPOS = {
    '.png': b'\x89PNG\r\n\x1a\n',
    '.jpg': b'\xff\xd8\xff',
    '.jpeg': b'\xff\xd8\xff',
    '.gif': b'GIF8',
    '.webp': b'RIFF',
}
LOGO_CONTENT_TYPE = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                     '.gif': 'image/gif', '.webp': 'image/webp'}
LOGO_TAMANHO_MAX = 2 * 1024 * 1024


def pode_gerenciar_links(user):
    """Superuser ou gestor (nível 3 em qualquer card) cadastra/edita/apaga os links."""
    if user.is_superuser:
        return True
    perfil = PerfilUsuario.objects.filter(usuario=user).first()
    if not perfil:
        return False
    return any(
        f.get_internal_type() == 'IntegerField' and getattr(perfil, f.name, 0) == 3
        for f in perfil._meta.get_fields() if hasattr(f, 'get_internal_type')
    )


def pode_gerenciar_fotos(user):
    """Só o superusuário envia fotos novas e escolhe fotos da biblioteca (pasta anexos/logos)."""
    return bool(user.is_superuser)


def _pasta_logos():
    return os.path.realpath(str(settings.BASE_DIR / 'anexos' / 'logos'))


def _caminho_seguro_logo(nome):
    """Caminho absoluto de uma logo da biblioteca, ou None se o nome for inválido/fora da pasta."""
    if not nome or os.path.splitext(nome)[1].lower() not in LOGO_TIPOS:
        return None
    base = _pasta_logos()
    caminho = os.path.realpath(os.path.join(base, nome))
    if not caminho.startswith(base + os.sep) or not os.path.isfile(caminho):
        return None
    return caminho


def listar_biblioteca():
    """Nomes (relativos à pasta anexos/logos) de todas as imagens já salvas."""
    base = _pasta_logos()
    achados = []
    for raiz, _, arquivos in os.walk(base):
        for a in arquivos:
            if os.path.splitext(a)[1].lower() in LOGO_TIPOS:
                achados.append(os.path.relpath(os.path.join(raiz, a), base).replace(os.sep, '/'))
    return sorted(achados, key=str.lower)


def _validar_logo(arquivo):
    extensao = os.path.splitext(arquivo.name)[1].lower()
    if extensao not in LOGO_TIPOS:
        return 'A foto precisa ser uma imagem (PNG, JPG, GIF ou WEBP).'
    if arquivo.size == 0:
        return 'A foto está vazia.'
    if arquivo.size > LOGO_TAMANHO_MAX:
        return 'A foto é maior que 2 MB. Envie uma imagem menor.'
    inicio = arquivo.read(16)
    arquivo.seek(0)
    if not inicio.startswith(LOGO_TIPOS[extensao]) or (extensao == '.webp' and inicio[8:12] != b'WEBP'):
        return 'O conteúdo do arquivo não bate com o tipo informado. Envie uma imagem de verdade.'
    return ''


@login_required
def links_index(request):
    """Página do card "Links favoritos": mostra os sub-cards (grupos)."""
    grupos = [{'chave': k, **v, 'qtd': LinkFavorito.objects.filter(grupo=k).count()} for k, v in GRUPOS_LINKS.items()]
    return render(request, 'core/links/index.html', {'grupos': grupos})


def _chave_alfabetica(nome):
    # Sem acento e sem diferença de maiúscula/minúscula; links antigos sem nome vão para o fim.
    sem_acento = ''.join(c for c in unicodedata.normalize('NFD', nome) if unicodedata.category(c) != 'Mn')
    return (not nome, sem_acento.casefold())


def _links_em_ordem_alfabetica(grupo):
    return sorted(LinkFavorito.objects.filter(grupo=grupo), key=lambda l: (_chave_alfabetica(l.nome), l.id))


@login_required
def links_grupo(request, grupo):
    info = GRUPOS_LINKS.get(grupo)
    if not info:
        raise Http404
    return render(request, 'core/links/grupo.html', {
        'grupo': grupo, 'info': info,
        'links': _links_em_ordem_alfabetica(grupo),
        'pode_gerenciar': pode_gerenciar_links(request.user),
        'pode_fotos': pode_gerenciar_fotos(request.user),
    })


@login_required
@require_POST
def links_salvar(request, grupo):
    if grupo not in GRUPOS_LINKS:
        raise Http404
    if not pode_gerenciar_links(request.user):
        return JsonResponse({'ok': False, 'erro': 'Só gestor ou superusuário pode alterar os links.'}, status=403)

    editando = None
    if request.POST.get('id'):
        editando = get_object_or_404(LinkFavorito, id=request.POST.get('id'), grupo=grupo)

    nome = (request.POST.get('nome') or '').strip()[:80]
    link = (request.POST.get('link') or '').strip()
    # Foto: só o superusuário mexe (enviar nova, escolher da biblioteca ou remover). Para o
    # gestor esses campos são ignorados: ele só altera nome e link.
    pode_fotos = pode_gerenciar_fotos(request.user)
    foto = request.FILES.get('foto') if pode_fotos else None
    existente = (request.POST.get('foto_existente') or '').strip() if pode_fotos else ''
    remover_foto = pode_fotos and request.POST.get('remover_foto') == '1'

    if not link.lower().startswith(('http://', 'https://')) or len(link) > 500 or ' ' in link:
        return JsonResponse({'ok': False, 'erro': 'Informe um link válido, começando com http:// ou https://.'}, status=400)
    if foto:
        erro = _validar_logo(foto)
        if erro:
            return JsonResponse({'ok': False, 'erro': erro}, status=400)
    if existente and not foto and not _caminho_seguro_logo(existente):
        return JsonResponse({'ok': False, 'erro': 'A foto escolhida não existe mais na pasta de logos.'}, status=400)
    if not nome:
        return JsonResponse({'ok': False, 'erro': 'Informe o nome (obrigatório: os cards ficam em ordem alfabética pelo nome).'}, status=400)

    if editando:
        item = editando
    else:
        ultima = LinkFavorito.objects.filter(grupo=grupo).aggregate(m=Max('ordem'))['m']
        item = LinkFavorito(grupo=grupo, ordem=(ultima or 0) + 1)
    item.nome = nome
    item.link = link
    # A foto só é referenciada: o arquivo fica na biblioteca (anexos/logos) e pode servir a
    # vários links, então excluir/trocar um link nunca apaga o arquivo da pasta.
    if remover_foto:
        item.imagem = ''
    if existente and not foto:
        item.imagem = existente
    if foto:
        extensao = os.path.splitext(foto.name)[1].lower()
        base = slugify(os.path.splitext(os.path.basename(foto.name))[0])[:60] or 'logo'
        item.imagem = item.imagem.storage.save(base + extensao, foto)  # nome repetido ganha sufixo
    item.save()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def links_excluir(request, grupo, id):
    if not pode_gerenciar_links(request.user):
        return JsonResponse({'ok': False, 'erro': 'Só gestor ou superusuário pode alterar os links.'}, status=403)
    item = get_object_or_404(LinkFavorito, id=id, grupo=grupo)
    item.delete()  # a foto continua na biblioteca (anexos/logos) para outros links
    return JsonResponse({'ok': True})


@login_required
def links_logo(request, id):
    item = get_object_or_404(LinkFavorito, id=id)
    caminho = _caminho_seguro_logo(item.imagem.name) if item.imagem else None
    if not caminho:
        raise Http404
    return _resposta_imagem(caminho)


def _resposta_imagem(caminho):
    extensao = os.path.splitext(caminho)[1].lower()
    resposta = FileResponse(open(caminho, 'rb'), content_type=LOGO_CONTENT_TYPE.get(extensao, 'application/octet-stream'))
    resposta['X-Content-Type-Options'] = 'nosniff'
    resposta['Cache-Control'] = 'private, max-age=300'
    return resposta


@login_required
def links_biblioteca(request):
    """Lista as imagens já salvas em anexos/logos (só superusuário, para o botão 'Fotos já salvas')."""
    if not pode_gerenciar_fotos(request.user):
        return JsonResponse({'ok': False, 'erro': 'Acesso negado.'}, status=403)
    return JsonResponse({'ok': True, 'fotos': [
        {'nome': n, 'url': reverse('links_logo_arquivo', args=[n])} for n in listar_biblioteca()]})


@login_required
def links_logo_arquivo(request, nome):
    caminho = _caminho_seguro_logo(nome)
    if not caminho:
        raise Http404
    return _resposta_imagem(caminho)
