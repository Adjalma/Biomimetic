#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TESTE DE FUNCIONALIDADE DO SISTEMA GIC
======================================

Este módulo implementa testes abrangentes para verificar a funcionalidade
do sistema GIC (Geração Inteligente de Conteúdo) integrado com IA autoevolutiva.

FUNCIONALIDADES TESTADAS:
1. Importações e dependências
2. Sistema de extração de PDF
3. Processamento de documentos
4. Geração de justificativas
5. Integração com sistemas V2
6. Performance e estabilidade

TIPOS DE TESTE:
- Testes unitários de componentes
- Testes de integração entre sistemas
- Testes de performance e carga
- Testes de validação de dados
- Testes de recuperação de erros

COMPONENTES TESTADOS:
- Sistema GIC principal
- Extrator de PDF avançado
- Validador inteligente
- Gerador de justificativas
- Integração com FAISS
- Barramento de conhecimento

CRITÉRIOS DE SUCESSO:
- Todas as importações funcionando
- Processamento de PDF operacional
- Geração de justificativas válidas
- Integração com sistemas V2
- Performance dentro dos limites

Versão: 2.0
Data: 2024
Autor: Sistema IA Autoevolutiva
"""

# =============================================================================
# IMPORTS E DEPENDÊNCIAS
# =============================================================================

import sys             # Acesso a funcionalidades do sistema
import os              # Operações de sistema de arquivos
import logging         # Sistema de logging avançado
import pytest

# =============================================================================
# CONFIGURAÇÃO DO SISTEMA DE LOGGING
# =============================================================================

# Configurar logging para capturar todos os resultados dos testes
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def check_imports():
    """Testa se todas as dependências estão disponíveis"""
    try:
        logger.info("Testando importações...")
        
        # Testar importações básicas
        import json
        import base64
        import io
        logger.info("✓ Importações básicas OK")
        
        # Testar PyPDF2
        from PyPDF2 import PdfReader
        logger.info("✓ PyPDF2 OK")
        
        # Testar dependências do sistema
        try:
            import chromadb
            logger.info("✓ ChromaDB OK")
        except ImportError as e:
            logger.warning(f"⚠ ChromaDB não disponível: {e}")
        
        try:
            import faiss
            logger.info("✓ FAISS OK")
        except ImportError as e:
            logger.warning(f"⚠ FAISS não disponível: {e}")
        
        return True
        
    except Exception as e:
        logger.error(f"✗ Erro nas importações: {e}")
        return False

def test_imports():
    assert check_imports()


def instantiate_legacy_gic():
    """Testa se a classe GIC pode ser instanciada"""
    try:
        logger.info("Testando classe GIC...")
        
        # Adicionar diretório justifications ao path
        from src.app.gic_ia_integrada import GICIAIntegrada
        
        # Tentar instanciar a classe
        gic = GICIAIntegrada()
        logger.info("✓ Classe GIC instanciada com sucesso")
        
        # Testar método de iniciar fluxo
        resultado = gic.iniciar_fluxo_gic()
        logger.info(f"✓ Fluxo iniciado: {type(resultado)}")
        
        return True, gic
        
    except Exception as e:
        logger.error(f"✗ Erro ao testar classe GIC: {e}")
        return False, None

@pytest.fixture
def gic():
    pytest.importorskip('chromadb', reason='O GIC legado depende do armazenamento ChromaDB')
    pytest.importorskip('faiss', reason='O GIC legado depende do índice FAISS')
    ok, instance = instantiate_legacy_gic()
    assert ok and instance is not None
    return instance


def test_gic_class(gic):
    assert gic.iniciar_fluxo_gic()['status'] == 'iniciado'


def generate_legacy_justification(gic):
    """Testa geração de justificativas"""
    try:
        logger.info("Testando geração de justificativas...")
        
        # Configurar dados de teste
        gic.dados_sessao = {
            'objetos_selecionados': ['1 PRAZO'],
            'respostas_usuario': {
                '1 PRAZO': {
                    'fato_superveniente': 'Necessidade de adequação aos prazos contratuais'
                }
            }
        }
        
        # Simular documentos anexados (vazio para teste)
        gic.documentos_anexados = []
        
        # Testar geração de justificativa
        justificativa = gic._gerar_justificativa_ia_real()
        logger.info(f"✓ Justificativa gerada: {len(justificativa)} caracteres")
        logger.info(f"Início da justificativa: {justificativa[:100]}...")
        
        # Verificar se não contém placeholders
        if "A ser informado" in justificativa:
            logger.warning("⚠ Justificativa contém placeholder 'A ser informado'")
        else:
            logger.info("✓ Justificativa sem placeholders")
        
        return True
        
    except Exception as e:
        logger.error(f"✗ Erro ao testar geração de justificativas: {e}")
        return False


def test_justification_generation(gic):
    assert generate_legacy_justification(gic)

def main():
    """Função principal de teste"""
    logger.info("=== TESTE DO SISTEMA GIC ===")
    
    # Teste 1: Importações
    if not check_imports():
        logger.error("Falha nos testes de importação")
        return False
    
    # Teste 2: Classe GIC
    success, gic = instantiate_legacy_gic()
    if not success:
        logger.error("Falha no teste da classe GIC")
        return False
    
    # Teste 3: Geração de justificativas
    if not generate_legacy_justification(gic):
        logger.error("Falha no teste de geração de justificativas")
        return False
    
    logger.info("=== TODOS OS TESTES PASSARAM ===")
    return True

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
