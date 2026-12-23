import streamlit as st
import pdfplumber
import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
import re

st.set_page_config(page_title="Carteira BB Swing Trade", layout="centered")
st.title("📈 Carteira BB Investimentos")
st.caption("Controle de Swing Trade • Ações, FIIs e FI-Infras")

# Conexão com Google Sheets
@st.cache_resource
@st.cache_resource
@st.cache_resource
def conectar_sheets():
    credenciais = dict(st.secrets["gcp_service_account"])
    client = gspread.service_account_from_dict(credenciais)
    return client.open_by_key("https://docs.google.com/spreadsheets/d/1r3dDlYJvM5RQxa09mjWNU1Tmj6Su4YnYKVsTXZ0e7s8/edit?gid=0#gid=0").worksheet("Ordens")

sheet = conectar_sheets()

# Mapa básico para corrigir nomes do pregão BB Investimentos para Tickers
MAPA_TICKERS = {
    "BANCO DO BRASIL": "BBAS3",
    "BRADESCO": "BBDC3",
    "CEMIG": "CMIG4",
    "HEDGE BRASIL": "HGBS11",
    "JMBI": "JMBI11",
    "MOVIDA": "MOVI3",
    "PETROBRAS": "PETR4",
    "VALE": "VALE3",
    "ITAUUNIBANCO": "ITUB4"
}

def identificar_ticker(descricao):
    desc_upper = descricao.upper()
    # Procura ticker direto no texto (ex: BBAS3, HGBS11)
    match = re.search(r'\b([A-Z]{4}(?:3|4|5|6|11))\b', desc_upper)
    if match:
        return match.group(1)
    for nome, ticker in MAPA_TICKERS.items():
        if nome in desc_upper:
            return ticker
    return desc_upper.split()[0]

def classificar_ativo(ticker):
    if ticker.endswith("11"):
        return "FII / FI-Infra"
    return "Ação"

def extrair_nota_bb(arquivo_pdf):
    texto = ""
    with pdfplumber.open(arquivo_pdf) as pdf:
        for page in pdf.pages:
            texto += page.extract_text() + "\n"

    # Data do pregão
    data_match = re.search(r'Data pregão\s+(\d{2}/\d{2}/\d{4})', texto, re.IGNORECASE)
    if not data_match:
        data_match = re.search(r'(\d{2}/\d{2}/\d{4})', texto)
    data_pregao = data_match.group(1) if data_match else "01/01/2026"

    # Taxas operacionais (Liquidação + Emolumentos)
    taxas = 0.0
    for termo in [r'Taxa de liquidação\s+([\d.,]+)', r'Emolumentos\s+([\d.,]+)']:
        m = re.search(termo, texto, re.IGNORECASE)
        if m:
            taxas += float(m.group(1).replace('.', '').replace(',', '.'))

    # Linhas de negociação SINACOR
    ordens = []
    padrao_ordem = re.compile(r'1-BOVESPA\s+([CV])\s+(?:VISTA|FRACIONARIO)\s+(.+?)\s+(\d+)\s+([\d.,]+)\s+([\d.,]+)\s+[DC]')
    
    for match in padrao_ordem.finditer(texto):
        tipo = match.group(1)
        especificacao = match.group(2).strip()
        qtd = int(match.group(3))
        preco = float(match.group(4).replace('.', '').replace(',', '.'))
        total_op = float(match.group(5).replace('.', '').replace(',', '.'))
        ticker = identificar_ticker(especificacao)
        ordens.append({
            "Data": data_pregao,
            "Tipo": tipo,
            "Ticker": ticker,
            "Classe": classificar_ativo(ticker),
            "Quantidade": qtd,
            "Preco": preco,
            "Volume": total_op
        })

    # Rateio proporcional das taxas
    volume_total = sum(o["Volume"] for o in ordens)
    for o in ordens:
        o["Taxas"] = round(taxas * (o["Volume"] / volume_total), 2) if volume_total > 0 else 0.0

    return ordens

