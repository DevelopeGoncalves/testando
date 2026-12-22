# Arruma clientes duplicados pelo mesmo CPF/CNPJ gravado de formas diferentes
# (ex.: "00011702650731" e "11702650731" são a mesma pessoa).
#
#   python manage.py unificar_clientes --simular     (só mostra)
#   python manage.py unificar_clientes               (grava)
#
# Fica o cadastro mais antigo. Nome, celular, telefone e e-mail passam a ser os do cadastro mais novo
# (o que veio por último na planilha); os outros campos só completam o que estava vazio. Os registros
# de Produção e de Vendas do duplicado passam para o cadastro que ficou.
from django.core.management.base import BaseCommand
from django.db import transaction

from core.clientes_sync import documento_canonico
from core.models import Cliente

MAIS_NOVO_VALE = ('nome', 'celular', 'telefone', 'email')


class Command(BaseCommand):
    help = 'Junta clientes duplicados com o mesmo CPF/CNPJ e corrige o número gravado com zeros a mais.'

    def add_arguments(self, parser):
        parser.add_argument('--simular', action='store_true', help='Só mostra o que seria feito, sem gravar.')

    def handle(self, *args, **opcoes):
        simular = opcoes['simular']
        grupos = {}
        for c in Cliente.objects.select_related('tipo_pessoa').order_by('id'):
            doc = documento_canonico(c.cpf_cnpj, c.tipo_pessoa.tipo_pessoa if c.tipo_pessoa else '')
            if doc:
                grupos.setdefault(doc, []).append(c)

        corrigidos = apagados = 0
        with transaction.atomic():
            for doc, clientes in grupos.items():
                fica, repetidos = clientes[0], clientes[1:]
                if not repetidos and fica.cpf_cnpj == doc:
                    continue
                if repetidos:
                    self.stdout.write(f'{doc}: {len(clientes)} cadastros -> fica o #{fica.id} ({fica.nome})')
                    apagados += len(repetidos)
                else:
                    corrigidos += 1
                if simular:
                    continue
                for outro in repetidos:
                    for campo in Cliente._meta.concrete_fields:
                        if campo.name in ('id', 'cpf_cnpj'):
                            continue
                        valor = getattr(outro, campo.attname)
                        # nome igual ao próprio número = cadastro que entrou sem nome
                        if not valor or (campo.name == 'nome' and str(valor).isdigit()):
                            continue
                        if campo.name in MAIS_NOVO_VALE or not getattr(fica, campo.attname):
                            setattr(fica, campo.attname, valor)
                    for rel in Cliente._meta.related_objects:
                        rel.related_model._base_manager.filter(**{rel.field.name: outro}).update(**{rel.field.name: fica})
                    outro.delete()
                fica.cpf_cnpj = doc
                fica.save()      # o signal espelha os dados nos registros ligados

        self.stdout.write(self.style.SUCCESS(
            f'Cadastros repetidos juntados: {apagados}\nCPF/CNPJ só corrigidos (sem repetição): {corrigidos}'))
        if simular:
            self.stdout.write(self.style.WARNING('Modo simulação: nada foi gravado.'))
