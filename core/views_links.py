"""Links favoritos: card fixo da página inicial com logos clicáveis (ex.: seguradoras) que levam
direto ao site. Todos os usuários veem e clicam; só gestor/superuser cadastra, edita e apaga."""
import os

from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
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


@login_required
def links_grupo(request, grupo):
    info = GRUPOS_LINKS.get(grupo)
    if not info:
        raise Http404
    return render(request, 'core/links/grupo.html', {
        'grupo': grupo, 'info': info,
        'links': LinkFavorito.objects.filter(grupo=grupo),
        'pode_gerenciar': pode_gerenciar_links(request.user),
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
    foto = request.FILES.get('foto')
    remover_foto = request.POST.get('remover_foto') == '1'

    if not link.lower().startswith(('http://', 'https://')) or len(link) > 500 or ' ' in link:
        return JsonResponse({'ok': False, 'erro': 'Informe um link válido, começando com http:// ou https://.'}, status=400)
    if foto:
        erro = _validar_logo(foto)
        if erro:
            return JsonResponse({'ok': False, 'erro': erro}, status=400)
    tera_foto = bool(foto) or (bool(editando and editando.imagem) and not remover_foto)
    if not nome and not tera_foto:
        return JsonResponse({'ok': False, 'erro': 'Informe a foto ou o nome.'}, status=400)

    if editando:
        item = editando
    else:
        ultima = LinkFavorito.objects.filter(grupo=grupo).aggregate(m=Max('ordem'))['m']
        item = LinkFavorito(grupo=grupo, ordem=(ultima or 0) + 1)
    item.nome = nome
    item.link = link
    if not item.pk:
        item.save()  # precisa do ID antes de gravar a foto (LOGO-<id>)
    if foto or remover_foto:
        if item.imagem:
            item.imagem.delete(save=False)
    if foto:
        item.imagem.save(foto.name, foto, save=False)
    item.save()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def links_excluir(request, grupo, id):
    if not pode_gerenciar_links(request.user):
        return JsonResponse({'ok': False, 'erro': 'Só gestor ou superusuário pode alterar os links.'}, status=403)
    item = get_object_or_404(LinkFavorito, id=id, grupo=grupo)
    if item.imagem:
        item.imagem.delete(save=False)
    item.delete()
    return JsonResponse({'ok': True})


@login_required
def links_logo(request, id):
    item = get_object_or_404(LinkFavorito, id=id)
    if not item.imagem:
        raise Http404
    try:
        arquivo = item.imagem.open('rb')
    except FileNotFoundError:
        raise Http404
    extensao = os.path.splitext(item.imagem.name)[1].lower()
    resposta = FileResponse(arquivo, content_type=LOGO_CONTENT_TYPE.get(extensao, 'application/octet-stream'))
    resposta['X-Content-Type-Options'] = 'nosniff'
    resposta['Cache-Control'] = 'private, max-age=300'
    return resposta