# Upload de Notas
with st.expander("📥 Importar Nota de Corretagem (PDF)", expanded=False):
    arquivos = st.file_uploader("Selecione um ou mais PDFs do BB Investimentos", type="pdf", accept_multiple_files=True)
    if arquivos and st.button("Processar e Salvar no Google Sheets"):
        novas_linhas = []
        for arq in arquivos:
            ops = extrair_nota_bb(arq)
            for op in ops:
                novas_linhas.append([op["Data"], op["Tipo"], op["Ticker"], op["Classe"], op["Quantidade"], op["Preco"], op["Taxas"]])
        
        if novas_linhas:
            # Adiciona cabeçalho se a planilha estiver vazia
            if not sheet.get_all_values():
                sheet.append_row(["Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"])
            for linha in novas_linhas:
                sheet.append_row(linha)
            st.success(f"{len(novas_linhas)} ordem(ns) importada(s) com sucesso!")
        else:
            st.warning("Nenhuma ordem identificada. Verifique se o PDF é uma nota padrão BB Investimentos.")

# Carregar histórico e calcular carteira Swing Trade
dados = sheet.get_all_records()

if dados:
    df = pd.DataFrame(dados)
    df["Data_dt"] = pd.to_datetime(df["Data"], format="%d/%m/%Y", errors="coerce")
    df = df.sort_values(by=["Data_dt"]).reset_index(drop=True)

    carteira = {}
    lucro_realizado = []

    for _, row in df.iterrows():
        t = row["Ticker"]
        tipo = row["Tipo"]
        qtd = int(row["Quantidade"])
        preco = float(row["Preco"])
        taxas = float(row["Taxas"])

        if t not in carteira:
            carteira[t] = {"Classe": row["Classe"], "Qtd": 0, "Custo_Total": 0.0, "PM": 0.0}

        if tipo == "C":
            custo_compra = (qtd * preco) + taxas
            carteira[t]["Custo_Total"] += custo_compra
            carteira[t]["Qtd"] += qtd
            carteira[t]["PM"] = carteira[t]["Custo_Total"] / carteira[t]["Qtd"]
        elif tipo == "V":
            valor_venda_liq = (qtd * preco) - taxas
            custo_baixa = qtd * carteira[t]["PM"]
            resultado = valor_venda_liq - custo_baixa
            lucro_realizado.append({"Data": row["Data"], "Ticker": t, "Classe": row["Classe"], "Qtd": qtd, "Resultado": round(resultado, 2)})
            
            carteira[t]["Qtd"] -= qtd
            carteira[t]["Custo_Total"] = carteira[t]["Qtd"] * carteira[t]["PM"]
            if carteira[t]["Qtd"] <= 0:
                carteira[t]["Qtd"] = 0
                carteira[t]["Custo_Total"] = 0.0
                carteira[t]["PM"] = 0.0

    # Exibição Mobile-Friendly
    resumo = []
    for t, info in carteira.items():
        if info["Qtd"] > 0:
            resumo.append({
                "Ativo": t,
                "Classe": info["Classe"],
                "Qtd": info["Qtd"],
                "Preço Médio": f"R$ {info['PM']:.2f}",
                "Total Investido": f"R$ {info['Custo_Total']:.2f}"
            })

    st.subheader("📊 Posição Atual")
    if resumo:
        st.dataframe(pd.DataFrame(resumo), use_container_width=True, hide_index=True)
    else:
        st.info("Nenhuma posição em aberto no momento.")

    if lucro_realizado:
        st.subheader("💰 Resultado em Vendas (Swing Trade)")
        st.dataframe(pd.DataFrame(lucro_realizado), use_container_width=True, hide_index=True)
else:
    st.info("Sua planilha está vazia. Abra a aba acima para importar sua primeira nota de corretagem.")

