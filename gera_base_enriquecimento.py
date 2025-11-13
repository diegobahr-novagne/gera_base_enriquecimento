import pandas as pd
from sqlalchemy import create_engine, text, select, Table, Column, MetaData, String, Date
import glob
import os
import traceback

# --- 1. CONFIGURAÇÕES GERAIS ---
CAMINHO_ENTRADA = "G:\\Drives compartilhados\\Control Desk\\Enriquecimentos\\ENTRADA"
CAMINHO_SAIDA = "G:\\Drives compartilhados\\Control Desk\\Enriquecimentos\\SAIDA"

# Credenciais
DB_USER = "controlphp"
DB_PASS = "crpwd1qaz!"
DB_HOST = "db-control.novagne.com.br"
DB_NAME = "controldesk"
DB_PORT = "3306"

# Nomes da tabela e colunas
NOME_TABELA = 'enriquecimentos'
COLUNA_CPF_DB = 'cpf'
COLUNA_ORIGEM_DB = 'origem'
COLUNA_DATA_DB = 'data'

# Prefixo dos arquivos de saída
PREFIXOS_SAIDA = ['INTOUCH', 'AFINDER', 'LEMIT', 'PH3']

# --- DEFINIÇÃO DA ESTRUTURA DA TABELA PARA O SQLAlchemy ---
metadata = MetaData()
tabela_enriquecimento = Table(NOME_TABELA, metadata,
    Column(COLUNA_CPF_DB, String(14)),
    Column(COLUNA_ORIGEM_DB, String(50)),
    Column(COLUNA_DATA_DB, Date)
)

# --- 2. LÓGICA DE ROTEAMENTO (REGRAS DE NEGÓCIO) ---
def definir_prefixos_para_cpf(origens_encontradas: set):
    if not origens_encontradas:
        return PREFIXOS_SAIDA
    todos_os_destinos = set(PREFIXOS_SAIDA)
    destinos_finais = todos_os_destinos.difference(origens_encontradas)
    return list(destinos_finais)

# --- 3. EXECUÇÃO DO PROCESSO ---

