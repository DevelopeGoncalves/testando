from core.auditoria import registrar_auditoria_backend

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from django.db.models.signals import post_delete, post_save
from decimal import Decimal
from .models import AcompanhamentoEmissao, Cliente, RegistroProducao, FinanceiroHabitacional
from .banestes1 import cruzar_ao_salvar, espelhar

@receiver(user_logged_in)
def funcao_ao_logar(request, user, **kwargs):
    registrar_auditoria_backend(usuario=request.user, acao="Entrou", detalhe="Integra Banescor")

@receiver(user_logged_out)
def funcao_ao_deslogar(request, user, **kwargs):
    registrar_auditoria_backend(usuario=request.user, acao="Saiu", detalhe="Integra Banescor")

# O card Clientes e a base do cadastro: alterou ali (nome, e-mail, celular,
# telefone, nome social, CPF/CNPJ), a mudanca desce na hora para os registos
# de producao do Odonto/Habitacional e para a ficha de Vendas (Novo, Base Novo,
# Renovação, Endosso) ligados aquele cliente.
@receiver(post_save, sender=Cliente)
def espelhar_cliente_nos_registros(sender, instance, created, raw=False, update_fields=None, **kwargs):
    # Cliente novo (ou que ainda não cruzou): completa com os dados do card Clientes do Banco, pelo CPF
    if not raw and (created or update_fields is None or {'cpf_cnpj', 'nome'} & set(update_fields)):
        cruzar_ao_salvar(instance, created)
    espelhar(instance)


@receiver(post_save, sender=RegistroProducao)
def criar_financeiro_habitacional(sender, instance, created, **kwargs):
    if instance.fase == 'EMITIDOS' and instance.chave_unica:
        if instance.agrupamento and 'habitacional' in instance.agrupamento.agrupamento.lower():
            
            FinanceiroHabitacional.objects.get_or_create(
                registro_producao=instance,
                defaults={
                    'matricula_colaborador': instance.colaborador,
                    'valor': Decimal('100.00'),
                    'data_processamento': None
                }
            )


# Anexo do acompanhamento da Emissão: se o acompanhamento for excluído, apaga também o arquivo
# da pasta anexos/ (pra não acumular lixo no servidor).
@receiver(post_delete, sender=AcompanhamentoEmissao)
def apagar_arquivo_do_anexo(sender, instance, **kwargs):
    if instance.anexo:
        instance.anexo.delete(save=False)
