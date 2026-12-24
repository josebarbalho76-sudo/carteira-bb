import streamlit as st
import pdfplumber
import pandas as pd
import gspread
import yfinance as yf
import re
from collections import Counter

st.set_page_config(page_title="Carteira BB Swing Trade", layout="centered")

# 1. BLOQUEIO DE ACESSO PRIVADO (SENHA)
if "autenticado" not in st.session_state:
    st.session_state["autenticado"] = False

if not st.session_state["autenticado"]:
    st.title("🔒 Carteira BB Investimentos")
    senha_digitada = st.text_input("Digite sua senha de acesso:", type="password")
    senha_correta = st.secrets.get("SENHA_APP", "1234")
    if st.button("Entrar"):
        if senha_digitada == senha_correta:
            st.session_state["autenticado"] = True
            st.rerun()
        else:
            st.error("Senha incorreta.")
    st.stop()

st.title("📈 Carteira BB Investimentos")
st.caption("Controle de Swing Trade • Ações, FIIs e FI-Infras")

# 2. CONEXÃO COM GOOGLE SHEETS
@st.cache_resource
def conectar_sheets():
    credenciais = dict(st.secrets["gcp_service_account"])
    client = gspread.service_account_from_dict(credenciais)
    return client.open_by_key("1r3dDlYJvM5RQxa09mjWNU1Tmj6Su4YnYKVsTXZ0e7s8").worksheet("Ordens")

sheet = conectar_sheets()

MAPA_TICKERS = {
    "BANCO DO BRASIL": "BBAS3",
    "BRADESCO": "BBDC3",
    "CEMIG": "CMIG4",
    "HEDGE BRASIL": "HGBS11",
    "JMBI": "JMBI11",
    "MOVIDA": "MOVI3",
    "PETROBRAS": "PETR4",
    "VALE": "VALE3",
    "ITAUUNIBANCO": "ITUB4",
    "IFRI": "IFRI11",
    "DIVS": "DIVS11"
}

def identificar_ticker(descricao):
    desc_upper = descricao.upper()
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

def limpar_numero(valor):
    texto = str(valor).strip().replace("R$", "").replace(" ", "")
    if "," in texto and "." in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return 0.0

def formatar_br(numero):
    return f"{numero:.2f}".replace(".", ",")