def processar_arquivo_enriquecimento(arquivo_entrada, connection, tabela_db):
    print("-" * 50)
    print(f"🚀 Iniciando processamento para o arquivo: {os.path.basename(arquivo_entrada)}")
    
    contadores_alocacao = {prefixo: 0 for prefixo in PREFIXOS_SAIDA}
    contadores_origem_db = {prefixo: 0 for prefixo in PREFIXOS_SAIDA}
    nao_encontrados_count = 0
    total_unicos_neste_arquivo = 0

    try:
        # Lógica para capturar o sufixo completo do arquivo
        nome_base_sem_ext = os.path.splitext(os.path.basename(arquivo_entrada))[0]
        partes = nome_base_sem_ext.split('_')
        codigo_carteira = partes[1]
        data_arquivo = partes[2]
        # Pega todas as partes restantes do nome do arquivo e as une com '_'
        sufixo_dinamico = '_'.join(partes[3:]) if len(partes) > 3 else ''
        
        print(f"Carteira: {codigo_carteira} | Data: {data_arquivo} | Sufixo: {sufixo_dinamico if sufixo_dinamico else 'N/A'}")

    except IndexError:
        print(f"⚠️ ATENÇÃO: O arquivo '{arquivo_entrada}' não segue o padrão 'NOME_CARTEIRA_DATA_...'. Pulando...")
        # --- ALTERADO: Retorna False para indicar falha ---
        return contadores_alocacao, contadores_origem_db, nao_encontrados_count, total_unicos_neste_arquivo, False

    try:
        df_cpfs_entrada = pd.read_csv(arquivo_entrada, header=None, names=['cpf'])
        df_cpfs_entrada['cpf'] = pd.to_numeric(df_cpfs_entrada['cpf'], errors='coerce')
        df_cpfs_entrada.dropna(subset=['cpf'], inplace=True)
        df_cpfs_entrada['cpf'] = df_cpfs_entrada['cpf'].astype('int64').astype(str)
        
        tamanho_antes = len(df_cpfs_entrada)
        df_cpfs_entrada.drop_duplicates(subset=['cpf'], inplace=True)
        tamanho_depois = len(df_cpfs_entrada)
        if tamanho_antes > tamanho_depois:
            print(f"Removidos {tamanho_antes - tamanho_depois} CPFs duplicados.")

        lista_cpfs_total = df_cpfs_entrada['cpf'].tolist()
        total_unicos_neste_arquivo = len(lista_cpfs_total)

        if not lista_cpfs_total:
            print("⚠️ Arquivo lido, mas nenhum CPF válido encontrado. Pulando arquivo.")
            # --- ALTERADO: Retorna False para indicar falha ---
            return contadores_alocacao, contadores_origem_db, nao_encontrados_count, total_unicos_neste_arquivo, False
        print(f"Arquivo lido e limpo com sucesso. {total_unicos_neste_arquivo} CPFs únicos carregados.")

        tamanho_lote = 10000
        lotes_de_cpfs = [lista_cpfs_total[i:i + tamanho_lote] for i in range(0, len(lista_cpfs_total), tamanho_lote)]
        print(f"Lista de CPFs dividida em {len(lotes_de_cpfs)} lote(s) para consulta.")

        origens_por_cpf = {}
        for i, lote in enumerate(lotes_de_cpfs):
            print(f"--- Consultando Lote {i+1}/{len(lotes_de_cpfs)} no banco de dados ---")
            if not lote: continue
            
            cpfs_formatados = [cpf.zfill(14) for cpf in lote]

            query = select(
                tabela_db.c[COLUNA_CPF_DB],
                tabela_db.c[COLUNA_ORIGEM_DB]
            ).where(
                tabela_db.c[COLUNA_CPF_DB].in_(cpfs_formatados),
                tabela_db.c[COLUNA_DATA_DB] >= text("DATE_SUB(CURDATE(), INTERVAL 180 DAY)")
            )
            
            resultado_db = connection.execute(query).fetchall()

            for cpf_db, origem_db in resultado_db:
                if cpf_db not in origens_por_cpf:
                    origens_por_cpf[cpf_db] = set()
                origens_por_cpf[cpf_db].add(origem_db)
        
        print("\nTodas as consultas ao banco foram finalizadas.")
        
        print("Aplicando regras de negócio e alocando CPFs...")
        dados_saida = {prefixo: [] for prefixo in PREFIXOS_SAIDA}
        for cpf_original in lista_cpfs_total:
            cpf_formatado = cpf_original.zfill(14)
            origens_encontradas = origens_por_cpf.get(cpf_formatado, set())
            if not origens_encontradas:
                nao_encontrados_count += 1
            prefixos_destino_cpf = definir_prefixos_para_cpf(origens_encontradas)
            for prefixo in prefixos_destino_cpf:
                dados_saida[prefixo].append(cpf_original)

        for cpf_db, origens_do_cpf in origens_por_cpf.items():
            for origem in origens_do_cpf:
                if origem in contadores_origem_db:
                    contadores_origem_db[origem] += 1

    except Exception as e:
        print(f"❌ Erro inesperado durante o processamento do arquivo '{arquivo_entrada}': {e}")
        traceback.print_exc()
        # --- ALTERADO: Retorna False para indicar falha ---
        return contadores_alocacao, contadores_origem_db, nao_encontrados_count, total_unicos_neste_arquivo, False
    
    os.makedirs(CAMINHO_SAIDA, exist_ok=True)
    for prefixo, lista_de_cpfs in dados_saida.items():
        quantidade = len(lista_de_cpfs)
        contadores_alocacao[prefixo] = quantidade
        if quantidade > 0:
            pasta_destino_prefixo = os.path.join(CAMINHO_SAIDA, prefixo)
            os.makedirs(pasta_destino_prefixo, exist_ok=True)
            
            # Construção do nome do arquivo para usar o sufixo dinâmico completo
            if sufixo_dinamico:
                nome_arquivo = f"{prefixo}_{codigo_carteira}_{data_arquivo}_{sufixo_dinamico}.csv"
            else:
                nome_arquivo = f"{prefixo}_{codigo_carteira}_{data_arquivo}.csv"

            caminho_completo_saida = os.path.join(pasta_destino_prefixo, nome_arquivo)
            print(f"Salvando {quantidade} CPFs em '{caminho_completo_saida}'...")
            
            cpfs_saida_formatados = [cpf.zfill(14) for cpf in lista_de_cpfs]
            df_saida = pd.DataFrame({'cpf': cpfs_saida_formatados})
            
            df_saida.to_csv(caminho_completo_saida, index=False)
            
    print(f"✅ Processamento do arquivo '{os.path.basename(arquivo_entrada)}' concluído.")
    # --- ALTERADO: Retorna True para indicar sucesso ---
    return contadores_alocacao, contadores_origem_db, nao_encontrados_count, total_unicos_neste_arquivo, True


