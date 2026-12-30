# Testes do card Clientes do Banco e do cruzamento com Clientes Banescor (core/banestes1.py):  python manage.py test core.tests_banestes1
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_in
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from . import banestes1
from .banestes1_layout import CAMPOS, TAMANHO_LINHA
from .signals import funcao_ao_logar
from .models import Cliente, ClienteBanestes1, LoteBanestes1, PerfilUsuario, RegistroProducao, TipoPessoa

CPF_A, CPF_B, CNPJ_A = '52998224725', '11144477735', '11222333000181'


def linha(registro, tipo, documento, **campos):
    """Uma linha no layout: campos como c04='NOME' (o resto em branco; numérico completa com zeros)."""
    campos = {'01': registro, '02': tipo, '03': documento.zfill(14), **{k[1:]: v for k, v in campos.items()}}
    return ''.join((campos.get(seq, '').rjust(tam, '0') if tk in ('data', 'decimal') else campos.get(seq, '').ljust(tam))[:tam]
                   for seq, _, tam, tk in CAMPOS[registro]).encode('latin-1')


def pessoa(codigo, cpf=CPF_A, nome='MARIA SILVA', data='20260101', status='V', extras=(), **campos):
    base = {'c04': nome, 'c06': '1', 'c07': '000000001234567', 'c09': 'ES', 'c10': 'SSP', 'c11': '2', 'c12': '19800215', 'c16': 'ANA SILVA',
            'c17': '1', 'c23': '29100000', 'c24': 'RUA A', 'c25': '000010', 'c27': 'CENTRO', 'c29': 'VILA VELHA', 'c30': 'ES',
            'c47': '0027', 'c48': '0999991234', 'c49': 'MARIA@TESTE.COM', 'c104': data, 'c105': str(codigo).zfill(8), **campos}
    return [linha('10', '1', cpf, **base), *extras, linha('39', '1', cpf, c04='PE', c05=status)]


def empresa(codigo, cnpj=CNPJ_A, nome='EMPRESA LTDA', data='20260101'):
    return [linha('20', '2', cnpj, c04=nome, c12='20100310', c14='29100000', c15='AV B', c16='20', c20='VITORIA', c21='ES',
                  c62=data, c63=str(codigo).zfill(8)),
            linha('21', '2', cnpj, c33='1', c34='1-ME'), linha('39', '2', cnpj, c04='I', c05='VE')]


def arquivo(*clientes, data='20261002', total=None):
    n = len(clientes) if total is None else total
    linhas = [b'00' + data.encode(), *(li for c in clientes for li in c), f'99{n:08d}{n:08d}{0:08d}'.encode()]
    return b'\n'.join(li.ljust(TAMANHO_LINHA) for li in linhas) + b'\n'


