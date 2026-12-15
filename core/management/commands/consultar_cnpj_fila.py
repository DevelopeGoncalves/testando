from django.core.management.base import BaseCommand

from core import consulta_cnpj_fila


class Command(BaseCommand):
    help = ('Processa a fila de Consulta CNPJ (Base > Processamentos) e fica esperando novos CNPJs. '
            'Deixe rodando no servidor; Ctrl+C para parar. O que ficou na fila é retomado ao ligar de novo.')

    def handle(self, *args, **opcoes):
        self.stdout.write('Consultando a fila de CNPJs... (Ctrl+C para parar)')
        try:
            consulta_cnpj_fila.rodar_para_sempre()
        except KeyboardInterrupt:
            self.stdout.write('Parado.')