def main():
    padrao_busca = os.path.join(CAMINHO_ENTRADA, 'enriquecimento_*.csv')
    arquivos_para_processar = glob.glob(padrao_busca)

    if not arquivos_para_processar:
        print(f"Nenhum arquivo no formato 'enriquecimento_*.csv' encontrado no caminho: {CAMINHO_ENTRADA}")
        return

    print(f"Encontrados {len(arquivos_para_processar)} arquivos para processar.")
    
    contadores_alocacao_totais = {prefixo: 0 for prefixo in PREFIXOS_SAIDA}
    contadores_origem_db_totais = {prefixo: 0 for prefixo in PREFIXOS_SAIDA}
    total_nao_encontrados = 0
    total_cpfs_unicos_geral = 0

    try:
        string_conexao = f"mysql+mysqlconnector://{DB_USER}:{DB_PASS}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
        engine = create_engine(string_conexao)
        connection = engine.connect()
        print("\nConexão com o banco de dados MySQL bem-sucedida. ✅")
    except Exception as e:
        print(f"❌ Erro fatal ao conectar ao banco de dados: {e}")
        return

    for arquivo in arquivos_para_processar:
        # --- ALTERADO: Captura o status de sucesso retornado pela função ---
        cont_aloc, cont_origem, cont_nao_enc, cont_unicos, sucesso = processar_arquivo_enriquecimento(arquivo, connection, tabela_enriquecimento)
        
        # --- ALTERADO: Só executa a lógica de agregação e exclusão se o processamento foi bem-sucedido ---
        if sucesso:
            for prefixo in PREFIXOS_SAIDA:
                contadores_alocacao_totais[prefixo] += cont_aloc[prefixo]
                contadores_origem_db_totais[prefixo] += cont_origem[prefixo]
            total_nao_encontrados += cont_nao_enc
            total_cpfs_unicos_geral += cont_unicos

            # --- ALTERADO: Tenta excluir o arquivo após o sucesso ---
            try:
                os.remove(arquivo)
                print(f"🗑️ Arquivo de entrada '{os.path.basename(arquivo)}' excluído com sucesso.")
            except OSError as e:
                print(f"⚠️ ATENÇÃO: Erro ao excluir o arquivo '{os.path.basename(arquivo)}': {e}")
        else:
            print(f"❌ O processamento do arquivo '{os.path.basename(arquivo)}' falhou. O arquivo não será excluído.")


    connection.close()
    
    print("\n" + "="*50)
    print("📊 RESUMO FINAL DO ENRIQUECIMENTO")
    print("="*50)
    
    print(f"Total de CPFs distintos processados: {total_cpfs_unicos_geral}")
    print("-" * 50)

    print("\n--- CPF's já enriquecidos ---")
    for prefixo, contagem in contadores_origem_db_totais.items():
        print(f"-- '{prefixo}': {contagem}")
    print(f"Sem Consulta: {total_nao_encontrados}")
    print("\n--- CPF's para enriquecer ---")
    for prefixo, contagem in contadores_alocacao_totais.items():
        print(f"📁-- '{prefixo}': {contagem}")
    print("="*50)
    print("\nTodos os arquivos foram processados. Trabalho concluído!")


if __name__ == "__main__":
    main()