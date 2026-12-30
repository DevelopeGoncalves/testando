import os
import re
import unicodedata
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models, transaction
from django.db.models import F
from django.contrib.auth.models import User
from django.utils import timezone
from django.core.validators import MinValueValidator, MaxValueValidator

class Colaborador(models.Model):
    # Ligação com a tabela de Agências
    unidade = models.ForeignKey('Unidade', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Unidade (CID)")
    
    matricula = models.CharField("Matrícula", max_length=50, blank=True, null=True)
    colaborador = models.CharField("Nome do Colaborador", max_length=150)
    nome_social = models.CharField("Nome Social", max_length=150, blank=True, null=True)
    cpf = models.CharField("CPF", max_length=20, blank=True, null=True)

    funcao = models.IntegerField("Função", blank=True, null=True)
    
    suspenso = models.BooleanField("Suspenso", default=False)
    impedido = models.BooleanField("Impedido", default=False)
    inativo = models.BooleanField("Inativo", default=False)
    
    observacoes = models.TextField("Observações", blank=True, null=True) 
    
    # O auto_now=True faz o Django atualizar essa data/hora sozinho sempre que salvar
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    # NOVOS CAMPOS PARA ESTAGIÁRIOS
    data_inicio_emprego = models.DateField("Data de Início no Emprego", blank=True, null=True)
    data_fim_emprego = models.DateField("Data de fim no Emprego", blank=True, null=True)

    def __str__(self):
        # Mostra o nome social se tiver, senão mostra o nome de registro
        return self.nome_social if self.nome_social else self.colaborador

    # alex: "matrícula - nome" para o campo de responsável (pesquisa por matrícula ou nome)
    @property
    def matricula_nome(self):
        nome = self.nome_social or self.colaborador
        return f"{self.matricula} - {nome}" if self.matricula else nome

class Contratado(models.Model):
    TIPO_PESSOA_CHOICES = [
        ('F', 'Física'),
        ('J', 'Jurídica'),
    ]
    # Tamanho 1, Obrigatório (sem blank/null)
    tipo_pessoa = models.CharField("Tipo de Pessoa", max_length=1, choices=TIPO_PESSOA_CHOICES)
    
    cpf_cnpj = models.CharField("CPF / CNPJ", max_length=14, unique=True)
    contratado = models.CharField("Contratado", max_length=60)
    matricula = models.CharField("Matrícula", max_length=9, blank=True, null=True)
    numero_dependente = models.IntegerField("Nº Dependentes", blank=True, null=True)
    celular = models.CharField("Celular", max_length=11, blank=True, null=True)
    telefone = models.CharField("Telefone", max_length=10, blank=True, null=True)
    email = models.EmailField("Email", max_length=80, blank=True, null=True)
    
    # Dados Bancários
    banco = models.CharField("Banco", max_length=4, blank=True, null=True)
    unidade = models.CharField("Agência", max_length=4, blank=True, null=True)
    conta_corrente = models.CharField("Conta Corrente", max_length=20, blank=True, null=True)
    
    # Data
    celebrado_em = models.DateField("Celebrado em", blank=True, null=True)
    
    # Observações (Tamanho 50)
    observacoes = models.CharField("Observações", max_length=50, blank=True, null=True)

    def __str__(self): 
        return self.contratado

class Seguradora(models.Model):
    cod_seguradora = models.CharField("Cód. Seguradora", max_length=9, unique=True, null=True)
    seguradora = models.CharField("Seguradora", max_length=50, null=True)
    cnpj = models.CharField("CNPJ", max_length=14, blank=True)
    observacoes = models.CharField("Observações", max_length=80, blank=True, null=True)
    # Card Emissão: True = as vendas dessa seguradora vão pro Banseg, False = ficam em Outras cias,
    # vazio (None) = ninguém escolheu ainda (vale o nome: Banestes Seguros = Banseg).
    # Escolhido no botão do título da Emissão (Produção > Vendas > Emissão).
    banseg = models.BooleanField("Vai para o Banseg (Emissão)", null=True, blank=True, default=None)

    def __str__(self):
        return f"{self.cod_seguradora} - {self.seguradora}"

class TipoDocumento(models.Model):
    tipo_documento = models.CharField("Tipo de Documento", max_length=12, unique=True, null=True)
    observacoes = models.CharField("Observações", max_length=50, blank=True, null=True)

    def __str__(self): 
        return self.tipo_documento
    
class TipoPessoa(models.Model):
    #  Aqui O Django vai usar apenas o ID numérico automático, troquei o numeor por letra 
    tipo_pessoa = models.CharField("Tipo de Pessoa", max_length=50)
    observacoes = models.CharField("Observações", max_length=100, blank=True, null=True)

    def __str__(self):
        return self.tipo_pessoa

# Classe Cliente vai ser utilizando a chave estrangeira do card vulgo (tabela) TipoPessoa
class Cliente(models.Model):
    tipo_pessoa = models.ForeignKey('TipoPessoa', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Tipo de Pessoa")
    cpf_cnpj = models.CharField("CPF / CNPJ", max_length=14, blank=True, unique=True, null=True)
    nome = models.CharField("Nome", max_length=150, null=True)
    nome_social = models.CharField("Nome Social", max_length=60, blank=True)
    celular = models.CharField("Celular", max_length=11, blank=True, null=True)
    telefone = models.CharField("Telefone", max_length=10, blank=True)
    email = models.EmailField("Email", max_length=80, blank=True)
    observacoes = models.CharField("Observações", max_length=80, blank=True, null=True)

    # --- Dados completos do cliente (todos opcionais: os cadastros que já existem continuam iguais) ---
    SEXO_CHOICES = [('M', 'Masculino'), ('F', 'Feminino'), ('O', 'Outro / Não informar')]
    ESTADO_CIVIL_CHOICES = [('SOLTEIRO', 'Solteiro(a)'), ('CASADO', 'Casado(a)'), ('UNIAO', 'União estável'),
                            ('DIVORCIADO', 'Divorciado(a)'), ('VIUVO', 'Viúvo(a)'), ('SEPARADO', 'Separado(a)')]
    PORTE_CHOICES = [('MEI', 'MEI'), ('ME', 'Microempresa (ME)'), ('EPP', 'Empresa de pequeno porte (EPP)'),
                     ('MEDIO', 'Médio porte'), ('GRANDE', 'Grande porte')]
    UF_CHOICES = [(u, u) for u in ['AC', 'AL', 'AP', 'AM', 'BA', 'CE', 'DF', 'ES', 'GO', 'MA', 'MT', 'MS', 'MG', 'PA',
                                   'PB', 'PR', 'PE', 'PI', 'RJ', 'RN', 'RS', 'RO', 'RR', 'SC', 'SP', 'SE', 'TO']]

    # Pessoa Física
    data_nascimento = models.DateField("Data de nascimento", blank=True, null=True)
    sexo = models.CharField("Sexo", max_length=1, choices=SEXO_CHOICES, blank=True, default='')
    estado_civil = models.CharField("Estado civil", max_length=12, choices=ESTADO_CIVIL_CHOICES, blank=True, default='')
    nome_mae = models.CharField("Nome da mãe", max_length=60, blank=True, default='')
    rg = models.CharField("RG", max_length=20, blank=True, default='')
    orgao_emissor = models.CharField("Órgão emissor / UF", max_length=20, blank=True, default='')
    profissao = models.CharField("Profissão", max_length=60, blank=True, default='')
    # Pessoa Jurídica (a Razão social é o campo "nome")
    nome_fantasia = models.CharField("Nome fantasia", max_length=60, blank=True, default='')
    data_abertura = models.DateField("Data de abertura", blank=True, null=True)
    inscricao_estadual = models.CharField("Inscrição estadual", max_length=20, blank=True, default='')
    inscricao_municipal = models.CharField("Inscrição municipal", max_length=20, blank=True, default='')
    atividade = models.CharField("Ramo de atividade", max_length=80, blank=True, default='')
    porte = models.CharField("Porte", max_length=8, choices=PORTE_CHOICES, blank=True, default='')
    site = models.CharField("Site", max_length=100, blank=True, default='')
    responsavel_nome = models.CharField("Responsável legal", max_length=60, blank=True, default='')
    responsavel_cpf = models.CharField("CPF do responsável", max_length=14, blank=True, default='')
    responsavel_cargo = models.CharField("Cargo do responsável", max_length=40, blank=True, default='')
    # Endereço (Física e Jurídica)
    cep = models.CharField("CEP", max_length=9, blank=True, default='')
    logradouro = models.CharField("Logradouro", max_length=100, blank=True, default='')
    numero = models.CharField("Número", max_length=10, blank=True, default='')
    complemento = models.CharField("Complemento", max_length=60, blank=True, default='')
    bairro = models.CharField("Bairro", max_length=60, blank=True, default='')
    cidade = models.CharField("Cidade", max_length=60, blank=True, default='')
    uf = models.CharField("UF", max_length=2, choices=UF_CHOICES, blank=True, default='')
    codigo_municipio_ibge = models.CharField("Cód. município (IBGE)", max_length=7, blank=True, default='')
    # Vem da Consulta CNPJ (Receita); não é digitado na ficha
    situacao_cadastral = models.CharField("Situação cadastral", max_length=40, blank=True, default='')

    # --- Cruzamento com o card Clientes do Banco, pelo CPF (ver "Cruzamento" em core/banestes1.py) ---
    CRUZADO, NAO_ACHOU, NOME_DIFERENTE = 'CRUZADO', 'NAO_ACHOU', 'NOME'
    BANCO_CHOICES = [(CRUZADO, 'Cruzado'), (NAO_ACHOU, 'Não está no banco'), (NOME_DIFERENTE, 'Nome diferente no banco')]
    banco = models.ForeignKey('ClienteBanestes1', on_delete=models.SET_NULL, null=True, blank=True, editable=False,
                              related_name='clientes_banescor', verbose_name="Cadastro no banco")
    banco_situacao = models.CharField("Cruzamento", max_length=10, choices=BANCO_CHOICES, blank=True, default='', editable=False)
    banco_em = models.DateTimeField("Dados do banco recebidos em", null=True, blank=True, editable=False)
    # {'visto': o que o banco informava no último cruzamento, 'antes': o que o banco substituiu aqui}
    banco_dados = models.JSONField(default=dict, blank=True, editable=False)

    def __str__(self): 
        return self.nome

    @property
    def documento_formatado(self):
        """CPF (000.000.000-00) ou CNPJ (00.000.000/0000-00), conforme o tamanho; outro formato fica como está."""
        d = ''.join(ch for ch in (self.cpf_cnpj or '') if ch.isdigit())
        if len(d) == 11:
            return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'
        if len(d) == 14:
            return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}'
        return self.cpf_cnpj or ''

    @property
    def cruzamento(self):
        """Como está o cruzamento com Clientes do Banco (só CPF: o CNPJ vem da Receita)."""
        digitos = ''.join(ch for ch in (self.cpf_cnpj or '') if ch.isdigit())
        if not digitos:
            return 'Sem CPF/CNPJ'
        return self.get_banco_situacao_display() or ('CNPJ (Receita)' if len(digitos) > 11 else 'Ainda não cruzado')

    @property
    def faltando(self):
        """O que ainda falta no cadastro, para completar."""
        falta = [nome for nome, tem in (('CPF/CNPJ', self.cpf_cnpj), ('Endereço', self.logradouro and self.cidade),
                                        ('Telefone', self.celular or self.telefone), ('E-mail', self.email)) if not tem]
        return ', '.join(falta)

# TABELAS DE HIERARQUIA E AGRUPAMENTO

class Agrupamento(models.Model):
    agrupamento = models.CharField("Agrupamento", max_length=150, unique=True)
    inativo = models.BooleanField("Inativo", default=False)
    ordem_apresentacao = models.IntegerField("Ordem de Apresentação", blank=True, null=True)
    observacoes = models.TextField("Observações", blank=True, null=True)

    def __str__(self):
        return self.agrupamento

class Produto(models.Model):
    agrupamento = models.ForeignKey('Agrupamento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Agrupamento")
    produto = models.CharField("Produto", max_length=150, unique=True)
    inativo = models.BooleanField("inativo", default=False)
    divulgacao_ativa = models.BooleanField("Divulgação Ativa", default=False)
    prioridade_divulgacao = models.IntegerField("Prioridade de Divulgação", blank=True, null=True)
    
    mes_producao_em_aberto = models.DateField("Mês Production em Aberto", blank=True, null=True)
    mes_folha_pagamento_em_aberto = models.DateField("Mês Folha Pgto em Aberto", blank=True, null=True)
    
    observacoes = models.TextField("Observações", blank=True, null=True)

    def __str__(self):
        return self.produto

class EstadoAnbima(models.Model):
    uf = models.CharField("UF", max_length=2)
    estado = models.CharField("Estado", max_length=50)
    uf_estado = models.CharField("UF - Estado", max_length=60, blank=True)
    ordem_apresentacao = models.IntegerField("Ordem de Apresentação", default=0)

    def save(self, *args, **kwargs):
        self.uf = (self.uf or '').strip().upper()
        # padroniza o Estado: 1ª letra maiúscula e o resto minúsculo
        # (ex.: "SÃO PAULO" ou "são paulo" -> "São paulo")
        self.estado = (self.estado or '').strip().capitalize()
        self.uf_estado = f"{self.uf} - {self.estado}".strip(' -')
        super().save(*args, **kwargs)

    def __str__(self):
        return self.uf_estado

    class Meta:
        verbose_name = "Estado (ANBIMA)"
        verbose_name_plural = "Estados (ANBIMA)"
        ordering = ['ordem_apresentacao', 'uf']

class FundoAnbima(models.Model):
    cnpj_fundo = models.CharField("CNPJ Fundo", max_length=20, blank=True, null=True)
    nome_fundo = models.CharField("Nome do Fundo", max_length=150, unique=True)
    codigo_anbima = models.CharField("Código ANBIMA", max_length=20, blank=True, null=True)
    ordem_apresentacao = models.IntegerField("Ordem de Apresentação", default=0)

    def __str__(self):
        return self.nome_fundo

    class Meta:
        verbose_name = "Fundo (ANBIMA)"
        verbose_name_plural = "Valores por Fundos (ANBIMA)"
        ordering = ['ordem_apresentacao', 'nome_fundo']

class Unidade(models.Model):
    superintendencia = models.CharField("Superintendência", max_length=150, null=True, blank=True)
    cid_unidade = models.CharField("CID Unidade", max_length=4, unique=True)
    unidade_original = models.CharField("Nome original da unidade", max_length=50, null=True, blank=True)
    unidade = models.CharField("Unidade", max_length=50)
    grupo = models.CharField("Grupo", max_length=3, null=True, blank=True)
    matricula_gg = models.IntegerField("Matrícula Gerente Geral do mês anterior ao da folha", null=True, blank=True)
    matricula_superintendente = models.CharField("Matrícula do Superintendente", max_length=50, null=True, blank=True)
    inativada = models.BooleanField("Inativada", default=False)
    inatualizavel = models.BooleanField("Não atualizar automaticamente", default=False)
    observacoes = models.CharField("Observações", max_length=50, blank=True, null=True)
    atualizada_em = models.DateTimeField("Atualizada em", null=True, blank=True)


    def __str__(self):
        return f"{self.cid_unidade} - {self.unidade}"

    class Meta:
        verbose_name = "Unidade"
        verbose_name_plural = "Unidades"
        ordering = ['cid_unidade']

class Ramo(models.Model):
    produto = models.ForeignKey('Produto', on_delete=models.CASCADE, verbose_name="Produto", null=True, blank=True)
    cod_grupo = models.IntegerField("Cód. Grupo SUSEP", blank=True, null=True)
    grupo = models.CharField("Grupo SUSEP", max_length=150, blank=True, null=True)
    cod_ramo = models.IntegerField("Cód. Ramo", unique=True, null=True) 
    ramo = models.CharField("Ramo", max_length=150, unique=True, null=True)
    
    cod_ppo_volume = models.CharField("Cód. PPO Vol.", max_length=150, blank=True, null=True)
    cod_ppo_rateio = models.CharField("Cód. PPO Rat.", max_length=150, blank=True, null=True)
    verba_repasse_folha = models.CharField("Verba Repasse", max_length=150, blank=True, null=True)
    verba_estorno_folha = models.CharField("Verba Estorno", max_length=150, blank=True, null=True)
    
    grupo_e_ramo = models.CharField("Grupo e Ramo", max_length=150, blank=True, unique=True, null=True)
    inativo = models.BooleanField("Inativo", default=False)
    observacoes = models.TextField("Observações", blank=True, null=True)

    def save(self, *args, **kwargs):
        cod_str = str(self.cod_ramo) if self.cod_ramo else ""
        grupo_str = str(self.grupo) if self.grupo else ""
        ramo_str = str(self.ramo) if self.ramo else ""
        partes = [p for p in [cod_str, grupo_str, ramo_str] if p]
        self.grupo_e_ramo = " | ".join(partes)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.grupo_e_ramo if self.grupo_e_ramo else f"{self.cod_ramo} - {self.ramo}"

class MetaMensal(models.Model):
    mes_referencia = models.DateField("Mês/Ano de Referência")
    unidade = models.ForeignKey(Unidade, on_delete=models.CASCADE, verbose_name="Unidade", null=True, blank=True)
    produto = models.ForeignKey(Produto, on_delete=models.CASCADE, verbose_name="Produto")
    meta = models.DecimalField("Valor da Meta", max_digits=15, decimal_places=2)
    percentual_fechado = models.DecimalField("% Fechado", max_digits=5, decimal_places=2, null=True, blank=True)
    observacoes = models.TextField("Observações", blank=True, null=True)

    def __str__(self):
        return f"Meta: {self.unidade} - {self.produto}"

    class Meta:
        verbose_name = "Meta Mensal"
        verbose_name_plural = "Metas Mensais"

class Apolice(models.Model):
    TIPO_CATEGORIA = [
        ('BANSEG', 'Banseg'),
        ('OUTRAS', 'Outras Cias'),
    ]
    TIPO_NEGOCIO = [
        ('NOVO', 'Negócio Novo'),
        ('RENOVACAO', 'Renovação'),
        ('ENDOSSO', 'Endosso'),
    ]
    
    categoria = models.CharField("Categoria", max_length=15, choices=TIPO_CATEGORIA, default='BANSEG')
    tipo_negocio = models.CharField("Tipo de Negócio", max_length=15, choices=TIPO_NEGOCIO, default='NOVO')
    agrupamento = models.ForeignKey('Agrupamento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Agrupamento")

    seg = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora", related_name='apolices_origem')
    ramo = models.ForeignKey('Ramo', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Ramo")
    tipo_documento = models.ForeignKey('TipoDocumento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Tipo de Documento")

    mod = models.CharField("Mod", max_length=20, blank=True, null=True)
    contrato = models.CharField("Contrato/Documento", max_length=50, blank=True, null=True)
    item = models.IntegerField("Item", blank=True, null=True)
    dt_venc = models.DateField("Dt Venc. / Fim Vigência", blank=True, null=True)
    
    nome = models.CharField("Nome", max_length=150)
    sexo = models.CharField("Sexo", max_length=1, blank=True, null=True)
    cid = models.CharField("Unidade/CID", max_length=20, blank=True, null=True)
    telefone = models.CharField("Telefone", max_length=20, blank=True, null=True)
    tipo_pessoa = models.CharField("Tipo Pessoa", max_length=1, blank=True, null=True)
    cpf_cnpj = models.CharField("CPF/CNPJ", max_length=18, blank=True, null=True)
    
    ordem = models.CharField("Ordem", max_length=20, blank=True, null=True)
    usuario = models.CharField("Usuário", max_length=50, blank=True, null=True)
    premio_liquido = models.DecimalField("Prêmio Líquido", max_digits=15, decimal_places=2, null=True, blank=True)
    seguradora_destino = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora Destino", related_name='apolices_destino')

    def __str__(self):
        return f"{self.contrato} - {self.nome}"

class MotivoNaoVenda(models.Model):
    motivo = models.CharField("Motivo Não Venda", max_length=100, unique=True, null=True)

    def __str__(self):
        return self.motivo

    class Meta:
        verbose_name = "Motivo Não Venda"
        verbose_name_plural = "Motivos Não Venda"
        ordering = ['motivo']

class Indicacao(models.Model):
    ENVIAR_ORCAMENTO = [
        ('Cliente', 'Cliente'),
        ('Indicador', 'Indicador'),
    ]

    ORIGEM_INFORMACAO = [
        ('WhatsApp', 'WhatsApp'),
        ('Planilha da internet', 'Planilha da internet'),
        ('Telefone', 'Telefone'),
        ('E-mail', 'E-mail'),
    ]

    carimbo_data_hora = models.DateTimeField("Carimbo de data/hora", null=True, blank=True)
    email = models.EmailField("Endereço de e-mail", blank=True, null=True)
    email_indicador_outro = models.EmailField("E-mail do indicador (se não for você)", blank=True, null=True)
    matricula_indicador = models.CharField("Matrícula do indicador", max_length=20, blank=True, null=True)
    nome_indicador = models.CharField("Nome completo do indicador", max_length=150, blank=True, null=True)
    cid_agencia = models.CharField("CID da agência", max_length=10, blank=True, null=True)
    telefone_indicador = models.CharField("Telefone ou celular do indicador", max_length=20, blank=True, null=True)
    enviar_orcamento_para = models.CharField("Enviar orçamento para", max_length=15, choices=ENVIAR_ORCAMENTO, blank=True, null=True)
    origem_informacao = models.CharField("Origem da informação", max_length=30, choices=ORIGEM_INFORMACAO, blank=True, null=True)

    # validador cpf alex: relacionamento com Base > Formularios > Tipos de pessoa
    # (mesma tabela do card Clientes) - decide se o documento abaixo e validado
    # como CPF (Pessoa Fisica) ou CNPJ (Pessoa Juridica).
    tipo_pessoa = models.ForeignKey(
        'TipoPessoa', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Tipo de Pessoa'
    )
    nome_cliente = models.CharField("Nome completo do cliente", max_length=150, blank=True, null=True)
    telefone_cliente = models.CharField("Telefone ou celular do cliente", max_length=20, blank=True, null=True)
    cpf_cliente = models.CharField("CPF do cliente", max_length=18, blank=True, null=True)
    email_cliente = models.EmailField("E-mail do cliente", blank=True, null=True)
    # ID do cadastro do cliente (Base > Formularios > Clientes). Preenchido
    # automaticamente ao salvar, a partir do CPF informado na ficha.
    cliente_cadastro = models.ForeignKey(
        'Cliente', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='indicacoes_novo', verbose_name='Cliente (cadastro)'
    )
    produto = models.CharField("Produto", max_length=100, blank=True, null=True)
    dados_veiculo = models.CharField("Dados do veículo (modelo, ano e placa)", max_length=200, blank=True, null=True)
    possui_seguro = models.CharField("Cliente já possui seguro?", max_length=10, blank=True, null=True)
    observacoes = models.TextField("Observações", blank=True, null=True)

    # --- Vínculo com a apólice (mesmos cadastros usados em Produção) ---
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    ramo = models.ForeignKey('Ramo', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Grupo/Ramo")
    tipo_documento = models.ForeignKey('TipoDocumento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Tipo de Documento")
    numero_contrato = models.CharField("Número do contrato/apólice", max_length=50, blank=True, null=True)
    numero_endosso = models.CharField("Número do endosso", max_length=50, blank=True, null=True)
    ## chave para nao duplicar a mesma apólice/endosso (mesmo padrão do RegistroProducao)
    # COMENTADO POR HENRIQUE A PEDIDO DE ADRIEL
    chave_unica = models.CharField("Chave única", max_length=255, null=True, blank=True, db_index=True)

    # nao pode abrir outra ligacao enquanto estiver uma aberta 
    atendimento_por = models.CharField("Em atendimento por", max_length=150, blank=True, null=True)
    atendimento_em = models.DateTimeField("Em atendimento desde", blank=True, null=True)

    # indicacao de uma ligacao somente que e o usuario nivel permitido
    responsavel_demanda = models.ForeignKey('Colaborador', on_delete=models.SET_NULL, null=True, blank=True, related_name='demandas_responsavel', verbose_name="Responsável pela demanda")

    # COMENTADO POR HENRIQUE A PEDIDO DE ADRIEL
    @staticmethod
    def montar_chave_unica(seguradora_id, ramo_id, tipo_documento_id, numero_contrato, numero_endosso):
        partes = [
            str(seguradora_id or ''),
            str(ramo_id or ''),
            str(tipo_documento_id or ''),
            (numero_contrato or '').strip().upper(),
            (numero_endosso or '').strip().upper(),
        ]
        return '&'.join(partes)

    def save(self, *args, **kwargs):
    # COMENTADO POR HENRIQUE A PEDIDO DE ADRIEL
        self.chave_unica = Indicacao.montar_chave_unica(
            self.seguradora_id, self.ramo_id, self.tipo_documento_id, self.numero_contrato, self.numero_endosso
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nome_cliente} - {self.produto}"

    class Meta:
        verbose_name = "Indicação (Base Novo)"
        verbose_name_plural = "Indicações (Base Novo)"
        ordering = ['-id']


class IndicacaoExcluida(models.Model):
    carimbo_data_hora = models.DateTimeField("Carimbo de data/hora")
    email = models.EmailField("Endereço de e-mail", blank=True, default='')
    excluido_em = models.DateTimeField("Excluído em", auto_now_add=True)
    excluido_por = models.CharField("Excluído por", max_length=150, blank=True, null=True)

    def __str__(self):
        return f"{self.carimbo_data_hora} - {self.email}"

    class Meta:
        verbose_name = "Indicação Excluída"
        verbose_name_plural = "Indicações Excluídas"
        unique_together = [('carimbo_data_hora', 'email')]


# ligações novas abertas ao mesmo tempo veriam o mesmo "próximo" número.
class SequenciaProtocolo(models.Model):
    prefixo = models.CharField("Prefixo (ano+mês)", max_length=6, unique=True)
    ultimo_numero = models.PositiveIntegerField("Último número usado", default=0)

    def __str__(self):
        return f"{self.prefixo} -> {self.ultimo_numero}"

    class Meta:
        verbose_name = "Sequência de Protocolo"
        verbose_name_plural = "Sequências de Protocolo"


# base novo funcao da ligação
class LigacaoIndicacao(models.Model):
    STATUS_LIGACAO = [
        ('Atendida', 'Atendida'),
        ('Não atendida', 'Não atendida'),
        ('Caixa postal', 'Caixa postal'),
        ('Reagendar', 'Reagendar'),
    ]

    MOTIVO_NAO_VENDA = [
        ('Condições comerciais (preço)', 'Condições comerciais (preço)'),
        ('Condições financeiras', 'Condições financeiras'),
        ('Condições técnicas', 'Condições técnicas'),
        ('Desistiu', 'Desistiu'),
        ('Efetivou com o corretor atual', 'Efetivou com o corretor atual'),
        ('Falta de retorno do cliente/indicador', 'Falta de retorno do cliente/indicador'),
        ('Mal atendimento Seguradora', 'Mal atendimento Seguradora'),
        ('Operação Empréstimo', 'Operação Empréstimo'),
        ('Venda do bem', 'Venda do bem'),
    ]

    indicacao = models.ForeignKey(Indicacao, on_delete=models.CASCADE, related_name='ligacoes')
    protocolo = models.CharField("Protocolo", max_length=20, unique=True, blank=True, null=True)
    data_ligacao = models.DateTimeField("Data/Hora da ligação", null=True, blank=True)
    status = models.CharField("Status da ligação", max_length=20, choices=STATUS_LIGACAO, blank=True, null=True)
    proximo_contato = models.DateTimeField("Próximo contato", null=True, blank=True)
    observacoes = models.TextField("Observações da ligação", blank=True, null=True)

    ramal = models.CharField("Ramal", max_length=10, blank=True, null=True)
    venda_central = models.BooleanField("Venda Central", default=False)
    # Só é preenchido quando a ligação é marcada como "Vendas Central" (regra na view/ficha)
    premio_total = models.DecimalField("Prêmio Total", max_digits=15, decimal_places=2, null=True, blank=True)
    agn = models.BooleanField("Agn", default=False)
    # Lista fixa no Python (igual "Origem da informação"), não depende de tabela/seed no banco.
    motivo_nao_venda = models.CharField("Motivo Não Venda", max_length=50, choices=MOTIVO_NAO_VENDA, blank=True, null=True)
    # Seguradora escolhida no momento da ligação (usada principalmente quando a venda é
    # fechada, para a Emissão). Relacionamento com a tabela de Seguradoras.
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    # Comissão em % (0 a 65). Preenchida na ligação, junto da venda/seguradora.
    comissao = models.DecimalField("Comissão (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    cadastrado_por = models.CharField("Cadastrado/tratado por", max_length=150, blank=True, null=True)


    @staticmethod
    def gerar_proximo_protocolo():
        prefixo = timezone.now().strftime('%Y%m')
        with transaction.atomic():
            SequenciaProtocolo.objects.get_or_create(prefixo=prefixo)
            SequenciaProtocolo.objects.filter(prefixo=prefixo).update(ultimo_numero=F('ultimo_numero') + 1)
            numero = SequenciaProtocolo.objects.values_list('ultimo_numero', flat=True).get(prefixo=prefixo)
        return f"{prefixo}{numero}"

    def __str__(self):
        return f"Ligação #{self.id} - {self.indicacao_id}"

    class Meta:
        verbose_name = "Ligação (Base Novo)"
        verbose_name_plural = "Ligações (Base Novo)"
        ordering = ['-data_ligacao', '-id']


# --- ACOMPANHAMENTO DA EMISSÃO: histórico de andamento de uma venda fechada (Novo/Renovação/
# Endosso). Fica numa tabela só, ligada ao registro por (origem, registro_id), pois a Emissão
# junta as 3 origens e os IDs não são únicos entre as tabelas. ---
def storage_anexos_emissao():
    # Pasta propria, FORA de static/ e de qualquer pasta servida direto pelo
    # servidor: os anexos so saem pela view que confere login e permissao.
    return FileSystemStorage(location=str(settings.BASE_DIR / 'anexos'))


def caminho_anexo_emissao(instance, filename):
    # Nome gravado em disco = ID do próprio sistema (ANX-<id do acompanhamento>.<extensão>), nunca
    # o nome que veio do usuário. Fica na pasta <origem>/<ano>/<mês> (ano/mês do registro do
    # acompanhamento), então trocar o anexo depois mantém o arquivo no mesmo lugar.
    extensao = os.path.splitext(filename)[1].lower()
    data = timezone.localtime(instance.data_registro) if instance.data_registro else timezone.localtime()
    return f'{instance.origem}/{data:%Y/%m}/ANX-{instance.id:06d}{extensao}'


class StatusEmissao(models.Model):
    """Base > Formulários > Status das emissões: as opções do campo "Status" do pop-up
    "Registrar acompanhamento da Emissão". Inativo = some da lista de opções (e volta se
    desmarcar). O acompanhamento aponta pra cá por relacionamento (FK)."""
    # "regra" é a chave interna que liga o status às regras do sistema (Emitida pede nº da
    # apólice, Recusada/Cancelado aceitam anexo, saem da Emissão quando o cliente é avisado).
    # É preenchida no cadastro padrão, não aparece na tela e sobrevive a renomear o status.
    REGRA_AGUARDANDO = 'aguardando'
    REGRA_PENDENCIA = 'pendencia'
    REGRA_RECUSADA = 'recusada'
    REGRA_EMITIDA = 'emitida'
    REGRA_CANCELADO = 'cancelado'
    REGRAS_FINALIZADAS = (REGRA_EMITIDA, REGRA_RECUSADA, REGRA_CANCELADO)
    REGRAS_COM_ANEXO = (REGRA_RECUSADA, REGRA_CANCELADO)

    status = models.CharField("Status", max_length=50)
    inativo = models.BooleanField("Inativo", default=False)
    # Bloqueio: com o status marcado, os acompanhamentos que NÃO são o último ficam travados
    # (só o último acompanhamento da emissão pode ser alterado por completo).
    bloqueio = models.BooleanField("Bloqueio", default=False)
    observacoes = models.CharField("Observações", max_length=100, blank=True, null=True)
    regra = models.CharField("Regra do sistema", max_length=20, blank=True, default='', editable=False)

    def __str__(self):
        return self.status

    class Meta:
        verbose_name = "Status da Emissão"
        verbose_name_plural = "Status das Emissões"
        ordering = ['id']


class RetornoClienteEmissao(models.Model):
    """Base > Formulários > Retorno ao cliente das emissões: as respostas possíveis do campo
    "Retorno ao cliente" de cada Status (ex.: Recusada -> Não / Sim; Emitida -> Não /
    Apólice/endosso enviada ao cliente). Cada retorno pertence a um status (relacionamento)."""
    status = models.ForeignKey(StatusEmissao, on_delete=models.CASCADE, related_name='retornos', verbose_name="Status")
    retorno = models.CharField("Retorno", max_length=80)
    inativo = models.BooleanField("Inativo", default=False)
    observacoes = models.CharField("Observações", max_length=100, blank=True, null=True)

    @property
    def avisado(self):
        """O cliente foi avisado com esse retorno? Qualquer resposta que não comece com "Não"
        conta como avisado (é isso que libera a venda a sair do card Emissão)."""
        texto = unicodedata.normalize('NFKD', self.retorno or '').encode('ascii', 'ignore').decode().strip().upper()
        return not re.match(r'^NAO\b', texto)

    def __str__(self):
        return f"{self.status} - {self.retorno}"

    class Meta:
        verbose_name = "Retorno ao cliente da Emissão"
        verbose_name_plural = "Retornos ao cliente das Emissões"
        ordering = ['status_id', 'id']


class AcompanhamentoEmissao(models.Model):
    # Nomes do cadastro padrão (e dos acompanhamentos antigos, de antes das tabelas de status).
    STATUS_AGUARDANDO = 'Aguardando emissão'
    STATUS_PENDENCIA = 'Pendência'
    STATUS_RECUSADA = 'Recusada'
    STATUS_EMITIDA = 'Emitida'
    STATUS_CANCELADO = 'Cancelado'
    REGRA_POR_NOME_ANTIGO = {
        STATUS_AGUARDANDO: StatusEmissao.REGRA_AGUARDANDO,
        STATUS_PENDENCIA: StatusEmissao.REGRA_PENDENCIA,
        STATUS_RECUSADA: StatusEmissao.REGRA_RECUSADA,
        STATUS_EMITIDA: StatusEmissao.REGRA_EMITIDA,
        STATUS_CANCELADO: StatusEmissao.REGRA_CANCELADO,
    }
    ORIGENS = [('novo', 'Novo'), ('renovacao', 'Renovação'), ('endosso', 'Endosso')]

    origem = models.CharField("Origem", max_length=10, choices=ORIGENS)
    registro_id = models.PositiveIntegerField("ID do registro (na tabela da origem)")
    data_registro = models.DateTimeField("Data do registro", default=timezone.now)
    atendente = models.CharField("Atendente", max_length=150, blank=True, null=True)
    observacao = models.TextField("Observação", blank=True, null=True)
    # Nome do status no momento do registro (cópia). O vínculo de verdade é o status_ref.
    status = models.CharField("Status", max_length=50, default=STATUS_AGUARDANDO)
    status_ref = models.ForeignKey(StatusEmissao, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='acompanhamentos', verbose_name="Status (cadastro)")
    retorno_ref = models.ForeignKey(RetornoClienteEmissao, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='acompanhamentos', verbose_name="Retorno ao cliente (cadastro)")
    # Guarda se o retorno avisou o cliente (copia de retorno_ref.avisado): é o que a regra
    # "sai da Emissão só com o cliente avisado" lê. Nome antigo, por isso não bate com a tela.
    apolice_enviada = models.BooleanField("Apólice enviada ao cliente", default=False)
    data_envio_cliente = models.DateField("Data de envio ao cliente", null=True, blank=True)
    # Só preenchidos quando a regra do status é "emitida"
    data_emissao = models.DateField("Data de emissão", null=True, blank=True)
    numero_apolice = models.CharField("Número da apólice", max_length=50, blank=True, null=True)
    # Só quando a venda vem do card Endosso e o cliente foi avisado (retorno "Sim"/"enviada").
    numero_endosso = models.CharField("Número do endosso", max_length=50, blank=True, null=True)
    # Só para as regras recusada/cancelado: PDF ou imagem com o motivo (opcional).
    anexo = models.FileField("Anexo (PDF ou imagem)", upload_to=caminho_anexo_emissao,
                             storage=storage_anexos_emissao, max_length=255, blank=True, null=True)
    anexo_nome = models.CharField("Nome original do anexo", max_length=255, blank=True, null=True)

    @property
    def regra(self):
        """Regra do status: vem do cadastro (status_ref); nos acompanhamentos antigos, do nome."""
        if self.status_ref_id:
            return self.status_ref.regra
        return self.REGRA_POR_NOME_ANTIGO.get(self.status, '')

    @property
    def status_exibicao(self):
        """Nome do status como está hoje no cadastro (se foi renomeado, aparece o novo)."""
        return self.status_ref.status if self.status_ref_id else self.status

    @property
    def retorno_cliente_texto(self):
        """Coluna "Retorno ao cliente": o texto do retorno escolhido (ex.: 'Sim', 'Não',
        'Apólice/endosso enviada ao cliente'). Vazio quando o status não tem a pergunta."""
        if self.retorno_ref_id:
            return self.retorno_ref.retorno
        # Acompanhamento antigo (sem retorno_ref): monta pelo status e pelo sim/não gravado.
        if self.regra not in (StatusEmissao.REGRA_EMITIDA, StatusEmissao.REGRA_RECUSADA, StatusEmissao.REGRA_CANCELADO):
            return ''
        if not self.apolice_enviada:
            return 'Não'
        return 'Apólice/endosso enviada ao cliente' if self.regra == StatusEmissao.REGRA_EMITIDA else 'Sim'

    def __str__(self):
        return f"Emissão {self.origem}:{self.registro_id} - {self.status_exibicao}"

    class Meta:
        verbose_name = "Acompanhamento de Emissão"
        verbose_name_plural = "Acompanhamentos de Emissão"
        ordering = ['-data_registro', '-id']
        indexes = [models.Index(fields=['origem', 'registro_id'])]


# --- BASE RENOVAÇÃO (mesma estrutura da Indicacao/LigacaoIndicacao do Novo/Base Novo,
# mas em tabelas próprias - os dados NÃO são compartilhados entre os dois cards) ---
class IndicacaoRenovacao(models.Model):
    ENVIAR_ORCAMENTO = [
        ('Cliente', 'Cliente'),
        ('Indicador', 'Indicador'),
    ]

    ORIGEM_INFORMACAO = [
        ('WhatsApp', 'WhatsApp'),
        ('Planilha da internet', 'Planilha da internet'),
        ('Telefone', 'Telefone'),
        ('E-mail', 'E-mail'),
    ]

    carimbo_data_hora = models.DateTimeField("Carimbo de data/hora", null=True, blank=True)
    email = models.EmailField("Endereço de e-mail", blank=True, null=True)
    email_indicador_outro = models.EmailField("E-mail do indicador (se não for você)", blank=True, null=True)
    matricula_indicador = models.CharField("Matrícula do indicador", max_length=20, blank=True, null=True)
    nome_indicador = models.CharField("Nome completo do indicador", max_length=150, blank=True, null=True)
    cid_agencia = models.CharField("CID da agência", max_length=10, blank=True, null=True)
    telefone_indicador = models.CharField("Telefone ou celular do indicador", max_length=20, blank=True, null=True)
    enviar_orcamento_para = models.CharField("Enviar orçamento para", max_length=15, choices=ENVIAR_ORCAMENTO, blank=True, null=True)
    origem_informacao = models.CharField("Origem da informação", max_length=30, choices=ORIGEM_INFORMACAO, blank=True, null=True)

    # validador cpf alex: relacionamento com Base > Formularios > Tipos de pessoa
    # (mesma tabela do card Clientes) - decide se o documento abaixo e validado
    # como CPF (Pessoa Fisica) ou CNPJ (Pessoa Juridica).
    tipo_pessoa = models.ForeignKey(
        'TipoPessoa', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Tipo de Pessoa'
    )
    nome_cliente = models.CharField("Nome completo do cliente", max_length=150, blank=True, null=True)
    telefone_cliente = models.CharField("Telefone ou celular do cliente", max_length=20, blank=True, null=True)
    cpf_cliente = models.CharField("CPF do cliente", max_length=18, blank=True, null=True)
    email_cliente = models.EmailField("E-mail do cliente", blank=True, null=True)
    # ID do cadastro do cliente (Base > Formularios > Clientes). Preenchido
    # automaticamente ao salvar, a partir do CPF informado na ficha.
    cliente_cadastro = models.ForeignKey(
        'Cliente', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='indicacoes_renovacao', verbose_name='Cliente (cadastro)'
    )
    produto = models.CharField("Produto", max_length=100, blank=True, null=True)
    dados_veiculo = models.CharField("Dados do veículo (modelo, ano e placa)", max_length=200, blank=True, null=True)
    possui_seguro = models.CharField("Cliente já possui seguro?", max_length=10, blank=True, null=True)
    observacoes = models.TextField("Observações", blank=True, null=True)

    # --- Vínculo com a apólice (mesmos cadastros usados em Produção) ---
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    ramo = models.ForeignKey('Ramo', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Grupo/Ramo")
    tipo_documento = models.ForeignKey('TipoDocumento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Tipo de Documento")
    numero_contrato = models.CharField("Número do contrato/apólice", max_length=50, blank=True, null=True)
    numero_endosso = models.CharField("Número do endosso", max_length=50, blank=True, null=True)
    ## chave para nao duplicar a mesma apólice/endosso (mesmo padrão da Indicacao)
    chave_unica = models.CharField("Chave única", max_length=255, null=True, blank=True, db_index=True)

    # nao pode abrir outra ligacao enquanto estiver uma aberta
    atendimento_por = models.CharField("Em atendimento por", max_length=150, blank=True, null=True)
    atendimento_em = models.DateTimeField("Em atendimento desde", blank=True, null=True)

    # indicacao de uma ligacao somente que e o usuario nivel permitido
    responsavel_demanda = models.ForeignKey('Colaborador', on_delete=models.SET_NULL, null=True, blank=True, related_name='demandas_responsavel_renovacao', verbose_name="Responsável pela demanda")

    @staticmethod
    def montar_chave_unica(seguradora_id, ramo_id, tipo_documento_id, numero_contrato, numero_endosso):
        partes = [
            str(seguradora_id or ''),
            str(ramo_id or ''),
            str(tipo_documento_id or ''),
            (numero_contrato or '').strip().upper(),
            (numero_endosso or '').strip().upper(),
        ]
        return '&'.join(partes)

    def save(self, *args, **kwargs):
        self.chave_unica = IndicacaoRenovacao.montar_chave_unica(
            self.seguradora_id, self.ramo_id, self.tipo_documento_id, self.numero_contrato, self.numero_endosso
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nome_cliente} - {self.produto}"

    class Meta:
        verbose_name = "Indicação (Base Renovação)"
        verbose_name_plural = "Indicações (Base Renovação)"
        ordering = ['-id']


class LigacaoRenovacao(models.Model):
    STATUS_LIGACAO = [
        ('Atendida', 'Atendida'),
        ('Não atendida', 'Não atendida'),
        ('Caixa postal', 'Caixa postal'),
        ('Reagendar', 'Reagendar'),
    ]

    MOTIVO_NAO_VENDA = [
        ('Condições comerciais (preço)', 'Condições comerciais (preço)'),
        ('Condições financeiras', 'Condições financeiras'),
        ('Condições técnicas', 'Condições técnicas'),
        ('Desistiu', 'Desistiu'),
        ('Efetivou com o corretor atual', 'Efetivou com o corretor atual'),
        ('Falta de retorno do cliente/indicador', 'Falta de retorno do cliente/indicador'),
        ('Mal atendimento Seguradora', 'Mal atendimento Seguradora'),
        ('Operação Empréstimo', 'Operação Empréstimo'),
        ('Venda do bem', 'Venda do bem'),
    ]

    indicacao = models.ForeignKey(IndicacaoRenovacao, on_delete=models.CASCADE, related_name='ligacoes')
    protocolo = models.CharField("Protocolo", max_length=20, unique=True, blank=True, null=True)
    data_ligacao = models.DateTimeField("Data/Hora da ligação", null=True, blank=True)
    status = models.CharField("Status da ligação", max_length=20, choices=STATUS_LIGACAO, blank=True, null=True)
    proximo_contato = models.DateTimeField("Próximo contato", null=True, blank=True)
    observacoes = models.TextField("Observações da ligação", blank=True, null=True)

    ramal = models.CharField("Ramal", max_length=10, blank=True, null=True)
    venda_central = models.BooleanField("Venda Central", default=False)
    premio_total = models.DecimalField("Prêmio Total", max_digits=15, decimal_places=2, null=True, blank=True)
    agn = models.BooleanField("Agn", default=False)
    motivo_nao_venda = models.CharField("Motivo Não Venda", max_length=50, choices=MOTIVO_NAO_VENDA, blank=True, null=True)
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    comissao = models.DecimalField("Comissão (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    cadastrado_por = models.CharField("Cadastrado/tratado por", max_length=150, blank=True, null=True)

    @staticmethod
    def gerar_proximo_protocolo():
        prefixo = timezone.now().strftime('%Y%m')
        with transaction.atomic():
            SequenciaProtocolo.objects.get_or_create(prefixo=prefixo)
            SequenciaProtocolo.objects.filter(prefixo=prefixo).update(ultimo_numero=F('ultimo_numero') + 1)
            numero = SequenciaProtocolo.objects.values_list('ultimo_numero', flat=True).get(prefixo=prefixo)
        return f"{prefixo}{numero}"

    def __str__(self):
        return f"Ligação #{self.id} - {self.indicacao_id}"

    class Meta:
        verbose_name = "Ligação (Base Renovação)"
        verbose_name_plural = "Ligações (Base Renovação)"
        ordering = ['-data_ligacao', '-id']


# --- BASE ENDOSSO (mesma estrutura da Indicacao/LigacaoIndicacao do Novo/Base Novo,
# mas em tabelas próprias - os dados NÃO são compartilhados com Novo/Renovação) ---
class IndicacaoEndosso(models.Model):
    ENVIAR_ORCAMENTO = [
        ('Cliente', 'Cliente'),
        ('Indicador', 'Indicador'),
    ]

    ORIGEM_INFORMACAO = [
        ('WhatsApp', 'WhatsApp'),
        ('Planilha da internet', 'Planilha da internet'),
        ('Telefone', 'Telefone'),
        ('E-mail', 'E-mail'),
    ]

    # alex: tipo do endosso (Bloco Apólice do card Endosso/Base Endosso - substitui o
    # campo "Renovação" que é usado no Novo/Renovação).
    TIPO_ENDOSSO = [
        ('Endosso de cancelamento', 'Endosso de cancelamento'),
        ('Endosso de substituição de item', 'Endosso de substituição de item'),
        ('Endosso de perfil', 'Endosso de perfil'),
        ('Endosso de inclusão de item', 'Endosso de inclusão de item'),
        ('Endosso de alteração de dados cadastrais', 'Endosso de alteração de dados cadastrais'),
        ('Endosso de alteração de perfil', 'Endosso de alteração de perfil'),
        ('Outros', 'Outros'),
    ]

    carimbo_data_hora = models.DateTimeField("Carimbo de data/hora", null=True, blank=True)
    email = models.EmailField("Endereço de e-mail", blank=True, null=True)
    email_indicador_outro = models.EmailField("E-mail do indicador (se não for você)", blank=True, null=True)
    matricula_indicador = models.CharField("Matrícula do indicador", max_length=20, blank=True, null=True)
    nome_indicador = models.CharField("Nome completo do indicador", max_length=150, blank=True, null=True)
    cid_agencia = models.CharField("CID da agência", max_length=10, blank=True, null=True)
    telefone_indicador = models.CharField("Telefone ou celular do indicador", max_length=20, blank=True, null=True)
    enviar_orcamento_para = models.CharField("Enviar orçamento para", max_length=15, choices=ENVIAR_ORCAMENTO, blank=True, null=True)
    origem_informacao = models.CharField("Origem da informação", max_length=30, choices=ORIGEM_INFORMACAO, blank=True, null=True)

    # validador cpf alex: relacionamento com Base > Formularios > Tipos de pessoa
    # (mesma tabela do card Clientes) - decide se o documento abaixo e validado
    # como CPF (Pessoa Fisica) ou CNPJ (Pessoa Juridica).
    tipo_pessoa = models.ForeignKey(
        'TipoPessoa', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Tipo de Pessoa'
    )
    nome_cliente = models.CharField("Nome completo do cliente", max_length=150, blank=True, null=True)
    telefone_cliente = models.CharField("Telefone ou celular do cliente", max_length=20, blank=True, null=True)
    cpf_cliente = models.CharField("CPF do cliente", max_length=18, blank=True, null=True)
    email_cliente = models.EmailField("E-mail do cliente", blank=True, null=True)
    # ID do cadastro do cliente (Base > Formularios > Clientes). Preenchido
    # automaticamente ao salvar, a partir do CPF informado na ficha.
    cliente_cadastro = models.ForeignKey(
        'Cliente', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='indicacoes_endosso', verbose_name='Cliente (cadastro)'
    )
    produto = models.CharField("Produto", max_length=100, blank=True, null=True)
    dados_veiculo = models.CharField("Dados do veículo (modelo, ano e placa)", max_length=200, blank=True, null=True)
    possui_seguro = models.CharField("Cliente já possui seguro?", max_length=10, blank=True, null=True)
    observacoes = models.TextField("Observações", blank=True, null=True)

    # --- Vínculo com a apólice (mesmos cadastros usados em Produção) ---
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    ramo = models.ForeignKey('Ramo', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Grupo/Ramo")
    tipo_documento = models.ForeignKey('TipoDocumento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Tipo de Documento")
    numero_contrato = models.CharField("Apólice", max_length=50, blank=True, null=True)
    item = models.CharField("Item", max_length=50, blank=True, null=True)
    tipo_endosso = models.CharField("Endosso", max_length=60, choices=TIPO_ENDOSSO, blank=True, null=True)
    numero_endosso = models.CharField("Número do endosso", max_length=50, blank=True, null=True)
    ## chave para nao duplicar a mesma apólice/endosso (mesmo padrão da Indicacao)
    chave_unica = models.CharField("Chave única", max_length=255, null=True, blank=True, db_index=True)

    # nao pode abrir outra ligacao enquanto estiver uma aberta
    atendimento_por = models.CharField("Em atendimento por", max_length=150, blank=True, null=True)
    atendimento_em = models.DateTimeField("Em atendimento desde", blank=True, null=True)

    # indicacao de uma ligacao somente que e o usuario nivel permitido
    responsavel_demanda = models.ForeignKey('Colaborador', on_delete=models.SET_NULL, null=True, blank=True, related_name='demandas_responsavel_endosso', verbose_name="Responsável pela demanda")

    @staticmethod
    def montar_chave_unica(seguradora_id, ramo_id, tipo_documento_id, numero_contrato, numero_endosso):
        partes = [
            str(seguradora_id or ''),
            str(ramo_id or ''),
            str(tipo_documento_id or ''),
            (numero_contrato or '').strip().upper(),
            (numero_endosso or '').strip().upper(),
        ]
        return '&'.join(partes)

    def save(self, *args, **kwargs):
        self.chave_unica = IndicacaoEndosso.montar_chave_unica(
            self.seguradora_id, self.ramo_id, self.tipo_documento_id, self.numero_contrato, self.numero_endosso
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nome_cliente} - {self.produto}"

    class Meta:
        verbose_name = "Indicação (Base Endosso)"
        verbose_name_plural = "Indicações (Base Endosso)"
        ordering = ['-id']


class LigacaoEndosso(models.Model):
    STATUS_LIGACAO = [
        ('Atendida', 'Atendida'),
        ('Não atendida', 'Não atendida'),
        ('Caixa postal', 'Caixa postal'),
        ('Reagendar', 'Reagendar'),
    ]

    MOTIVO_NAO_VENDA = [
        ('Condições comerciais (preço)', 'Condições comerciais (preço)'),
        ('Condições financeiras', 'Condições financeiras'),
        ('Condições técnicas', 'Condições técnicas'),
        ('Desistiu', 'Desistiu'),
        ('Efetivou com o corretor atual', 'Efetivou com o corretor atual'),
        ('Falta de retorno do cliente/indicador', 'Falta de retorno do cliente/indicador'),
        ('Mal atendimento Seguradora', 'Mal atendimento Seguradora'),
        ('Operação Empréstimo', 'Operação Empréstimo'),
        ('Venda do bem', 'Venda do bem'),
    ]

    indicacao = models.ForeignKey(IndicacaoEndosso, on_delete=models.CASCADE, related_name='ligacoes')
    protocolo = models.CharField("Protocolo", max_length=20, unique=True, blank=True, null=True)
    data_ligacao = models.DateTimeField("Data/Hora da ligação", null=True, blank=True)
    status = models.CharField("Status da ligação", max_length=20, choices=STATUS_LIGACAO, blank=True, null=True)
    proximo_contato = models.DateTimeField("Próximo contato", null=True, blank=True)
    observacoes = models.TextField("Observações da ligação", blank=True, null=True)

    ramal = models.CharField("Ramal", max_length=10, blank=True, null=True)
    venda_central = models.BooleanField("Venda Central", default=False)
    premio_total = models.DecimalField("Prêmio Total", max_digits=15, decimal_places=2, null=True, blank=True)
    agn = models.BooleanField("Agn", default=False)
    motivo_nao_venda = models.CharField("Motivo Não Venda", max_length=50, choices=MOTIVO_NAO_VENDA, blank=True, null=True)
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Seguradora")
    comissao = models.DecimalField("Comissão (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    cadastrado_por = models.CharField("Cadastrado/tratado por", max_length=150, blank=True, null=True)

    @staticmethod
    def gerar_proximo_protocolo():
        prefixo = timezone.now().strftime('%Y%m')
        with transaction.atomic():
            SequenciaProtocolo.objects.get_or_create(prefixo=prefixo)
            SequenciaProtocolo.objects.filter(prefixo=prefixo).update(ultimo_numero=F('ultimo_numero') + 1)
            numero = SequenciaProtocolo.objects.values_list('ultimo_numero', flat=True).get(prefixo=prefixo)
        return f"{prefixo}{numero}"

    def __str__(self):
        return f"Ligação #{self.id} - {self.indicacao_id}"

    class Meta:
        verbose_name = "Ligação (Base Endosso)"
        verbose_name_plural = "Ligações (Base Endosso)"
        ordering = ['-data_ligacao', '-id']


class PerfilUsuario(models.Model):

    # Relacionamentos
    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil')
    colaborador = models.ForeignKey('Colaborador', on_delete=models.SET_NULL, null=True, blank=True, related_name='usuarios_vinculados')

    # Outros
    cid_coordenadoria = models.CharField('CID Coordenadoria', max_length=100, blank=True, null=True)

    # PERMISSÕES BASE henrique 
    base_form_unidade = models.IntegerField('Base_Form_Unidade', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_colaboradores = models.IntegerField('Base_Form_Colaboradores', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_contratados = models.IntegerField('Base_Form_Contratados', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_seguradoras = models.IntegerField('Base_Form_Seguradoras', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_tiposdocumento = models.IntegerField('Base_Form_TiposDocumento', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_ramos = models.IntegerField('Base_Form_Ramos', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_produtos = models.IntegerField('Base_Form_Produtos', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_agrupamentos = models.IntegerField('Base_Form_Agrupamentos', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_metas = models.IntegerField('Base_Form_Metas', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_tipopessoa = models.IntegerField('Base_Form_TipoPessoa', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_clientes = models.IntegerField('Base_Form_Clientes', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_estados_anbima = models.IntegerField('Base_Form_EstadosAnbima', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_fundos_anbima = models.IntegerField('Base_Form_FundosAnbima', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_status_emissao = models.IntegerField('Base_Form_StatusEmissao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_retorno_emissao = models.IntegerField('Base_Form_RetornoEmissao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_consulta_cnpj = models.IntegerField('Base_Form_ConsultaCnpj', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_form_banestes1 = models.IntegerField('Base_Form_Banestes1', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    base_proc_unidade = models.IntegerField('Base_Proc_Unidade', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_proc_colaboradores = models.IntegerField('Base_Proc_Colaboradores', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_proc_ramos = models.IntegerField('Base_Proc_Ramos', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    base_proc_consulta_cnpj = models.IntegerField('Base_Proc_ConsultaCnpj', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    base_rel = models.IntegerField('Base_Rel', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    # PERMISSÕES PRODUÇÃO
    prod_vendas_novo = models.IntegerField('Prod_Vendas_Novo', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_renovacao = models.IntegerField('Prod_Vendas_Renovacao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_endosso = models.IntegerField('Prod_Vendas_Endosso', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_basenovo = models.IntegerField('Prod_Vendas_BaseNovo', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_baserenovacao = models.IntegerField('Prod_Vendas_BaseRenovacao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_baseendosso = models.IntegerField('Prod_Vendas_BaseEndosso', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_baseemissao = models.IntegerField('Prod_Vendas_BaseEmissao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_vendas_emissao = models.IntegerField('Prod_Vendas_Emissao', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    prod_form_vida = models.IntegerField('Prod_Form_Vida', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_bap = models.IntegerField('Prod_Form_BAP', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_prestamista = models.IntegerField('Prod_Form_Prestamista', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_patrimonialedemais = models.IntegerField('Prod_Form_PatrimonialEDemais', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_consorcio = models.IntegerField('Prod_Form_Consorcio', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_odonto = models.IntegerField('Prod_Form_Odonto', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_previdencia = models.IntegerField('Prod_Form_Previdencia', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_banescap = models.IntegerField('Prod_Form_Banescap', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_saude = models.IntegerField('Prod_Form_Saude', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_form_habitacional = models.IntegerField('Prod_Form_Habitacional', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    prod_proc_vida = models.IntegerField('Prod_Proc_Vida', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_bap = models.IntegerField('Prod_Proc_BAP', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_prestamista = models.IntegerField('Prod_Proc_Prestamista', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_patrimonialedemais = models.IntegerField('Prod_Proc_PatrimonialEDemais', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_consorcio = models.IntegerField('Prod_Proc_Consorcio', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_odonto = models.IntegerField('Prod_Proc_Odonto', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_previdencia = models.IntegerField('Prod_Proc_Previdencia', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_banescap = models.IntegerField('Prod_Proc_Banescap', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_saude = models.IntegerField('Prod_Proc_Saude', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_habitacional = models.IntegerField('Prod_Proc_Habitacional', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_basenovo = models.IntegerField('Prod_Proc_Basenovo', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    prod_proc_anbima = models.IntegerField('Prod_Proc_Anbima', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    prod_rel = models.IntegerField('Prod_Rel', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    # PERMISSÕES FINANCEIRO
    fin_form = models.IntegerField('Fin_Form', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    fin_proc_habitacional = models.IntegerField('Fin_Proc_Habitacional', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    fin_proc_extrato_consorcio = models.IntegerField('Fin_Proc_Extrato_Consorcio', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    fin_proc_extrato_banescap = models.IntegerField('Fin_Proc_Extrato_Banescap', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    fin_rel = models.IntegerField('Fin_Rel', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    # PERMISSÕES ADMINISTRAÇÃO E AUDITORIA
    admin_usuario = models.IntegerField('Admin_Usuario', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    admin_listaestagiarios = models.IntegerField('Admin_ListaEstagiarios', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    admin_feriasestagiarios = models.IntegerField('Admin_FeriasEstagiarios', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])
    
    aud = models.IntegerField('Aud', default=0, validators=[MinValueValidator(0), MaxValueValidator(3)])

    def __str__(self):
        return f"{self.usuario.username}"

# Produtos (trecho do nome do Agrupamento) que usam o fluxo do Consórcio: só o Bloco Apólice, Grupo/Ramo fora
# da chave e cliente gravado em Clientes apenas ao enviar para Emitidos.
TRECHOS_SO_APOLICE = ('cons', 'banescap')


class RegistroProducao(models.Model):
    # --- Controles de Sistema ---
    agrupamento = models.ForeignKey('Agrupamento', on_delete=models.CASCADE, null=True, blank=True)
    fase = models.CharField('Fase', max_length=50, default='IMPORTADOS')
    usuario_cadastro = models.CharField('Usuário Cadastro', max_length=150, null=True, blank=True)
    
    # RELACIONAMENTOS PRINCIPAIS
    seguradora = models.ForeignKey('Seguradora', on_delete=models.SET_NULL, null=True, blank=True)
    unidade = models.ForeignKey('Unidade', on_delete=models.SET_NULL, null=True, blank=True, verbose_name="Unidade (CID)")
    
    # --- Identificação do Produto / Negócio ---
    mes_producao = models.CharField('Mês da produção', max_length=50, null=True, blank=True)
    grupo_ramo = models.ForeignKey('Ramo', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Grupo/Ramo')
    tipo_documento = models.ForeignKey('TipoDocumento', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Tipo documento')
    documento = models.CharField('Documento', max_length=100, null=True, blank=True)
    endosso = models.CharField('Endosso', max_length=8, null=False, blank=True)
    motivo_endosso = models.CharField('Motivo do endosso', max_length=200, null=True, blank=True)
    # chave para nao duplicar 
    chave_unica = models.CharField('Chave única', max_length=255, null=True, blank=True, db_index=True)
    
    # --- Dados do Cliente ---
    tipo_pessoa = models.CharField('Tipo de pessoa', max_length=50, null=True, blank=True)
    cpf_cnpj = models.CharField('CPF / CNPJ', max_length=50, null=True, blank=True)
    cliente = models.CharField('Cliente', max_length=200, null=True, blank=True)
    nome_social = models.CharField('Nome social', max_length=200, null=True, blank=True)
    celular = models.CharField('Celular', max_length=50, null=True, blank=True)
    telefone = models.CharField('Telefone', max_length=50, null=True, blank=True)
    email = models.CharField('E-mail', max_length=150, null=True, blank=True)
    # ID do cadastro do cliente (Base > Formulários > Clientes).
    # Preenchido automaticamente na importação a partir do CPF/CNPJ da planilha.
    cliente_cadastro = models.ForeignKey(
        'Cliente',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='registros_producao',
        verbose_name='Cliente (cadastro)',
    )
    # Consórcio: dados da planilha que só existem no card Clientes (endereço), guardados aqui enquanto o
    # registro está em Importados/Pendentes e levados para lá quando ele é enviado para Emitidos.
    dados_para_clientes = models.JSONField(null=True, blank=True, editable=False)
    
    # --- Dados da Agência (Preenchidos na hora da importação) ---
    grupo = models.CharField('Grupo', max_length=100, null=True, blank=True)
    superintendencia = models.CharField('Superintendência', max_length=100, null=True, blank=True)
    nome_unidade = models.CharField('Nome da Unidade', max_length=100, null=True, blank=True)
    gerente_agencia = models.CharField('Matrícula do Gerente', max_length=150, null=True, blank=True)
    superintendente = models.CharField('Matrícula do Superintendente', max_length=150, null=True, blank=True)
    colaborador = models.CharField('Matrícula do Colaborador', max_length=150, null=True, blank=True)
    nome_colaborador = models.CharField('Nome do Colaborador', max_length=150, null=True, blank=True)
    
    # --- Vigência e Valores ---
    qtd_parcelas = models.IntegerField('Qtd. parcelas', null=True, blank=True)
    inicio_vigencia = models.DateField('Início de vigência', null=True, blank=True)
    fim_vigencia = models.DateField('Fim de vigência', null=True, blank=True)
    
    premio_bruto = models.FloatField('Prêmio bruto', null=True, blank=True)
    premio_liquido = models.FloatField('Prêmio Líquido', null=True, blank=True)
    perc_comissao = models.FloatField('% de comissão', null=True, blank=True)
    
    # --- Campos Auxiliares ---
    realizado = models.CharField('Realizado', max_length=100, null=True, blank=True)
    renovacao_propria = models.BooleanField('Renovação Própria', default=False, null=True, blank=True)
    observacoes = models.TextField('Observações', null=True, blank=True)
    
    # --- Campos de legados (do seu outro importador no views.py) ---
    agencia = models.CharField(max_length=100, null=True, blank=True)
    contrato = models.CharField(max_length=100, null=True, blank=True)
    segurado = models.CharField(max_length=200, null=True, blank=True)
    vlr_seguro = models.FloatField(null=True, blank=True)

    class Meta:
        verbose_name = 'Registro de Produção'
        verbose_name_plural = 'Registros de Produção'


    # ajuda a buscar rapido a coluna , nao duplicar 
    @staticmethod
    def montar_chave_unica(seguradora_id, grupo_ramo_id, tipo_documento_id, documento, endosso):
        partes = [
            str(seguradora_id or ''),
            str(grupo_ramo_id or ''),
            str(tipo_documento_id or ''),
            (documento or '').strip().upper(),
            (endosso or '').strip().upper(),
        ]
        return '&'.join(partes)
    # No Consórcio e no Banescap o Grupo/Ramo NÃO faz parte da chave (e pode ficar em branco)
    @staticmethod
    def chave_ignora_ramo(agrupamento):
        nome = (getattr(agrupamento, 'agrupamento', '') or '').lower()
        return any(trecho in nome for trecho in TRECHOS_SO_APOLICE)

    # salva o nao duplicar 
    def save(self, *args, **kwargs):
        ramo_id = None if RegistroProducao.chave_ignora_ramo(self.agrupamento) else self.grupo_ramo_id
        self.chave_unica = RegistroProducao.montar_chave_unica(
            self.seguradora_id, ramo_id, self.tipo_documento_id, self.documento, self.endosso
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.cliente or 'Sem Cliente'} - {self.documento or 'S/ Doc'}"
    
class EndossoAdicional(models.Model):
    registro_pai = models.ForeignKey(RegistroProducao, on_delete=models.CASCADE, related_name='endossos_extras')
    mes_producao = models.CharField('Mês da produção', max_length=20, null=True, blank=True)
    endosso = models.CharField('Endosso', max_length=8, null=False, blank=True)
    motivo_endosso = models.CharField('Motivo do endosso', max_length=150, null=True, blank=True)
    inicio_vigencia = models.DateField('Início de vigência', null=True, blank=True)
    fim_vigencia = models.DateField('Fim de vigência', null=True, blank=True)
    qtd_parcelas = models.IntegerField('Quantidade de parcelas', null=True, blank=True)
    renovacao_propria = models.BooleanField('Renovação Própria', default=False, null=True, blank=True)
    premio_bruto = models.DecimalField('Prêmio bruto', max_digits=15, decimal_places=2, null=True, blank=True)
    premio_liquido = models.DecimalField('Prêmio líquido', max_digits=15, decimal_places=2, null=True, blank=True)
    perc_comissao = models.DecimalField('% de comissão', max_digits=5, decimal_places=2, null=True, blank=True)
    realizado = models.CharField('Realizado', max_length=100, null=True, blank=True)
    unidade = models.CharField('Unidade', max_length=100, null=True, blank=True)
    superintendencia = models.CharField('Superintendência', max_length=100, null=True, blank=True)
    nome_unidade = models.CharField('Nome da Unidade', max_length=100, null=True, blank=True)
    grupo = models.CharField('Grupo', max_length=100, null=True, blank=True)
    colaborador = models.CharField('Colaborador', max_length=150, null=True , blank=True)
    nome_colaborador = models.CharField('Nome do Colaborador', max_length=150, null=True, blank=True)
    gerente_agencia = models.CharField('Gerente da agência', max_length=150, null=True, blank=True)
    superintendente = models.CharField('Superintendente', max_length=150, null=True, blank=True)
    data_cadastro = models.DateTimeField('Adicionado em', auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['registro_pai', 'endosso'],
                name='unique_registro_pai_endosso'
            )
        ]

    def __str__(self):
        return f"Endosso Extra: {self.endosso} (Ref: {self.registro_pai.cliente})"

class CompatibilidadeSeguradora(models.Model):
    nome_planilha = models.CharField(max_length=150, unique=True)
    seguradora_base = models.ForeignKey('Seguradora', on_delete=models.CASCADE)

    def __str__(self):
        return f"{self.nome_planilha} -> {self.seguradora_base.seguradora}"
    
    def _str_(self):
        return f"{self.nome_planilha2} -> {self.seguradora_base.seguradora2}"
    
'''vou parametrizar a coluna que adriel pediu ligacao com a views'''
class ParametrizacaoHabitacional(models.Model):
    campo_sistema = models.CharField(max_length=100, unique=True)
    coluna_excel = models.CharField(max_length=150, blank=True, null=True)
    valor_fixo = models.CharField(max_length=150, blank=True, null=True)

    def __str__(self):
        return self.campo_sistema

class ParametrizacaoBaseNovo(models.Model):
    campo_sistema = models.CharField(max_length=100, unique=True)
    coluna_excel = models.CharField(max_length=150, blank=True, null=True)
    valor_fixo = models.CharField(max_length=150, blank=True, null=True)

    def __str__(self):
        return self.campo_sistema

# De-para do Odonto: liga o nome do plano que vem na planilha da Odontoprev
# com o Ramo já cadastrado em Base > Formulários > Ramos (campo "Ramo").
class CompatibilidadeRamoOdonto(models.Model):
    nome_planilha = models.CharField("Ramo da planilha", max_length=150, unique=True)
    ramo_base = models.ForeignKey('Ramo', on_delete=models.CASCADE, verbose_name="Ramo da base")

    def __str__(self):
        return f"{self.nome_planilha} -> {self.ramo_base.ramo}"

    class Meta:
        verbose_name = "Compatibilidade de Ramo (Odonto)"
        verbose_name_plural = "Compatibilidades de Ramo (Odonto)"


class ParametrizacaoOdonto(models.Model):
    ORIGEM_CHOICES = [('PF', 'Pessoa Física'), ('PJ', 'PJ / PME')]

    origem = models.CharField(max_length=2, choices=ORIGEM_CHOICES)
    campo_sistema = models.CharField(max_length=100)
    coluna_excel = models.CharField(max_length=150, blank=True, null=True)
    valor_fixo = models.CharField(max_length=150, blank=True, null=True)

    def __str__(self):
        return f"{self.origem} - {self.campo_sistema}"

    class Meta:
        verbose_name = "Parametrização Odonto"
        verbose_name_plural = "Parametrizações Odonto"
        unique_together = [('origem', 'campo_sistema')]


class ParametrizacaoImportacaoBase(models.Model):
    """Padrão salvo da importação: qual coluna da planilha (ou valor fixo) alimenta cada campo."""
    campo_sistema = models.CharField(max_length=100, unique=True)
    coluna_excel = models.CharField(max_length=150, blank=True, null=True)
    valor_fixo = models.CharField(max_length=150, blank=True, null=True)

    def __str__(self):
        return self.campo_sistema

    class Meta:
        abstract = True


class ParametrizacaoConsorcio(ParametrizacaoImportacaoBase):
    class Meta:
        verbose_name = "Parametrização Consórcio"
        verbose_name_plural = "Parametrizações Consórcio"


class ParametrizacaoBanescap(ParametrizacaoImportacaoBase):
    class Meta:
        verbose_name = "Parametrização Banescap"
        verbose_name_plural = "Parametrizações Banescap"


class CompatibilidadeSeguradoraBase(models.Model):
    """De-para: o texto que vem na planilha -> a Seguradora cadastrada na base."""
    nome_planilha = models.CharField("Seguradora da planilha", max_length=150, unique=True)
    seguradora_base = models.ForeignKey('Seguradora', on_delete=models.CASCADE, verbose_name="Seguradora da base")

    def __str__(self):
        return f"{self.nome_planilha} -> {self.seguradora_base.seguradora}"

    class Meta:
        abstract = True


class CompatibilidadeSeguradoraConsorcio(CompatibilidadeSeguradoraBase):
    class Meta:
        verbose_name = "Compatibilidade de Seguradora (Consórcio)"
        verbose_name_plural = "Compatibilidades de Seguradora (Consórcio)"


class CompatibilidadeSeguradoraBanescap(CompatibilidadeSeguradoraBase):
    class Meta:
        verbose_name = "Compatibilidade de Seguradora (Banescap)"
        verbose_name_plural = "Compatibilidades de Seguradora (Banescap)"


"""                             HENRIQUE                                                                    """
from datetime import timedelta
from django.core.exceptions import ValidationError

class FeriasEstagiario(models.Model):
    colaborador = models.ForeignKey(
        'Colaborador', 
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='historico_ferias',
        verbose_name="Estagiário"
    )

    inicio_ferias = models.DateField("Início das Férias")
    quantidade_dias = models.IntegerField("Quantidade de Dias")
    fim_ferias = models.DateField("Fim das Férias", blank=True, null=True)

    def clean(self):
        if self.quantidade_dias < 7:
            raise ValidationError('A quantidade mínima de dias de férias é de 7 dias.')

    def save(self, *args, **kwargs):
        self.full_clean()
        self.fim_ferias = self.inicio_ferias + timedelta(days=self.quantidade_dias - 1)
        super().save(*args, **kwargs)

    def __str__(self):
        nome_exibicao = self.colaborador.nome_social if self.colaborador.nome_social else self.colaborador.colaborador
        return f"Férias: {nome_exibicao} | {self.inicio_ferias} a {self.fim_ferias}"
    


class AuditoriaExportacao(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)

    acao = models.CharField(max_length=255)
    detalhe = models.CharField(max_length=255)
    
    data_hora = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.usuario} exportou {self.nome_arquivo} em {self.data_hora}"

class FinanceiroHabitacional(models.Model):

    registro_producao = models.ForeignKey('RegistroProducao', on_delete=models.CASCADE, verbose_name="Registro de Produção (Endosso)",related_name="financeiro_habitacional")
    matricula_colaborador = models.CharField("Matrícula do Colaborador", max_length=150, null=True, blank=True)
    data_processamento = models.CharField("Mês/Ano de Processamento", max_length=7, null=True, blank=True)
    valor = models.DecimalField("Valor", max_digits=15, decimal_places=2, default=100.00)

    def __str__(self):
        return f"{self.registro_producao.chave_unica} - {self.data_processamento or 'Não Processado'}"


class FavoritoUsuario(models.Model):
    """Cards favoritados por cada usuário (estrela amarela) - aparecem na página inicial."""
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favoritos')
    chave = models.CharField("Card", max_length=60)
    ordem = models.PositiveIntegerField("Posição", default=0)  # posição na página inicial (o usuário arrasta)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('usuario', 'chave')
        ordering = ['ordem', 'criado_em']
        verbose_name = "Favorito do usuário"
        verbose_name_plural = "Favoritos dos usuários"

    def __str__(self):
        return f"{self.usuario} - {self.chave}"


# --- LINKS FAVORITOS: logos clicáveis (ex.: seguradoras) que levam direto ao site. Ficam agrupados
# em "grupos" (hoje só o COCEN). Só gestor/superuser cadastra; todos os usuários veem e clicam. ---
def storage_logos_links():
    # Pasta propria fora de static/: as logos so saem pela view que confere o login.
    return FileSystemStorage(location=str(settings.BASE_DIR / 'anexos' / 'logos'))


def caminho_logo_link(instance, filename):
    # As logos ficam todas em anexos/logos (biblioteca única, uma foto serve para qualquer link).
    # O nome é gravado pela própria view (links_salvar); aqui só devolvemos o nome simples.
    return os.path.basename(filename)


class LinkFavorito(models.Model):
    grupo = models.CharField("Grupo", max_length=30, default='cocen')
    nome = models.CharField("Nome", max_length=80, blank=True, default='')
    imagem = models.FileField("Foto", upload_to=caminho_logo_link, storage=storage_logos_links, blank=True)
    link = models.URLField("Link", max_length=500)
    ordem = models.PositiveIntegerField("Posição", default=0)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['ordem', 'id']
        verbose_name = "Link favorito"
        verbose_name_plural = "Links favoritos"

    def __str__(self):
        return self.nome or f'Link {self.pk}'



# --- CONSULTA CNPJ: base com os dados reais do CNPJ (endereço etc.) vindos da BrasilAPI/Receita.
# Preenchida pelo processamento Base > Processamentos > Consulta CNPJ (que importa uma planilha e
# consulta cada CNPJ aos poucos, respeitando o limite da API gratuita). Nada é inventado: o que a
# API não devolve fica vazio. ---
class LoteConsultaCnpj(models.Model):
    arquivo = models.CharField("Arquivo", max_length=200)
    coluna = models.CharField("Coluna do CNPJ", max_length=200, blank=True, default='')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='lotes_consulta_cnpj')
    criado_em = models.DateTimeField(auto_now_add=True)
    total_linhas = models.PositiveIntegerField("Linhas lidas", default=0)
    invalidos = models.PositiveIntegerField("CNPJs inválidos/vazios", default=0)
    repetidos = models.PositiveIntegerField("Repetidos na planilha", default=0)
    ja_existentes = models.PositiveIntegerField("Já estavam na base", default=0)
    enfileirados = models.PositiveIntegerField("Enviados para consulta", default=0)

    class Meta:
        ordering = ['-id']
        verbose_name = "Lote de consulta CNPJ"
        verbose_name_plural = "Lotes de consulta CNPJ"

    def __str__(self):
        return f'{self.arquivo} ({self.criado_em:%d/%m/%Y %H:%M})'


class ConsultaCnpj(models.Model):
    PENDENTE, PROCESSANDO, OK, NAO_ENCONTRADO, ERRO = 'PENDENTE', 'PROCESSANDO', 'OK', 'NAO_ENCONTRADO', 'ERRO'
    STATUS_CHOICES = [(PENDENTE, 'Na fila'), (PROCESSANDO, 'Consultando'), (OK, 'Consultado'),
                      (NAO_ENCONTRADO, 'Não encontrado'), (ERRO, 'Erro na consulta')]

    cnpj = models.CharField("CNPJ", max_length=14, unique=True)
    razao_social = models.CharField("Razão social", max_length=200, blank=True, default='')
    nome_fantasia = models.CharField("Nome fantasia", max_length=200, blank=True, default='')
    situacao = models.CharField("Situação cadastral", max_length=40, blank=True, default='')
    logradouro = models.CharField("Logradouro", max_length=150, blank=True, default='')
    numero = models.CharField("Número", max_length=20, blank=True, default='')
    complemento = models.CharField("Complemento", max_length=150, blank=True, default='')
    bairro = models.CharField("Bairro", max_length=100, blank=True, default='')
    cep = models.CharField("CEP", max_length=9, blank=True, default='')
    cidade = models.CharField("Cidade", max_length=100, blank=True, default='')
    uf = models.CharField("UF", max_length=2, blank=True, default='')
    codigo_municipio_ibge = models.CharField("Cód. município (IBGE)", max_length=7, blank=True, default='')
    status = models.CharField("Status", max_length=15, choices=STATUS_CHOICES, default=PENDENTE, db_index=True)
    mensagem = models.CharField("Observação da consulta", max_length=200, blank=True, default='')
    tentativas = models.PositiveSmallIntegerField(default=0)
    lote = models.ForeignKey(LoteConsultaCnpj, on_delete=models.SET_NULL, null=True, blank=True, related_name='cnpjs')
    criado_em = models.DateTimeField(auto_now_add=True)
    consultado_em = models.DateTimeField(null=True, blank=True)
    transferido_em = models.DateTimeField("Enviado para Clientes em", null=True, blank=True)

    class Meta:
        ordering = ['id']
        verbose_name = "Consulta de CNPJ"
        verbose_name_plural = "Consultas de CNPJ"

    def __str__(self):
        return self.cnpj

    @property
    def cnpj_formatado(self):
        c = self.cnpj
        return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


# --- CLIENTES DO BANCO (Banestes 1): base de clientes do banco, lida do arquivo do sistema GCB (ver core/banestes1.py) ---
class LoteBanestes1(models.Model):
    """Um trabalho em segundo plano: a leitura de um arquivo ou o cruzamento com Clientes Banescor.
    (ENVIO é a transferência antiga, que não existe mais: fica só no histórico.)"""
    IMPORTACAO, ENVIO, CRUZAMENTO = 'IMPORTACAO', 'ENVIO', 'CRUZAMENTO'
    TIPOS = [(IMPORTACAO, 'Importação de arquivo'), (ENVIO, 'Envio para Clientes'), (CRUZAMENTO, 'Cruzamento com Clientes Banescor')]
    NA_FILA, PROCESSANDO, CONCLUIDO, ERRO = 'NA_FILA', 'PROCESSANDO', 'CONCLUIDO', 'ERRO'
    STATUS_CHOICES = [(NA_FILA, 'Na fila'), (PROCESSANDO, 'Processando'), (CONCLUIDO, 'Concluído'), (ERRO, 'Erro')]

    tipo = models.CharField("Tipo", max_length=12, choices=TIPOS)
    status = models.CharField("Status", max_length=12, choices=STATUS_CHOICES, default=NA_FILA, db_index=True)
    arquivo = models.CharField("Arquivo", max_length=200, blank=True, default='')
    caminho = models.CharField("Arquivo temporário", max_length=300, blank=True, default='')
    carga_completa = models.BooleanField("Arquivo com a base completa", default=False)
    filtros = models.JSONField("O que enviar", default=dict, blank=True)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='lotes_banestes1')
    criado_em = models.DateTimeField(auto_now_add=True)
    concluido_em = models.DateTimeField(null=True, blank=True)
    batimento = models.DateTimeField("Último sinal do processamento", null=True, blank=True)
    # De onde continuar se o sistema for reiniciado: byte do arquivo (importação) ou último id enviado (envio)
    posicao = models.BigIntegerField(default=0)
    total = models.BigIntegerField(default=0)
    resumo = models.JSONField("Contagens", default=dict, blank=True)
    mensagem = models.CharField("Mensagem", max_length=300, blank=True, default='')

    class Meta:
        ordering = ['-id']
        verbose_name = "Processamento Banestes 1"
        verbose_name_plural = "Processamentos Banestes 1"

    def __str__(self):
        return f'{self.get_tipo_display()} #{self.pk}'


class ClienteBanestes1(models.Model):
    """Um cadastro do banco. A chave é o código GCB: o mesmo CPF pode ter mais de um cadastro lá, e há
    cadastros sem CPF. As colunas são o que a tela lista, filtra e envia; TODOS os campos do layout
    ficam em `linhas` (as linhas originais do arquivo, compactadas) e são lidos na hora de abrir a ficha."""
    PENDENTE, ENVIADO, REPETIDO, SEM_DOC, COM_LETRAS = 'PENDENTE', 'ENVIADO', 'REPETIDO', 'SEM_DOC', 'COM_LETRAS'
    ENVIO_CHOICES = [(PENDENTE, 'Vale para o CPF/CNPJ'), (ENVIADO, 'Transferido (antigo)'), (REPETIDO, 'CPF/CNPJ repetido'),
                     (SEM_DOC, 'Sem CPF/CNPJ válido'), (COM_LETRAS, 'CNPJ com letras')]
    NOVO, ALTERADO = 'NOVO', 'ALTERADO'

    codigo_gcb = models.BigIntegerField("Código GCB", unique=True)
    tipo = models.CharField("Tipo", max_length=1, choices=[('1', 'Pessoa Física'), ('2', 'Pessoa Jurídica')])
    documento = models.CharField("CPF / CNPJ", max_length=14, blank=True, default='', db_index=True)
    nome = models.CharField("Nome / Razão social", max_length=100, blank=True, default='', db_index=True)
    celular = models.CharField("Celular", max_length=14, blank=True, default='')
    telefone = models.CharField("Telefone", max_length=12, blank=True, default='')
    email = models.CharField("E-mail", max_length=40, blank=True, default='')
    cidade = models.CharField("Cidade", max_length=30, blank=True, default='')
    uf = models.CharField("UF", max_length=2, blank=True, default='')
    classificacao = models.CharField("Classificação", max_length=2, blank=True, default='')
    status = models.CharField("Status no banco", max_length=2, blank=True, default='', db_index=True)
    data_manutencao = models.DateField("Última manutenção no banco", null=True, blank=True)
    carga_completa = models.BooleanField("Veio do arquivo com a base completa", default=False)
    novidade = models.CharField("Na última importação", max_length=8, default=NOVO)
    lote = models.ForeignKey(LoteBanestes1, on_delete=models.SET_NULL, null=True, blank=True, related_name='clientes')
    atualizado_em = models.DateTimeField("Atualizado em", null=True, blank=True)
    envio = models.CharField("Situação do CPF/CNPJ", max_length=10, choices=ENVIO_CHOICES, default=PENDENTE, db_index=True)
    enviado_em = models.DateTimeField("Enviado para Clientes em", null=True, blank=True)
    # Da transferência antiga: o que foi gravado em Clientes (o 1º cruzamento usa para saber o que veio do banco)
    enviado = models.JSONField(default=dict, blank=True)
    assinatura = models.CharField(max_length=40, blank=True, default='')
    linhas = models.BinaryField(default=b'')

    class Meta:
        ordering = ['nome', 'id']
        verbose_name = "Cliente do Banco"
        verbose_name_plural = "Clientes do Banco"

    def __str__(self):
        return self.nome

    @property
    def documento_formatado(self):
        d = self.documento
        if len(d) == 11:
            return f'{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}'
        return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}' if len(d) == 14 else d


class ExtratoBase(models.Model):
    """Financeiro: linhas da planilha de um Extrato (Consórcio ou Banescap). As duas colunas escolhidas na importação formam
    a chave. Chave repetida entra, mas fica presa em Pendentes até ser tratada (por isso não é única no banco)."""
    SITUACOES = [
        ('IMPORTADOS', 'Importados'),
        ('PENDENTES', 'Pendentes'),
        ('NAO_PAGOS', 'Não Pagos'),
        ('PAGOS', 'Pagos'),
    ]
    situacao = models.CharField('Situação', max_length=20, choices=SITUACOES, default='IMPORTADOS', db_index=True)
    chave = models.CharField('Chave', max_length=500, db_index=True)
    coluna1 = models.CharField('Coluna da chave 1', max_length=150)
    coluna2 = models.CharField('Coluna da chave 2', max_length=150)
    valor1 = models.CharField('Valor da chave 1', max_length=200)
    valor2 = models.CharField('Valor da chave 2', max_length=200)
    # Campo da Produção que cada chave representa; vazio = não existe lá, só serve contra duplicado
    campo1 = models.CharField('Chave 1 na Produção', max_length=30, blank=True, default='')
    campo2 = models.CharField('Chave 2 na Produção', max_length=30, blank=True, default='')
    coluna_valor = models.CharField('Coluna de valores', max_length=150, blank=True, default='')
    valor = models.DecimalField('Valor', max_digits=18, decimal_places=6, null=True, blank=True)
    dados = models.JSONField('Linha da planilha', default=dict)
    # Colunas a mais trazidas do sistema pelo cruzamento do Documento com os Emitidos do produto
    cruzamento = models.JSONField('Dados do cliente', default=dict, blank=True)
    arquivo = models.CharField('Arquivo', max_length=255, blank=True)
    usuario = models.CharField('Importado por', max_length=150, blank=True)
    importado_em = models.DateTimeField('Importado em', auto_now_add=True)
    # Quando entrou em Pagos: é a coluna "Pagamento em" da tela
    enviado_em = models.DateTimeField('Enviado em', null=True, blank=True, db_index=True)

    class Meta:
        abstract = True
        ordering = ['id']

    def __str__(self):
        return f'{self.valor1} / {self.valor2}'


class ExtratoConsorcio(ExtratoBase):
    class Meta(ExtratoBase.Meta):
        abstract = False
        verbose_name = 'Extrato Consórcio'
        verbose_name_plural = 'Extrato Consórcio'


class ExtratoBanescap(ExtratoBase):
    class Meta(ExtratoBase.Meta):
        abstract = False
        verbose_name = 'Extrato Banescap'
        verbose_name_plural = 'Extrato Banescap'


class ParametrizacaoExtratoBase(models.Model):
    """Escolhas da última importação do Extrato (aba, linha, chaves e valor), usadas como padrão."""
    campo = models.CharField(max_length=30, unique=True)
    valor = models.CharField(max_length=150, blank=True)

    def __str__(self):
        return f'{self.campo}: {self.valor}'

    class Meta:
        abstract = True


class ParametrizacaoExtratoConsorcio(ParametrizacaoExtratoBase):
    pass


class ParametrizacaoExtratoBanescap(ParametrizacaoExtratoBase):
    pass
