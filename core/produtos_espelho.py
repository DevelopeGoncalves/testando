"""Produtos que usam o fluxo do Consórcio (Produção e Financeiro > Extrato): Consórcio e Banescap.

As telas e as regras são as mesmas; cada produto tem as suas próprias tabelas, permissões e endereços."""
from dataclasses import dataclass

from . import models


@dataclass(frozen=True)
class ProdutoEspelho:
    chave: str               # 'consorcio' / 'banescap' (usada nas permissões e nos endereços)
    nome: str
    trecho: str              # trecho do nome do Agrupamento
    administradora: str = ''  # Consórcio tem o nível "Embracon" antes das opções de importação

    def agrupamento(self):
        return models.Agrupamento.objects.filter(agrupamento__icontains=self.trecho).first()

    def _modelo(self, prefixo):
        return getattr(models, prefixo + self.chave.capitalize())

    @property
    def Extrato(self):
        return self._modelo('Extrato')

    @property
    def ParametrosExtrato(self):
        return self._modelo('ParametrizacaoExtrato')

    @property
    def Parametros(self):
        return self._modelo('Parametrizacao')

    @property
    def Depara(self):
        return self._modelo('CompatibilidadeSeguradora')


PRODUTOS = {
    'consorcio': ProdutoEspelho('consorcio', 'Consórcio', 'cons', 'Embracon'),
    'banescap': ProdutoEspelho('banescap', 'Banescap', 'banescap'),
}