class Banestes1Tests(TestCase):
    def setUp(self):
        TipoPessoa.objects.create(tipo_pessoa='Pessoa Física')
        TipoPessoa.objects.create(tipo_pessoa='Pessoa Jurídica')

    def importar(self, *clientes, completa=False, **opcoes):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(arquivo(*clientes, data='99999999' if completa else '20261002', **opcoes))
        lote = LoteBanestes1.objects.create(tipo='IMPORTACAO', caminho=f.name, carga_completa=completa, total=1)
        banestes1.processar(lote)
        self.assertFalse(os.path.exists(f.name))
        self.assertEqual(lote.status, 'CONCLUIDO')
        return lote

    def cruzar(self):
        """Roda o cruzamento que a importação deixou na fila."""
        lote = LoteBanestes1.objects.get(tipo='CRUZAMENTO', status='NA_FILA')
        banestes1.processar(lote)
        self.assertEqual(lote.status, 'CONCLUIDO', lote.mensagem)
        return lote.resumo

    def antigo(self, **campos):
        """Um cliente que já existia antes do cruzamento (sem passar pelo signal)."""
        Cliente.objects.bulk_create([Cliente(**campos)])
        return Cliente.objects.get(cpf_cnpj=campos['cpf_cnpj'])

    # --- layout e leitura
    def test_layout_soma_o_tamanho_da_linha(self):
        for registro, campos in CAMPOS.items():
            self.assertEqual(sum(c[2] for c in campos), TAMANHO_LINHA, registro)

    def test_importa_e_mostra_todos_os_dados(self):
        fonte = linha('12', '1', CPF_A, c04='PADARIA', c06='1', c08='PADEIRO', c12='150050')
        lote = self.importar(pessoa(1, extras=[fonte]), empresa(2))
        self.assertEqual((lote.resumo['lidos'], lote.resumo['novos'], lote.mensagem), (2, 2, ''))
        c = ClienteBanestes1.objects.get(codigo_gcb=1)
        self.assertEqual((c.documento, c.nome, c.celular, c.cidade, c.uf, c.status, c.classificacao),
                         (CPF_A, 'MARIA SILVA', '27999991234', 'VILA VELHA', 'ES', 'V', 'PE'))
        valores = {i['campo']: i['valor'] for b in banestes1.ficha(c) for item in b['itens'] for i in item}
        self.assertEqual(valores['Data de nascimento'], '15/02/1980')
        self.assertEqual(valores['Valor renda da fonte pagadora'], '1.500,50')
        self.assertEqual(valores['Sexo'], 'Feminino')
        self.assertEqual(valores['Status do Cliente'], 'Válido')

    def test_lixo_binario_e_data_invalida_nao_quebram(self):
        linhas = pessoa(1, c12='00001399')
        inicio, fim = banestes1.POSICOES['10', '15']
        linhas[0] = linhas[0][:inicio] + b'\x00' * (fim - inicio) + linhas[0][fim:]
        self.importar(linhas)
        campos = [i['campo'] for i in banestes1.ficha(ClienteBanestes1.objects.get())[0]['itens'][0]]
        self.assertNotIn('Nome do pai', campos)
        self.assertNotIn('Data de nascimento', campos)

    def test_avisa_quando_o_total_nao_bate(self):
        self.assertIn('informa 5', self.importar(pessoa(1), total=5).mensagem)

    # --- atualização
    def test_reimportar_so_atualiza_quem_mudou(self):
        self.importar(pessoa(1), pessoa(2, CPF_B, 'JOSE'))
        lote = self.importar(pessoa(1), pessoa(2, CPF_B, 'JOSE SOUZA', '20260505'), pessoa(3, '', 'SEM CPF'))
        self.assertEqual((lote.resumo['novos'], lote.resumo['alterados'], lote.resumo['sem_mudanca']), (1, 1, 1))
        self.assertEqual(ClienteBanestes1.objects.count(), 3)
        jose = ClienteBanestes1.objects.get(codigo_gcb=2)
        self.assertEqual((jose.nome, jose.novidade), ('JOSE SOUZA', 'ALTERADO'))
        self.assertEqual(ClienteBanestes1.objects.get(codigo_gcb=3).envio, 'SEM_DOC')

    def test_arquivo_antigo_nao_sobrescreve_o_novo(self):
        self.importar(pessoa(1, nome='NOME NOVO', data='20260601'))
        lote = self.importar(pessoa(1, nome='NOME VELHO', data='20250601'))
        self.assertEqual(lote.resumo['mais_antigos'], 1)
        self.assertEqual(ClienteBanestes1.objects.get().nome, 'NOME NOVO')

    def test_base_completa_mantem_registros_que_ela_nao_traz(self):
        fonte = linha('12', '1', CPF_A, c04='PADARIA', c06='1', c08='PADEIRO')
        self.importar(pessoa(1, extras=[fonte]))
        self.assertEqual(self.importar(pessoa(1, nome='OUTRO'), completa=True).resumo['mais_antigos'], 1)   # mesma data
        self.importar(pessoa(1, nome='MAIS NOVO', data='20260909'), completa=True)
        c = ClienteBanestes1.objects.get()
        self.assertEqual(c.nome, 'MAIS NOVO')
        self.assertIn('Fontes pagadoras', [b['titulo'] for b in banestes1.ficha(c)])
        self.assertEqual(self.importar(pessoa(1, nome='MAIS NOVO', data='20260909'), completa=True).resumo['sem_mudanca'], 1)

    def test_continua_de_onde_parou(self):
        real, chamadas = banestes1._gravar, []

        def cai_no_segundo_bloco(operacao):
            chamadas.append(1)
            if len(chamadas) == 2:
                raise SystemExit
            return real(operacao)
        clientes = [pessoa(i, '', f'P{i}') for i in range(1, 6)]
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(arquivo(*clientes))
        lote = LoteBanestes1.objects.create(tipo='IMPORTACAO', caminho=f.name, total=1)
        with patch.object(banestes1, 'CLIENTES_POR_BLOCO', 2):
            with patch.object(banestes1, '_gravar', cai_no_segundo_bloco), self.assertRaises(SystemExit):
                banestes1.importar(lote)
            self.assertEqual(ClienteBanestes1.objects.count(), 2)
            lote = LoteBanestes1.objects.get(id=lote.id)
            banestes1.processar(lote)
        self.assertEqual((ClienteBanestes1.objects.count(), lote.resumo['lidos'], lote.resumo['novos'], lote.mensagem), (5, 5, 5, ''))

    # --- uma linha por CPF/CNPJ
    def test_cpf_repetido_no_banco_aparece_uma_vez(self):
        self.importar(pessoa(1, nome='ANTIGO', data='20250101'), pessoa(2, nome='MAIS NOVO', data='20260909', status='VE'))
        self.assertEqual([c.nome for c in banestes1.visiveis()], ['MAIS NOVO'])
        ClienteBanestes1.objects.update(envio='ENVIADO')         # base que já tinha usado a transferência antiga
        self.importar(pessoa(3, nome='NOVISSIMO', data='20261001'))
        self.assertEqual([c.nome for c in banestes1.visiveis()], ['NOVISSIMO'])

    # --- cruzamento com Clientes Banescor
    def test_banco_atualiza_cliente_pelo_cpf_e_guarda_o_anterior(self):
        self.antigo(cpf_cnpj=CPF_A, nome='María Silva', email='velho@x.com', cep='29000-000', logradouro='RUA VELHA', cidade='SERRA')
        registro = RegistroProducao.objects.create(cpf_cnpj=CPF_A, cliente='MARIA')
        self.importar(pessoa(1), pessoa(2, CPF_B, 'QUEM NAO E CLIENTE'))
        self.assertEqual(self.cruzar(), {'atualizados': 1, 'lidos': 1})
        c = Cliente.objects.get()                                # não cria quem não é cliente Banescor
        self.assertEqual((c.nome, c.email, c.logradouro, c.numero, c.cidade, c.celular, c.rg, str(c.data_nascimento), c.cruzamento),
                         ('María Silva', 'MARIA@TESTE.COM', 'RUA A', '10', 'VILA VELHA', '27999991234', '1234567', '1980-02-15', 'Cruzado'))
        self.assertEqual((c.banco_dados['antes']['email'], c.banco_dados['antes']['logradouro']), ('velho@x.com', 'RUA VELHA'))
        registro.refresh_from_db()
        self.assertEqual((registro.cliente_cadastro, registro.email), (c, 'MARIA@TESTE.COM'))

    def test_correcao_feita_aqui_so_muda_se_o_banco_mudar(self):
        self.antigo(cpf_cnpj=CPF_A, nome='MARIA')
        self.importar(pessoa(1))
        self.cruzar()
        Cliente.objects.update(email='corrigido@x.com', logradouro='RUA CERTA')
        self.importar(pessoa(1, data='20260909', c48='0988887777'))              # o banco só mudou o celular
        self.cruzar()
        c = Cliente.objects.get()
        self.assertEqual((c.email, c.logradouro, c.celular), ('corrigido@x.com', 'RUA CERTA', '27988887777'))
        self.importar(pessoa(1, data='20261009', c48='0988887777', c49='NOVO@BANCO.COM', c24='RUA NOVA'))
        self.cruzar()
        c.refresh_from_db()
        self.assertEqual((c.email, c.logradouro), ('NOVO@BANCO.COM', 'RUA NOVA'))
        banestes1.pedir_cruzamento()
        self.assertEqual(self.cruzar(), {'sem_mudanca': 1, 'lidos': 1})

    def test_cliente_novo_ja_entra_cruzado_sem_perder_o_digitado(self):
        self.importar(pessoa(1))
        c = Cliente.objects.create(cpf_cnpj=CPF_A, nome='MARIA', email='digitado@x.com')
        c.refresh_from_db()
        self.assertEqual((c.email, c.logradouro, c.celular, c.cruzamento, c.faltando),
                         ('digitado@x.com', 'RUA A', '27999991234', 'Cruzado', ''))
        self.assertEqual(self.cruzar(), {'sem_mudanca': 1, 'lidos': 1})

    def test_mostra_quem_nao_cruzou_e_o_que_falta(self):
        self.importar(pessoa(1))
        fora = Cliente.objects.create(cpf_cnpj=CPF_B, nome='JOSE')
        trocado = Cliente.objects.create(cpf_cnpj=CPF_A, nome='PEDRO SOUZA')
        sem = Cliente.objects.create(nome='SEM CPF')
        empresa_ = Cliente.objects.create(cpf_cnpj=CNPJ_A, nome='EMPRESA', email='e@x.com', celular='27999990000')
        self.assertEqual([Cliente.objects.get(id=c.id).cruzamento for c in (fora, trocado, sem, empresa_)],
                         ['Não está no banco', 'Nome diferente no banco', 'Sem CPF/CNPJ', 'CNPJ (Receita)'])
        self.assertEqual((fora.faltando, sem.faltando, empresa_.faltando),
                         ('Endereço, Telefone, E-mail', 'CPF/CNPJ, Endereço, Telefone, E-mail', 'Endereço'))
        self.assertEqual(Cliente.objects.get(id=trocado.id).logradouro, '')      # CPF de outra pessoa: nada é copiado
        # corrigiu o nome: cruza; trocou o CPF: deixa de ser aquela pessoa
        trocado.nome = 'MARIA SOUZA'
        trocado.save()
        self.assertEqual(Cliente.objects.get(id=trocado.id).cruzamento, 'Cruzado')
        trocado.cpf_cnpj = '39053344705'
        trocado.save()
        self.assertEqual(Cliente.objects.get(id=trocado.id).cruzamento, 'Não está no banco')
        # o arquivo seguinte do banco trouxe o que faltava
        self.importar(pessoa(2, CPF_B, 'JOSE LIMA'))
        self.cruzar()
        fora.refresh_from_db()
        self.assertEqual((fora.cruzamento, fora.faltando), ('Cruzado', ''))

    def test_excluir_do_banco_nao_mexe_em_clientes_banescor(self):
        self._entrar(2, 3)
        self.importar(pessoa(1), pessoa(2, nome='ANTIGO', data='20200101'), pessoa(3, CPF_B, 'JOSE'), empresa(4))
        Cliente.objects.create(cpf_cnpj=CPF_A, nome='MARIA')
        self.cruzar()
        um = {'ids': [ClienteBanestes1.objects.get(codigo_gcb=1).id]}
        self.assertFalse(self._post('banestes1_excluir', um)['ok'])                      # editor não exclui
        PerfilUsuario.objects.update(base_form_banestes1=3)
        self.client.force_login(User.objects.get())
        self.assertFalse(self._post('banestes1_excluir', {})['ok'])                      # nada marcado
        self.assertEqual(self._post('banestes1_excluir', um), {'ok': True, 'total': 1})
        # o repetido oculto (2) sai junto; o cliente fica com os dados
        self.assertEqual(sorted(ClienteBanestes1.objects.values_list('codigo_gcb', flat=True)), [3, 4])
        c = Cliente.objects.get()
        self.assertEqual((c.logradouro, c.cruzamento), ('RUA A', 'Não está no banco'))
        self.assertEqual(self._post('banestes1_excluir', {'todos': True, 'colunas': {'tipo': {'valores': ['Jurídica']}}})['total'], 1)
        self.assertEqual(ClienteBanestes1.objects.get().codigo_gcb, 3)

    def test_cnpj_nao_cruza(self):
        self.antigo(cpf_cnpj=CNPJ_A, nome='EMPRESA LTDA', tipo_pessoa=TipoPessoa.objects.get(tipo_pessoa='Pessoa Jurídica'))
        self.importar(empresa(1))
        self.assertEqual(self.cruzar(), {'sem_cpf': 1, 'lidos': 1})
        self.assertEqual(Cliente.objects.get().logradouro, '')

    def test_quem_veio_da_transferencia_antiga_mantem_o_que_foi_corrigido(self):
        self.importar(pessoa(1))
        ClienteBanestes1.objects.update(envio='ENVIADO', enviado={'email': 'MARIA@TESTE.COM', 'celular': '27999991234'})
        self.antigo(cpf_cnpj=CPF_A, nome='MARIA SILVA', email='corrigido@x.com')
        self.cruzar()
        self.assertEqual((Cliente.objects.get().email, Cliente.objects.get().logradouro), ('corrigido@x.com', 'RUA A'))

    def test_transferencia_que_ficou_na_fila_nao_cria_clientes(self):
        self.importar(pessoa(1))
        lote = LoteBanestes1.objects.create(tipo='ENVIO', total=1)
        banestes1.processar(lote)
        self.assertEqual((lote.status, Cliente.objects.count()), ('CONCLUIDO', 0))

    # --- telas
    def _entrar(self, nivel, clientes=0):
        # A auditoria de login usa request.user, que o cliente de testes do Django não preenche
        user_logged_in.disconnect(funcao_ao_logar)
        self.addCleanup(user_logged_in.connect, funcao_ao_logar)
        user = User.objects.create_user('u', password='x')
        PerfilUsuario.objects.update_or_create(usuario=user, defaults={'base_form_banestes1': nivel, 'base_form_clientes': clientes})
        self.client.force_login(User.objects.get(id=user.id))

    def _enviar_arquivo(self, conteudo, pedaco=5000):
        token = ''
        for inicio in range(0, len(conteudo), pedaco):
            r = self.client.post(reverse('banestes1_enviar_parte'), {
                'inicio': inicio, 'total': len(conteudo), 'token': token, 'arquivo': '20261002.TGCBIEIBKA',
                'parte': SimpleUploadedFile('parte', conteudo[inicio:inicio + pedaco])})
            if r.status_code != 200:
                return r
            token = r.json().get('token')
        return r

    def test_envio_em_pedacos_pela_tela(self):
        self._entrar(2, 2)
        conteudo = arquivo(pessoa(1), empresa(2))
        with tempfile.TemporaryDirectory() as pasta, patch.object(banestes1, 'pasta_temp', lambda: Path(pasta)), \
                patch.object(banestes1, 'garantir_worker'):
            self.assertIn('layout', self._enviar_arquivo(b'nome;cpf\n').json()['erro'])
            self.assertIn('incompleto', self._enviar_arquivo(conteudo[:6000]).json()['erro'])
            self.assertEqual(os.listdir(pasta), [])
            self.assertTrue(self._enviar_arquivo(conteudo).json()['concluido'])
            lote = LoteBanestes1.objects.get()
            self.assertEqual(Path(lote.caminho).read_bytes(), conteudo)
            banestes1.processar(lote)
            filtro = {'colunas': {'documento': {'contem': '529.982'}}}
            r = self._post('banestes1_dados', filtro)
            self.assertEqual([li['nome'] for li in r['linhas']], ['MARIA SILVA'])
            self.assertEqual((r['total'], r['filtrados']), (2, 1))
            self.assertEqual(self._post('banestes1_cruzar', {}), {'ok': True})
            lotes = self.client.get(reverse('banestes1_progresso')).json()['lotes']
            self.assertEqual([(li['tipo'], li['pct']) for li in lotes], [('CRUZAMENTO', 0), ('IMPORTACAO', 100)])
        ficha = self.client.get(reverse('banestes1_ficha', args=[ClienteBanestes1.objects.first().id])).json()
        self.assertTrue(ficha['blocos'])
        self.assertContains(self.client.get(reverse('base_formularios')), 'Clientes do Banco')

    def _post(self, rota, dados):
        return self.client.post(reverse(rota), dados, content_type='application/json').json()

    def test_filtros_e_ordem_dos_cabecalhos(self):
        self._entrar(1)
        self.antigo(cpf_cnpj=CPF_A, nome='MARIA')
        self.importar(pessoa(1), empresa(2), pessoa(3, '', '0000', data='00000000', status='', c24='', c29='', c30=''))
        self.cruzar()

        def nomes(ordem='', decrescente=False, **colunas):
            r = self._post('banestes1_dados', {'colunas': colunas, 'ordem': ordem, 'decrescente': decrescente})
            self.assertEqual(r['filtrados'], len(r['linhas']))
            return [li['nome'] for li in r['linhas']]
        self.assertEqual(nomes(), ['EMPRESA LTDA', 'MARIA SILVA', '0000'])                       # sem nome de verdade no fim
        self.assertEqual(nomes('codigo_gcb', True), ['0000', 'EMPRESA LTDA', 'MARIA SILVA'])
        # O que a lista do cabeçalho oferece tem de filtrar exatamente quem mostra aquele valor, em todas as colunas
        linhas = self._post('banestes1_dados', {})['linhas']
        for coluna in banestes1.COLUNAS:
            valores = self._post('banestes1_valores', {'coluna': coluna})['valores']
            self.assertEqual(set(valores), {li[coluna] for li in linhas}, coluna)
            for valor in valores:
                esperado = [li['nome'] for li in linhas if li[coluna] == valor]
                self.assertEqual(nomes(**{coluna: {'valores': [valor]}}), esperado, (coluna, valor))
                self.assertEqual(nomes(**{coluna: {'contem': '', 'exceto': [valor]}}),
                                 [li['nome'] for li in linhas if li[coluna] != valor], (coluna, valor))
        self.assertEqual(nomes(nome={'valores': []}), [])
        self.assertEqual(nomes(nome={'contem': 'mária'}), ['MARIA SILVA'])
        self.assertEqual(nomes(data_manutencao={'contem': '/2026'}, tipo={'valores': ['Jurídica']}), ['EMPRESA LTDA'])
        # A lista de uma coluna respeita o filtro das outras, e não o dela mesma
        filtro = {'tipo': {'valores': ['Jurídica']}}
        self.assertEqual(self._post('banestes1_valores', {'coluna': 'status', 'colunas': filtro})['valores'], ['Vencido'])
        self.assertEqual(self._post('banestes1_valores', {'coluna': 'tipo', 'colunas': filtro})['valores'], ['Física', 'Jurídica'])
        self.assertEqual(self.client.post(reverse('banestes1_dados'), '[1]', content_type='application/json').status_code, 200)

    def test_permissoes(self):
        self._entrar(1)
        self.assertEqual(self.client.get(reverse('lista_banestes1')).status_code, 200)
        self.assertEqual(self.client.post(reverse('banestes1_enviar_parte')).status_code, 403)
        self.assertEqual(self.client.post(reverse('banestes1_cruzar')).status_code, 403)
        PerfilUsuario.objects.update(base_form_banestes1=0)
        self.client.force_login(User.objects.get())
        self.assertEqual(self.client.get(reverse('lista_banestes1')).status_code, 302)
        for rota in ('banestes1_dados', 'banestes1_valores'):
            self.assertEqual(self.client.post(reverse(rota)).status_code, 403)
        self.assertEqual(self.client.get(reverse('banestes1_progresso')).status_code, 403)