# 3. BUSCA DE COTAÇÃO ATUAL NA B3 (CACHE DE 5 MINUTOS)
@st.cache_data(ttl=300, show_spinner=False)
def buscar_cotacao_b3(ticker):
    symbol = f"{ticker.strip().upper()}.SA"
    try:
        ativo = yf.Ticker(symbol)
        preco = ativo.fast_info.get("last_price")
        if preco and preco > 0:
            return float(preco)
        hist = ativo.history(period="5d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except Exception:
        pass
    return None

def extrair_nota_bb(arquivo_pdf):
    texto = ""
    with pdfplumber.open(arquivo_pdf) as pdf:
        for page in pdf.pages:
            texto += (page.extract_text() or "") + "\n"

    ordens = []

    if "Detalhamento Ordem" in texto:
        ativo_m = re.search(r'Ativo:\s*([A-Z0-9]+)', texto)
        op_m = re.search(r'Operação:\s*(Compra|Venda)', texto, re.IGNORECASE)
        data_m = re.search(r'Data ordem:\s*(\d{2})\.(\d{2})\.(\d{4})', texto)
        qtd_m = re.search(r'Qtd negociada:\s*(\d+)', texto)
        preco_m = re.search(r'Preço\s+([\d.,]+)', texto)
        taxa_m = re.search(r'Valor\s+([\d.,]+)', texto)

        if ativo_m and op_m and qtd_m and preco_m and int(qtd_m.group(1)) > 0:
            ticker = ativo_m.group(1).strip().upper()
            tipo = "C" if op_m.group(1).lower() == "compra" else "V"
            data_pregao = f"{data_m.group(1)}/{data_m.group(2)}/{data_m.group(3)}" if data_m else "01/01/2026"
            qtd = int(qtd_m.group(1))
            preco = float(preco_m.group(1).replace('.', '').replace(',', '.'))
            taxa = float(taxa_m.group(1).replace('.', '').replace(',', '.')) if taxa_m else 0.0

            ordens.append({
                "Data": data_pregao,
                "Tipo": tipo,
                "Ticker": ticker,
                "Classe": classificar_ativo(ticker),
                "Quantidade": qtd,
                "Preco": preco,
                "Taxas": taxa
            })
        return ordens

    data_match = re.search(r'Data pregão\s+(\d{2}/\d{2}/\d{4})', texto, re.IGNORECASE)
    if not data_match:
        data_match = re.search(r'(\d{2}/\d{2}/\d{4})', texto)
    data_pregao = data_match.group(1) if data_match else "01/01/2026"

    taxas = 0.0
    for termo in [r'Taxa de liquidação\s+([\d.,]+)', r'Emolumentos\s+([\d.,]+)']:
        m = re.search(termo, texto, re.IGNORECASE)
        if m:
            taxas += float(m.group(1).replace('.', '').replace(',', '.'))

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

    volume_total = sum(o["Volume"] for o in ordens)
    for o in ordens:
        o["Taxas"] = round(taxas * (o["Volume"] / volume_total), 2) if volume_total > 0 else 0.0

    return ordens

# 4. UPLOAD DE NOTAS OU DETALHAMENTO DE ORDENS
with st.expander("📥 Importar Nota de Corretagem ou Ordem (PDF)", expanded=False):
    arquivos = st.file_uploader("Selecione um ou mais PDFs do BB Investimentos", type="pdf", accept_multiple_files=True)
    if arquivos and st.button("Processar e Salvar no Google Sheets"):
        existentes = sheet.get_all_values(value_render_option="FORMATTED_VALUE")
        if not existentes:
            sheet.append_row(["Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"])
            existentes = [["Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"]]

        contagem_existente = Counter(
            (r[0].strip(), r[1].strip(), r[2].strip(), str(r[4]).strip(), str(r[5]).strip(), str(r[6]).strip())
            for r in existentes[1:] if len(r) >= 7
        )

        novas_linhas = []
        ignoradas = 0
        contagem_lote = Counter()

        for arq in arquivos:
            ops = extrair_nota_bb(arq)
            for op in ops:
                chave = (
                    op["Data"].strip(),
                    op["Tipo"].strip(),
                    op["Ticker"].strip(),
                    str(op["Quantidade"]).strip(),
                    formatar_br(op["Preco"]),
                    formatar_br(op["Taxas"])
                )
                contagem_lote[chave] += 1
                if contagem_lote[chave] > contagem_existente[chave]:
                    novas_linhas.append([
                        op["Data"],
                        op["Tipo"],
                        op["Ticker"],
                        op["Classe"],
                        op["Quantidade"],
                        formatar_br(op["Preco"]),
                        formatar_br(op["Taxas"])
                    ])
                else:
                    ignoradas += 1
        
        if novas_linhas:
            sheet.append_rows(novas_linhas, value_input_option="USER_ENTERED")
            st.success(f"{len(novas_linhas)} ordem(ns) nova(s) importada(s) com sucesso!")
            if ignoradas > 0:
                st.info(f"{ignoradas} ordem(ns) repetida(s) foram ignoradas automaticamente.")
            st.rerun()
        elif ignoradas > 0:
            st.warning("Todas as ordens deste PDF já estavam cadastradas na planilha!")
        else:
            st.warning("Nenhuma ordem identificada. Verifique se o PDF é uma nota padrão ou detalhamento de ordem do BB.")

# 5. CARREGAR HISTÓRICO E CALCULAR CARTEIRA + COTAÇÕES
linhas_brutas = sheet.get_all_values(value_render_option="FORMATTED_VALUE")
dados = [dict(zip(linhas_brutas[0], linha)) for linha in linhas_brutas[1:]] if len(linhas_brutas) > 1 else []

if dados:
    df = pd.DataFrame(dados)
    df.columns = df.columns.str.strip()

    colunas_esperadas = {"Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"}
    if not colunas_esperadas.issubset(set(df.columns)):
        st.error(f"Cabeçalho incorreto na aba 'Ordens' do Google Sheets. Encontrado: {list(df.columns)}. Esperado: {list(colunas_esperadas)}")
        st.stop()

    df["Data_dt"] = pd.to_datetime(df["Data"], format="%d/%m/%Y", errors="coerce")
    df = df.sort_values(by=["Data_dt"]).reset_index(drop=True)

    carteira = {}
    lucro_realizado = []

    for _, row in df.iterrows():
        t = str(row["Ticker"]).strip()
        tipo = str(row["Tipo"]).strip()
        qtd = int(limpar_numero(row["Quantidade"]))
        preco = limpar_numero(row["Preco"])
        taxas = limpar_numero(row["Taxas"])

        if t not in carteira:
            carteira[t] = {"Classe": row["Classe"], "Qtd": 0, "Custo_Total": 0.0, "PM": 0.0}

        if tipo == "C":
            custo_compra = (qtd * preco) + taxas
            carteira[t]["Custo_Total"] += custo_compra
            carteira[t]["Qtd"] += qtd
            carteira[t]["PM"] = carteira[t]["Custo_Total"] / carteira[t]["Qtd"]
        elif tipo == "V":
            valor_venda_liq = (qtd * preco) - taxas
            custo_baixa = qtd * carteira[t]["PM"] if carteira[t]["PM"] > 0 else 0.0
            resultado = valor_venda_liq - custo_baixa
            lucro_realizado.append({"Data": row["Data"], "Ticker": t, "Classe": row["Classe"], "Qtd": qtd, "Resultado": round(resultado, 2)})
            
            carteira[t]["Qtd"] -= qtd
            carteira[t]["Custo_Total"] = carteira[t]["Qtd"] * carteira[t]["PM"]
            if carteira[t]["Qtd"] <= 0:
                carteira[t]["Qtd"] = 0
                carteira[t]["Custo_Total"] = 0.0
                carteira[t]["PM"] = 0.0

    col_titulo, col_btn = st.columns([3, 1])
    with col_titulo:
        st.subheader("📊 Posição Atual")
    with col_btn:
        if st.button("🔄 Atualizar"):
            buscar_cotacao_b3.clear()
            st.rerun()

    resumo = []
    total_investido_geral = 0.0
    patrimonio_atual_geral = 0.0

    with st.spinner("Buscando cotações da B3..."):
        for t, info in carteira.items():
            if info["Qtd"] > 0:
                cotacao = buscar_cotacao_b3(t)
                custo = info["Custo_Total"]
                total_investido_geral += custo

                if cotacao is not None:
                    saldo_atual = info["Qtd"] * cotacao
                    lucro_aberto = saldo_atual - custo
                    pct_aberto = (lucro_aberto / custo) * 100 if custo > 0 else 0.0
                    patrimonio_atual_geral += saldo_atual

                    cotacao_str = f"R$ {cotacao:.2f}"
                    saldo_str = f"R$ {saldo_atual:.2f}"
                    sinal = "+" if lucro_aberto >= 0 else ""
                    lucro_str = f"{sinal}R$ {lucro_aberto:.2f} ({sinal}{pct_aberto:.2f}%)"
                else:
                    patrimonio_atual_geral += custo
                    cotacao_str = "N/D"
                    saldo_str = f"R$ {custo:.2f}"
                    lucro_str = "Sem cotação"

                resumo.append({
                    "Ativo": t,
                    "Qtd": info["Qtd"],
                    "Preço Médio": f"R$ {info['PM']:.2f}",
                    "Cotação Atual": cotacao_str,
                    "Investido": f"R$ {custo:.2f}",
                    "Saldo Atual": saldo_str,
                    "Lucro / Prejuízo": lucro_str
                })

    if resumo:
        lucro_geral = patrimonio_atual_geral - total_investido_geral
        pct_geral = (lucro_geral / total_investido_geral) * 100 if total_investido_geral > 0 else 0.0

        m1, m2, m3 = st.columns(3)
        m1.metric("Total Investido", f"R$ {total_investido_geral:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        m2.metric("Patrimônio Atual", f"R$ {patrimonio_atual_geral:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        m3.metric(
            "Lucro/Prejuízo Aberto",
            f"R$ {lucro_geral:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."),
            f"{pct_geral:+.2f}%"
        )

        st.dataframe(pd.DataFrame(resumo), width="stretch", hide_index=True)
    else:
        st.info("Nenhuma posição em aberto no momento.")

    if lucro_realizado:
        st.subheader("💰 Resultado em Vendas (Swing Trade)")
        st.dataframe(pd.DataFrame(lucro_realizado), width="stretch", hide_index=True)
else:
    st.info("Sua planilha está vazia. Abra a aba acima para importar sua primeira nota de corretagem.")
