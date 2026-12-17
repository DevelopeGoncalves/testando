"""Fila de consulta de CNPJ (Base > Processamentos > Consulta CNPJ).

A planilha pode ter milhares de CNPJs e a API gratuita (BrasilAPI) limita as consultas. Por isso os
CNPJs ficam gravados no banco com status "Na fila" e um trabalhador em segundo plano consulta um
por vez, com pausa entre as consultas; quando a API pede para esperar (HTTP 429) ele espera cada vez
mais e continua, até processar tudo. Se o sistema for reiniciado, o que ficou na fila é retomado.

Rodar também como processo próprio (recomendado em servidor):  python manage.py consultar_cnpj_fila
"""
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, connection
from django.utils import timezone

from .consulta_cnpj import (ConsultaCnpjErro, ConsultaCnpjLimite, ConsultaCnpjNaoEncontrado,
                            consultar_dados_base)
from .models import ConsultaCnpj

PAUSA_ENTRE_CONSULTAS = getattr(settings, 'CONSULTA_CNPJ_PAUSA', 1.2)       # segundos
ESPERA_LIMITE_INICIAL = getattr(settings, 'CONSULTA_CNPJ_ESPERA_LIMITE', 30)  # segundos (dobra a cada 429)
ESPERA_LIMITE_MAXIMA = 900
MAX_TENTATIVAS = 5

_trava = threading.Lock()
_thread = None


def pendentes():
    return ConsultaCnpj.objects.filter(status=ConsultaCnpj.PENDENTE).count()


def worker_ativo():
    return bool(_thread and _thread.is_alive())


def garantir_worker():
    """Liga o trabalhador (nesta aplicação) se houver CNPJ na fila e ele ainda não estiver rodando."""
    global _thread
    with _trava:
        if worker_ativo():
            return False
        if not ConsultaCnpj.objects.filter(status__in=[ConsultaCnpj.PENDENTE, ConsultaCnpj.PROCESSANDO]).exists():
            return False
        _thread = threading.Thread(target=_laco, name='consulta-cnpj-fila', daemon=True)
        _thread.start()
        return True


def _liberar_travados():
    # "Consultando" há muito tempo = o sistema foi reiniciado no meio da consulta: volta para a fila.
    limite = timezone.now() - timedelta(minutes=5)
    ConsultaCnpj.objects.filter(status=ConsultaCnpj.PROCESSANDO, consultado_em__lt=limite).update(status=ConsultaCnpj.PENDENTE)
    ConsultaCnpj.objects.filter(status=ConsultaCnpj.PROCESSANDO, consultado_em__isnull=True).update(status=ConsultaCnpj.PENDENTE)


def _reservar():
    """Pega o próximo CNPJ da fila de forma atômica (dois trabalhadores nunca pegam o mesmo)."""
    while True:
        item_id = ConsultaCnpj.objects.filter(status=ConsultaCnpj.PENDENTE).order_by('tentativas', 'id').values_list('id', flat=True).first()
        if item_id is None:
            return None
        if ConsultaCnpj.objects.filter(id=item_id, status=ConsultaCnpj.PENDENTE).update(
                status=ConsultaCnpj.PROCESSANDO, consultado_em=timezone.now()):
            return ConsultaCnpj.objects.get(id=item_id)


def processar_um(item):
    """Consulta um CNPJ e grava o resultado. Devolve quantos segundos esperar antes da próxima (0 = nada)."""
    try:
        dados = consultar_dados_base(item.cnpj)
    except ConsultaCnpjLimite:
        item.status = ConsultaCnpj.PENDENTE            # volta para a fila; tenta de novo depois
        item.save(update_fields=['status'])
        return 'limite'
    except ConsultaCnpjNaoEncontrado:
        item.status, item.mensagem = ConsultaCnpj.NAO_ENCONTRADO, 'CNPJ não encontrado na Receita Federal.'
    except ConsultaCnpjErro as e:
        item.tentativas += 1
        if item.tentativas >= MAX_TENTATIVAS:
            item.status, item.mensagem = ConsultaCnpj.ERRO, str(e)[:200]
        else:
            item.status = ConsultaCnpj.PENDENTE
        item.save(update_fields=['status', 'mensagem', 'tentativas'])
        return 'erro'
    else:
        observacao = dados.pop('_observacao', '')
        for campo, valor in dados.items():
            setattr(item, campo, valor)
        item.status, item.mensagem = ConsultaCnpj.OK, observacao
        item.transferido_em = None   # dados novos: precisam ser enviados para Clientes de novo
    item.consultado_em = timezone.now()
    item.save()
    return 'ok'


def _laco(rodar_para_sempre=False):
    global _thread
    espera_limite = ESPERA_LIMITE_INICIAL
    try:
        _liberar_travados()
        while True:
            close_old_connections()
            item = _reservar()
            if item is None:
                if rodar_para_sempre:
                    time.sleep(10)
                    _liberar_travados()
                    continue
                with _trava:                       # confere de novo dentro da trava (evita perder item novo)
                    if not ConsultaCnpj.objects.filter(status=ConsultaCnpj.PENDENTE).exists():
                        _thread = None
                        return
                continue
            resultado = processar_um(item)
            if resultado == 'limite':
                time.sleep(espera_limite)
                espera_limite = min(espera_limite * 2, ESPERA_LIMITE_MAXIMA)
            elif resultado == 'erro':
                time.sleep(10 * max(1, item.tentativas))
            else:
                espera_limite = ESPERA_LIMITE_INICIAL
                time.sleep(PAUSA_ENTRE_CONSULTAS)
    finally:
        connection.close()


def rodar_para_sempre():
    """Usado pelo comando de terminal: processa a fila e fica esperando novos CNPJs."""
    _laco(rodar_para_sempre=True)
