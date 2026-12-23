# Testes da regra "card Clientes e a base" (ver core/clientes_sync.py):
#   python manage.py test core.tests_clientes_sync

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from .clientes_sync import atualizar_cliente_da_receita, completar_codigo_ibge, levar_registro_para_clientes, sincronizar_cliente
from .consulta_cnpj_fila import processar_um
from .models import Agrupamento, Cliente, ConsultaCnpj, RegistroProducao, TipoPessoa
from .views_consulta_cnpj import transferir_para_clientes


class SincronizacaoClienteTests(TestCase):
    def setUp(self):
        TipoPessoa.objects.create(tipo_pessoa='Pessoa Física')
        TipoPessoa.objects.create(tipo_pessoa='Pessoa Jurídica')

    def _importar(self, **campos):
        """Simula uma linha de planilha chegando na importacao."""
        dados = {
            'cpf_cnpj': '12345678901',
            'nome': 'MARIA SILVA',
            'email': 'maria@antigo.com',
            'celular': '27999990000',
        }
        dados.update(campos)
        return sincronizar_cliente(**dados)

    def test_reimportacao_atualiza_o_cadastro_em_vez_de_duplicar(self):
        cliente = self._importar()
        mesmo = self._importar(nome='MARIA SILVA SANTOS', email='maria@novo.com')

        self.assertEqual(cliente.id, mesmo.id)
        self.assertEqual(Cliente.objects.count(), 1)

        cliente.refresh_from_db()
        self.assertEqual(cliente.nome, 'MARIA SILVA SANTOS')
        self.assertEqual(cliente.email, 'maria@novo.com')

    def test_documento_formatado_e_o_mesmo_cliente(self):
        antigo = Cliente.objects.create(cpf_cnpj='123.456.789-01', nome='MARIA')
        cliente = self._importar()

        self.assertEqual(antigo.id, cliente.id)
        self.assertEqual(Cliente.objects.count(), 1)
        # o cadastro antigo fica normalizado com so numeros
        self.assertEqual(cliente.cpf_cnpj, '12345678901')

    def test_alteracao_no_card_clientes_desce_para_o_registo(self):
        cliente = self._importar()
        registro = RegistroProducao.objects.create(
            cliente_cadastro=cliente, cpf_cnpj='12345678901',
            cliente='MARIA SILVA', email='maria@antigo.com',
        )

        cliente.nome = 'MARIA SILVA SANTOS'
        cliente.email = 'maria@novo.com'
        cliente.save()

        registro.refresh_from_db()
        self.assertEqual(registro.cliente, 'MARIA SILVA SANTOS')
        self.assertEqual(registro.email, 'maria@novo.com')

    def test_registo_antigo_sem_vinculo_e_adotado_pelo_cpf(self):
        registro = RegistroProducao.objects.create(
            cpf_cnpj='12345678901', cliente='MARIA', email='maria@antigo.com',
        )
        cliente = self._importar(email='maria@novo.com')

        registro.refresh_from_db()
        self.assertEqual(registro.cliente_cadastro_id, cliente.id)
        self.assertEqual(registro.email, 'maria@novo.com')

    def test_linha_sem_cpf_nao_cria_cliente(self):
        self.assertIsNone(self._importar(cpf_cnpj=''))
        self.assertEqual(Cliente.objects.count(), 0)

    def test_tipo_pessoa_vem_do_tamanho_do_documento(self):
        pf = self._importar()
        pj = self._importar(cpf_cnpj='12345678000199', nome='EMPRESA LTDA')

        self.assertEqual(pf.tipo_pessoa.tipo_pessoa, 'Pessoa Física')
        self.assertEqual(pj.tipo_pessoa.tipo_pessoa, 'Pessoa Jurídica')

    def test_cpf_com_zeros_a_mais_ou_a_menos_e_o_mesmo_cliente(self):
        cliente = self._importar(cpf_cnpj='11144477735', tipo_pessoa='Física')
        for forma in ('00011144477735', '111.444.777-35', '011144477735'):
            self.assertEqual(self._importar(cpf_cnpj=forma, tipo_pessoa='Física').id, cliente.id)
        # CPF que começa com zero e perdeu o zero no Excel
        zero = self._importar(cpf_cnpj='00000000272', tipo_pessoa='')
        self.assertEqual(self._importar(cpf_cnpj='272').id, zero.id)
        self.assertEqual(Cliente.objects.count(), 2)

    def test_cadastro_antigo_gravado_com_zeros_a_mais_e_reaproveitado(self):
        antigo = Cliente.objects.create(cpf_cnpj='00011144477735', nome='MARIA',
                                        tipo_pessoa=TipoPessoa.objects.get(tipo_pessoa='Pessoa Física'))
        cliente = self._importar(cpf_cnpj='11144477735')
        self.assertEqual(cliente.id, antigo.id)
        self.assertEqual(cliente.cpf_cnpj, '11144477735')

    def test_cnpj_que_comeca_com_zeros_nao_vira_cpf(self):
        pj = self._importar(cpf_cnpj='00000000000191', nome='BANCO', tipo_pessoa='Jurídica')
        self.assertEqual(pj.cpf_cnpj, '00000000000191')

    def test_endereco_do_cpf_atualiza_e_vazio_nao_apaga(self):
        casa = {'cep': '29160-750', 'logradouro': 'RUA A', 'numero': '10', 'complemento': 'AP 1', 'uf': 'ES'}
        cliente = self._importar(cpf_cnpj='11144477735', endereco=casa)
        self._importar(cpf_cnpj='11144477735', endereco={'cep': '', 'logradouro': '', 'numero': '12'})
        cliente.refresh_from_db()
        self.assertEqual((cliente.logradouro, cliente.numero, cliente.complemento), ('RUA A', '12', 'AP 1'))
        # mudou de casa: o complemento antigo não vale mais
        self._importar(cpf_cnpj='11144477735', endereco={'cep': '29015-500', 'logradouro': 'RUA B', 'numero': '5'})
        cliente.refresh_from_db()
        self.assertEqual((cliente.logradouro, cliente.numero, cliente.complemento), ('RUA B', '5', ''))

    def test_receita_atualiza_cnpj_sem_mexer_no_contato(self):
        cliente = self._importar(cpf_cnpj='11222333000181', nome='NOME VELHO',
                                 endereco={'cep': '29000-000', 'logradouro': 'RUA VELHA', 'numero': '1'})
        consulta = ConsultaCnpj(cnpj='11222333000181', razao_social='RAZAO NOVA', situacao='ATIVA', cep='29100-000',
                                logradouro='RUA NOVA', numero='2', cidade='VITORIA', uf='ES')
        self.assertEqual(atualizar_cliente_da_receita(consulta), 'atualizado')
        cliente.refresh_from_db()
        self.assertEqual((cliente.nome, cliente.logradouro, cliente.numero), ('RAZAO NOVA', 'RUA NOVA', '2'))
        self.assertEqual((cliente.email, cliente.celular), ('maria@antigo.com', '27999990000'))
        self.assertEqual(atualizar_cliente_da_receita(consulta), 'sem_mudanca')
        self.assertEqual(Cliente.objects.count(), 1)

    def test_enviado_para_clientes_sai_da_consulta_cnpj(self):
        novo = ConsultaCnpj.objects.create(cnpj='11222333000181', razao_social='EMPRESA A', status='OK')
        ConsultaCnpj.objects.create(cnpj='19131243000197', status='NAO_ENCONTRADO')
        total = transferir_para_clientes(ConsultaCnpj.objects.all())
        self.assertEqual((total['criados'], total['erros']), (1, 0))
        self.assertEqual(Cliente.objects.get().nome, 'EMPRESA A')
        # só o enviado sai; o não encontrado continua para a pessoa ver
        self.assertEqual(list(ConsultaCnpj.objects.values_list('cnpj', flat=True)), ['19131243000197'])
        self.assertFalse(ConsultaCnpj.objects.filter(id=novo.id).exists())

    def test_codigo_ibge_vai_para_o_cliente_e_acompanha_a_cidade(self):
        cliente = self._importar(cpf_cnpj='11222333000181', endereco={'cidade': 'Vitória', 'uf': 'ES'})
        consulta = ConsultaCnpj(cnpj='11222333000181', cidade='VITORIA', uf='ES', codigo_municipio_ibge='3205309')
        completar_codigo_ibge(consulta)
        cliente.refresh_from_db()
        self.assertEqual(cliente.codigo_municipio_ibge, '3205309')
        # endereço oficial em outra cidade: vem o código dela
        for campo, valor in {'cep': '29100-000', 'logradouro': 'RUA', 'numero': '1', 'cidade': 'VILA VELHA',
                             'codigo_municipio_ibge': '3205200'}.items():
            setattr(consulta, campo, valor)
        atualizar_cliente_da_receita(consulta)
        cliente.refresh_from_db()
        self.assertEqual((cliente.cidade, cliente.codigo_municipio_ibge), ('VILA VELHA', '3205200'))
        # endereço incompleto de outra cidade não troca a cidade nem o código
        consulta.numero, consulta.cidade, consulta.codigo_municipio_ibge = '', 'SERRA', '3205002'
        atualizar_cliente_da_receita(consulta)
        cliente.refresh_from_db()
        self.assertEqual((cliente.cidade, cliente.codigo_municipio_ibge), ('VILA VELHA', '3205200'))
        # CPF que muda de cidade pela planilha (sem código): o código antigo não vale mais
        pessoa = self._importar(cpf_cnpj='11144477735', endereco={'cidade': 'Vitória', 'uf': 'ES'})
        Cliente.objects.filter(id=pessoa.id).update(codigo_municipio_ibge='3205309')
        self._importar(cpf_cnpj='11144477735', endereco={'cidade': 'VITORIA', 'uf': 'ES'})
        pessoa.refresh_from_db()
        self.assertEqual(pessoa.codigo_municipio_ibge, '3205309')
        self._importar(cpf_cnpj='11144477735', endereco={'cidade': 'Serra', 'uf': 'ES'})
        pessoa.refresh_from_db()
        self.assertEqual(pessoa.codigo_municipio_ibge, '')

    def test_fila_atualiza_cliente_existente_e_tira_da_consulta(self):
        cliente = self._importar(cpf_cnpj='11222333000181', nome='NOME VELHO')
        ja_cliente = ConsultaCnpj.objects.create(cnpj='11222333000181')
        nao_cliente = ConsultaCnpj.objects.create(cnpj='19131243000197')
        with patch('core.consulta_cnpj_fila.consultar_dados_base', side_effect=lambda c: {'razao_social': 'DA RECEITA'}):
            self.assertEqual([processar_um(ja_cliente), processar_um(nao_cliente)], ['ok', 'ok'])
        cliente.refresh_from_db()
        self.assertEqual(cliente.nome, 'DA RECEITA')
        self.assertEqual(list(ConsultaCnpj.objects.values_list('cnpj', 'status')), [('19131243000197', 'OK')])

    def test_consorcio_so_toca_clientes_depois_de_emitido(self):
        ag = Agrupamento.objects.create(agrupamento='Consórcio')
        reg = RegistroProducao.objects.create(
            agrupamento=ag, fase='PENDENTES', cpf_cnpj='11144477735', cliente='MARIA NOVA', email='novo@x.com',
            dados_para_clientes={'cep': '29000-000', 'logradouro': 'RUA A'})
        # mudança no card Clientes não adota nem sobrescreve o que ainda está em tratamento
        cliente = self._importar(cpf_cnpj='11144477735')
        reg.refresh_from_db()
        self.assertEqual((reg.cliente_cadastro, reg.email), (None, 'novo@x.com'))
        # ao emitir: atualiza o mesmo cliente com os dados do registro e liga os dois
        reg.fase = 'EMITIDOS'
        self.assertEqual(levar_registro_para_clientes(reg).id, cliente.id)
        reg.save()
        cliente.refresh_from_db()
        self.assertEqual((cliente.email, cliente.logradouro, Cliente.objects.count()), ('novo@x.com', 'RUA A', 1))
        self.assertEqual((reg.cliente_cadastro_id, reg.dados_para_clientes), (cliente.id, None))

    def test_unificar_clientes_junta_sem_perder_registro(self):
        pf = TipoPessoa.objects.get(tipo_pessoa='Pessoa Física')
        velho = Cliente.objects.create(cpf_cnpj='11144477735', nome='MARIA', celular='27999990000', tipo_pessoa=pf, observacoes='obs')
        novo = Cliente.objects.create(cpf_cnpj='00011144477735', nome='MARIA S', email='n@x.com', tipo_pessoa=pf)
        reg = RegistroProducao.objects.create(cliente_cadastro=novo, cpf_cnpj='00011144477735')
        call_command('unificar_clientes', simular=True, stdout=StringIO())
        self.assertEqual(Cliente.objects.count(), 2)
        call_command('unificar_clientes', stdout=StringIO())
        velho.refresh_from_db(); reg.refresh_from_db()
        self.assertEqual(Cliente.objects.count(), 1)
        self.assertEqual((velho.nome, velho.celular, velho.email, velho.observacoes), ('MARIA S', '27999990000', 'n@x.com', 'obs'))
        self.assertEqual((reg.cliente_cadastro_id, reg.cpf_cnpj), (velho.id, '11144477735'))
