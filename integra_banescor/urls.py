from django.contrib import admin
from django.urls import path
from core import views, views_vendas, views_usuarios, views_base_formularios, views_favoritos, views_links, views_consulta_cnpj, views_banestes1, views_consorcio, views_extrato_consorcio
from django.contrib.auth import views as auth_views


urlpatterns = [
    path('admin/', admin.site.urls),
    
    # LIMPA A PAGINA ESPECIFICA
    path('deletar-tudo/<str:tipo>/', views.deletar_tudo, name='deletar_tudo'),
    
    # 1. ROTA DA RAIZ
    path('', views.home, name='home'),
    
    path('importar/unidades/', views.importar_unidades, name='importar_unidades'),

    # 2. ROTA DO PAINEL DE CARDS
    path('base/formularios/', views_base_formularios.base_formularios, name='base_formularios'),
    
    # 3. ROTA DO PAINEL DE COLABORADORES
    path('importar/colaboradores/', views.importar_colaboradores, name='importar_colaboradores'),
    
    # 4. ROTA DO PAINEL DE RAMOS
    path('importar/ramos/', views.importar_ramos, name='importar_ramos'),
    

    # 5. ROTA DO PAINEL DE LISTAGENS
    path('agrupamentos/', views_base_formularios.lista_agrupamentos, name='lista_agrupamentos'),
    
    # 6. ROTA DO PAINEL DE UNIDADES
    path('unidades/', views_base_formularios.lista_unidades, name='lista_unidades'), 
    
    path('produtos/', views_base_formularios.lista_produtos, name='lista_produtos'),
    path('ramos/', views_base_formularios.lista_ramos, name='lista_ramos'),
    path('metas/', views_base_formularios.lista_metas, name='lista_metas'),
    
    # 6.1 AÇÕES
    path('excluir-massa/', views.excluir_em_massa, name='excluir_em_massa'),
    
    # 6.2 EXTRAS
    path('base/processamentos/', views.base_processamentos, name='base_processamentos'),
    path('base/relatorios/', views.base_relatorios, name='base_relatorios'),
    
    path('colaboradores/', views_base_formularios.lista_colaboradores, name='lista_colaboradores'),
    
    path('contratados/', views_base_formularios.lista_contratados, name='lista_contratados'),
    
    path('seguradoras/', views_base_formularios.lista_seguradoras, name='lista_seguradoras'),
    
    path('tipos-documentos/', views_base_formularios.lista_tiposdoc, name='lista_tiposdoc'),

    path('base/formularios/estados-anbima/', views_base_formularios.lista_estados_anbima, name='lista_estados_anbima'),
    path('base/formularios/fundos-anbima/', views_base_formularios.lista_fundos_anbima, name='lista_fundos_anbima'),

    path('producao/processamentos/habitacional/', views.producao_habitacional_import, name='producao_habitacional_import'),
    path('producao/processamentos/anbima/', views.producao_anbima, name='producao_anbima'),
    # ANBIMA antigo = importacao_anbima_antigo | ANBIMA = importacao_anbima (novo, 3 arquivos)
    path('producao/processamentos/anbima/antigo/', views.producao_anbima_antigo, name='producao_anbima_antigo'),
    path('producao/processamentos/anbima/importacao/', views.producao_anbima_importacao, name='producao_anbima_importacao'),
    path('producao/processamentos/odonto/', views.producao_odonto_import, name='producao_odonto_import'),
    path('producao/processamentos/consorcio/', views_consorcio.producao_consorcio_import, name='producao_consorcio_import'),
    path('producao/processamentos/consorcio/colunas/', views_consorcio.consorcio_colunas, name='consorcio_colunas'),
    path('producao/processamentos/consorcio/importar/', views_consorcio.consorcio_importar, name='consorcio_importar'),
    path('producao/processamentos/base-novo/', views.producao_base_novo_import, name='producao_base_novo_import'),

    
    path('producao/formularios/<int:agrupamento_id>/<str:fase>/', views.producao_lista_fase, name='producao_lista_fase'),
    
    # 7. ROTA DO PAINEL DE VOLTAR TELA LOGIN
    path('logout/', views.sair_do_sistema, name='logout'),
    
    path('clientes/', views_base_formularios.lista_clientes, name='lista_clientes'),
    path('consulta-cnpj/', views_consulta_cnpj.lista_consulta_cnpj, name='lista_consulta_cnpj'),
    path('consulta-cnpj/exportar/', views_consulta_cnpj.exportar_consulta_cnpj, name='exportar_consulta_cnpj'),
    path('base/processamentos/consulta-cnpj/', views_consulta_cnpj.processar_consulta_cnpj, name='processar_consulta_cnpj'),
    path('base/processamentos/consulta-cnpj/previa/', views_consulta_cnpj.consulta_cnpj_previa, name='consulta_cnpj_previa'),
    path('base/processamentos/consulta-cnpj/iniciar/', views_consulta_cnpj.consulta_cnpj_iniciar, name='consulta_cnpj_iniciar'),
    path('base/processamentos/consulta-cnpj/progresso/', views_consulta_cnpj.consulta_cnpj_progresso, name='consulta_cnpj_progresso'),
    path('base/processamentos/consulta-cnpj/transferir/', views_consulta_cnpj.consulta_cnpj_transferir, name='consulta_cnpj_transferir'),
    path('base/processamentos/consulta-cnpj/reprocessar/', views_consulta_cnpj.consulta_cnpj_reprocessar, name='consulta_cnpj_reprocessar'),
    path('banestes-1/', views_banestes1.lista_banestes1, name='lista_banestes1'),
    path('banestes-1/dados/', views_banestes1.banestes1_dados, name='banestes1_dados'),
    path('banestes-1/valores/', views_banestes1.banestes1_valores, name='banestes1_valores'),
    path('banestes-1/enviar-parte/', views_banestes1.banestes1_enviar_parte, name='banestes1_enviar_parte'),
    path('banestes-1/progresso/', views_banestes1.banestes1_progresso, name='banestes1_progresso'),
    path('banestes-1/excluir/', views_banestes1.banestes1_excluir, name='banestes1_excluir'),
    path('banestes-1/cruzar/', views_banestes1.banestes1_cruzar, name='banestes1_cruzar'),
    path('banestes-1/<int:cliente_id>/', views_banestes1.banestes1_ficha, name='banestes1_ficha'),
    path('clientes/consultar-cnpj/', views_base_formularios.consultar_cnpj_cliente, name='consultar_cnpj_cliente'),
    
    # 7.1 TELA LOGIN 
    path('login/', views.login_view, name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
       
    # 9. ROTA DO PAINEL DE PRODUÇÃO
    path('producao/formularios/', views.producao_formularios, name='producao_formularios'),
    path('producao/formularios/painel/<int:agrupamento_id>/', views.producao_formularios_painel, name='producao_formularios_painel'),
    path('producao/formularios/painel/<int:agrupamento_id>/fechar-mes/', views.producao_fechar_mes, name='producao_fechar_mes'),

    # 9.1 Esta rota abre a tela com os Cards (index)
    path('producao/vendas/', views_vendas.producao_vendas, name='producao_vendas'),
    
    path('base/formularios/tipo-pessoa/', views_base_formularios.tipo_pessoa_lista, name='tipo_pessoa_lista'),
    path('base/formularios/status-emissoes/', views_base_formularios.lista_status_emissao, name='lista_status_emissao'),
    path('base/formularios/retorno-cliente-emissoes/', views_base_formularios.lista_retorno_emissao, name='lista_retorno_emissao'),

    # 10.1 Base Novo (Indicação de Seguridade) - card de Produção / Vendas
    path('producao/vendas/base-novo/', views_vendas.lista_base_novo, name='lista_base_novo'),
    # Emissão: mesma base, mas só com as vendas já fechadas (Central/Agência)
    path('producao/vendas/emissao/', views_vendas.vendas_emissao, name='vendas_emissao'),
    path('producao/vendas/base-emissao/', views_vendas.vendas_base_emissao, name='vendas_base_emissao'),
    path('producao/vendas/emissao/banseg/', views_vendas.salvar_banseg_emissao, name='salvar_banseg_emissao'),
    path('producao/vendas/emissao/acompanhamento/', views_vendas.salvar_acompanhamento_emissao, name='salvar_acompanhamento_emissao'),
    path('producao/vendas/emissao/anexo/<int:id>/', views_vendas.anexo_acompanhamento_emissao, name='anexo_acompanhamento_emissao'),
    path('producao/vendas/base-novo/gerar-protocolo/', views_vendas.gerar_protocolo_ligacao, name='gerar_protocolo_ligacao'),
    path('producao/vendas/buscar-cliente/', views_vendas.buscar_cliente_por_cpf, name='buscar_cliente_por_cpf'),
    path('producao/vendas/base-novo/agora/', views_vendas.agora_servidor_ligacao, name='agora_servidor_ligacao'),
    # Trava de atendimento ("em ligação") - marcar/encerrar e listar os ativos (polling)
    path('producao/vendas/atendimento/<int:id>/iniciar/', views_vendas.marcar_atendimento, name='marcar_atendimento'),
    path('producao/vendas/atendimento/<int:id>/encerrar/', views_vendas.encerrar_atendimento, name='encerrar_atendimento'),
    path('producao/vendas/atendimentos-ativos/', views_vendas.atendimentos_ativos, name='atendimentos_ativos'),
    # alex: Gestor indica o responsável pela demanda de um registro
    path('producao/vendas/responsavel-demanda/<int:id>/', views_vendas.definir_responsavel_demanda, name='definir_responsavel_demanda'),
    # alex: indicar o responsável para vários registros de uma vez (card Novo)
    path('producao/vendas/responsavel-demanda-massa/', views_vendas.definir_responsavel_massa, name='definir_responsavel_massa'),

    # 10.1.1 Base Renovação - mesma estrutura da Base Novo, tabela própria (IndicacaoRenovacao)
    path('producao/vendas/base-renovacao/gerar-protocolo/', views_vendas.gerar_protocolo_ligacao_renovacao, name='gerar_protocolo_ligacao_renovacao'),
    path('producao/vendas/atendimento-renovacao/<int:id>/iniciar/', views_vendas.marcar_atendimento_renovacao, name='marcar_atendimento_renovacao'),
    path('producao/vendas/atendimento-renovacao/<int:id>/encerrar/', views_vendas.encerrar_atendimento_renovacao, name='encerrar_atendimento_renovacao'),
    path('producao/vendas/atendimentos-ativos-renovacao/', views_vendas.atendimentos_ativos_renovacao, name='atendimentos_ativos_renovacao'),
    path('producao/vendas/responsavel-demanda-renovacao/<int:id>/', views_vendas.definir_responsavel_demanda_renovacao, name='definir_responsavel_demanda_renovacao'),
    path('producao/vendas/responsavel-demanda-massa-renovacao/', views_vendas.definir_responsavel_massa_renovacao, name='definir_responsavel_massa_renovacao'),

    # 10.1.2 Base Endosso - mesma estrutura da Base Novo, tabela própria (IndicacaoEndosso)
    path('producao/vendas/base-endosso/gerar-protocolo/', views_vendas.gerar_protocolo_ligacao_endosso, name='gerar_protocolo_ligacao_endosso'),
    path('producao/vendas/atendimento-endosso/<int:id>/iniciar/', views_vendas.marcar_atendimento_endosso, name='marcar_atendimento_endosso'),
    path('producao/vendas/atendimento-endosso/<int:id>/encerrar/', views_vendas.encerrar_atendimento_endosso, name='encerrar_atendimento_endosso'),
    path('producao/vendas/atendimentos-ativos-endosso/', views_vendas.atendimentos_ativos_endosso, name='atendimentos_ativos_endosso'),
    path('producao/vendas/responsavel-demanda-endosso/<int:id>/', views_vendas.definir_responsavel_demanda_endosso, name='definir_responsavel_demanda_endosso'),
    path('producao/vendas/responsavel-demanda-massa-endosso/', views_vendas.definir_responsavel_massa_endosso, name='definir_responsavel_massa_endosso'),


    # 10. Rotas para cada Card específico de vendas
    path('producao/vendas/endosso/', views_vendas.vendas_endosso, name='vendas_endosso'),
    path('producao/vendas/renovacao/', views_vendas.vendas_renovacao, name='vendas_renovacao'),

    # 10.2 Cards "Novo"/"Renovação"/"Endosso" (ainda em desenvolvimento, ligados aos poucos à respectiva "Base X")
    path('producao/vendas/novo-negocio/', views_vendas.vendas_novo_negocio, name='vendas_novo_negocio'),
    path('producao/vendas/nova-renovacao/', views_vendas.vendas_nova_renovacao, name='vendas_nova_renovacao'),
    path('producao/vendas/novo-endosso/', views_vendas.vendas_novo_endosso, name='vendas_novo_endosso'),
    
    path('producao/processamentos/', views.producao_processamentos, name='producao_processamentos'),
    path('producao/relatorios/', views.producao_relatorios, name='producao_relatorios'),
    path('producao/relatorios/vendas/', views.producao_relatorios_vendas, name='producao_relatorios_vendas'),

#                                               Henrique
    path('administracao/estagiarios/estagiarios', views.estagiarios, name='estagiarios'),
    path('administracao/estagiarios/lista_estagiarios', views.lista_estagiarios, name='lista_estagiarios'),
    path('administracao/estagiarios/ferias_estagiarios', views.ferias_estagiarios, name='ferias_estagiarios'),

    path('auditoria/', views.lista_auditoria, name='auditoria'),
    path('auditoria/exportacao/', views.registrar_auditoria, name='auditoria_exportacao'),

    path('producao/relatorios', views.producao_relatorios, name='producao_relatorios'),
    
    path('financeiro/processamentos', views.financeiro_processamentos, name='financeiro_processamentos'),
    path('financeiro/formularios', views.financeiro_formularios, name='financeiro_formularios'),
    path('financeiro/relatorios', views.financeiro_relatorios, name='financeiro_relatorios'),

    path('administracao/usuarios/', views_usuarios.listar_usuarios, name='listar_usuarios'),
    path('administracao/usuarios/novo/', views_usuarios.form_usuario, name='form_usuario_criar'),
    path('administracao/usuarios/editar/<int:id>/', views_usuarios.form_usuario, name='form_usuario_editar'),
    path('administracao/usuarios/excluir/', views_usuarios.excluir_usuarios, name='excluir_usuarios'),

    path('financeiro/processamentos/habitacional', views.financeiro_habitacional, name='financeiro_habitacional'),
    path('financeiro/processamentos/extrato-consorcio/', views_extrato_consorcio.importacao, name='extrato_consorcio_importacao'),
    path('financeiro/processamentos/extrato-consorcio/colunas/', views_extrato_consorcio.colunas, name='extrato_consorcio_colunas'),
    path('financeiro/processamentos/extrato-consorcio/importar/', views_extrato_consorcio.importar, name='extrato_consorcio_importar'),
    path('financeiro/formularios/extrato-consorcio/', views_extrato_consorcio.painel, name='extrato_consorcio_painel'),
    path('financeiro/formularios/extrato-consorcio/<slug:slug>/', views_extrato_consorcio.lista, name='extrato_consorcio_lista'),
    path('financeiro/formularios/extrato-consorcio/<slug:slug>/exportar/', views_extrato_consorcio.exportar, name='extrato_consorcio_exportar'),
    path('financeiro/habitacional/exportar-txt/', views.exportar_txt_habitacional, name='exportar_txt_habitacional'),
    path('financeiro/habitacional/processar/', views.processar_mensal_habitacional, name='processar_mensal_habitacional'),

    path('ping-online/', views_usuarios.ping_online, name='ping_online'),
    path('desconectar_usuarios/', views_usuarios.desconectar_usuarios, name='desconectar_usuarios'),
    path('favoritos/ordenar/', views_favoritos.ordenar_favoritos, name='ordenar_favoritos'),
    path('favoritos/alternar/', views_favoritos.alternar_favorito, name='alternar_favorito'),
    path('links/', views_links.links_index, name='links_index'),
    path('links/biblioteca/', views_links.links_biblioteca, name='links_biblioteca'),
    path('links/logo-arquivo/<path:nome>', views_links.links_logo_arquivo, name='links_logo_arquivo'),
    path('links/logo/<int:id>/', views_links.links_logo, name='links_logo'),
    path('links/<str:grupo>/', views_links.links_grupo, name='links_grupo'),
    path('links/<str:grupo>/salvar/', views_links.links_salvar, name='links_salvar'),
    path('links/<str:grupo>/<int:id>/excluir/', views_links.links_excluir, name='links_excluir'),
    path('usuario/resetar-senha/', views_usuarios.resetar_senha_usuario, name='resetar_senha_usuario'),

    # Banescap: mesmas telas do Consórcio (ver core/produtos_espelho.py)
    path('producao/processamentos/banescap/', views_consorcio.producao_consorcio_import, {'produto': 'banescap'}, name='producao_banescap_import'),
    path('producao/processamentos/banescap/colunas/', views_consorcio.consorcio_colunas, {'produto': 'banescap'}, name='banescap_colunas'),
    path('producao/processamentos/banescap/importar/', views_consorcio.consorcio_importar, {'produto': 'banescap'}, name='banescap_importar'),
    path('financeiro/processamentos/extrato-banescap/', views_extrato_consorcio.importacao, {'produto': 'banescap'}, name='extrato_banescap_importacao'),
    path('financeiro/processamentos/extrato-banescap/colunas/', views_extrato_consorcio.colunas, {'produto': 'banescap'}, name='extrato_banescap_colunas'),
    path('financeiro/processamentos/extrato-banescap/importar/', views_extrato_consorcio.importar, {'produto': 'banescap'}, name='extrato_banescap_importar'),
    path('financeiro/formularios/extrato-banescap/', views_extrato_consorcio.painel, {'produto': 'banescap'}, name='extrato_banescap_painel'),
    path('financeiro/formularios/extrato-banescap/<slug:slug>/', views_extrato_consorcio.lista, {'produto': 'banescap'}, name='extrato_banescap_lista'),
    path('financeiro/formularios/extrato-banescap/<slug:slug>/exportar/', views_extrato_consorcio.exportar, {'produto': 'banescap'}, name='extrato_banescap_exportar'),
]
