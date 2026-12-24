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
    if ticker.endswith(("32", "33", "34", "35")):
        return "BDR"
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

import math

# 3. BUSCA DE COTAÇÃO ATUAL NA B3 (CACHE DE 5 MINUTOS)
@st.cache_data(ttl=300, show_spinner=False)
def buscar_cotacao_b3(ticker):
    symbol = f"{ticker.strip().upper()}.SA"
    try:
        ativo = yf.Ticker(symbol)
        # 1ª tentativa: fast_info
        preco = ativo.fast_info.get("last_price")
        if preco is not None and not math.isnan(float(preco)) and float(preco) > 0:
            return float(preco)

        # 2ª tentativa: histórico de 5 dias (removendo linhas com NaN)
        hist = ativo.history(period="5d")["Close"].dropna()
        if not hist.empty:
            ultimo = float(hist.iloc[-1])
            if not math.isnan(ultimo) and ultimo > 0:
                return ultimo
    except Exception:
        pass
    return None


def extrair_nota_bb(arquivo_pdf):
    texto = ""
    with pdfplumber.open(arquivo_pdf) as pdf:
        for page in pdf.pages:
            texto += (page.extract_text() or "") + "\n"

    # 1. RELATÓRIO ANUAL CONSOLIDADO DA B3 (POSIÇÃO EM 31/12)
    if "Relatório anual consolidado" in texto and "Posição" in texto:
        texto_posicao = texto.split("Proventos recebidos")[0]
        ano_m = re.search(r'Data:\s*(\d{4})', texto_posicao)
        data_pos = f"31/12/{ano_m.group(1)}" if ano_m else "31/12/2025"

        # Remove cabeçalhos/rodapés repetidos das páginas para não atrapalhar os blocos
        texto_limpo = re.sub(r'As informações disponíveis.*?\d+/10', '', texto_posicao, flags=re.DOTALL)
        texto_limpo = re.sub(r'Relatório anual consolidado.*?(?:Atualizado|atualizado)', '', texto_limpo, flags=re.DOTALL)

        # Divide o texto exatamente onde começa cada ativo (ex: AURE3 -, BTLG11 -, DISB34 -)
        partes = re.split(r'(?=\b[A-Z]{4}\d{1,2}\s*-)', texto_limpo)

        consolidado = {}
        for bloco in partes:
            ticker_m = re.match(r'^\s*([A-Z]{4}\d{1,2})\s*-', bloco)
            if not ticker_m:
                continue
            ticker = ticker_m.group(1).upper()

            # Captura todos os valores monetários do bloco (o 1º é Preço de fechamento, o 2º é Valor Atualizado)
            valores_rs = re.findall(r'R\$\s*([\d.,]+)', bloco)
            # Captura a quantidade isolada antes do primeiro R$
            antes_rs = bloco.split("R$")[0] if "R$" in bloco else ""
            qtds = re.findall(r'(?<!\d)(\d{1,6})(?!\d)', antes_rs)

            if valores_rs and qtds:
                qtd = int(qtds[-1])  # Último número inteiro antes do R$ é sempre a Quantidade
                preco = limpar_numero(valores_rs[0])
                if qtd > 0 and preco > 0:
                    if ticker not in consolidado:
                        consolidado[ticker] = {"Qtd": 0, "Preco": preco}
                    consolidado[ticker]["Qtd"] += qtd

        return [
            {
                "Data": data_pos,
                "Tipo": "C",
                "Ticker": t,
                "Classe": classificar_ativo(t),
                "Quantidade": info["Qtd"],
                "Preco": info["Preco"],
                "Taxas": 0.0
            }
            for t, info in consolidado.items()
        ]


    # 2. DETALHAMENTO DE ORDEM DO BB INVESTIMENTOS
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

    # 3. NOTA DE CORRETAGEM PADRÃO SINACOR / BB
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

                    if cotacao is not None and not math.isnan(cotacao):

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
        st.divider()
        st.subheader("💰 Resultado Mensal em Vendas (Swing Trade)")

        df_vendas = pd.DataFrame(lucro_realizado)
        df_vendas["Data_dt"] = pd.to_datetime(df_vendas["Data"], format="%d/%m/%Y", errors="coerce")
        df_vendas["Mes_Ano"] = df_vendas["Data_dt"].dt.to_period("M").astype(str)

        # Filtro opcional por Ano nas vendas
        anos_vendas = ["Todos"] + sorted(df_vendas["Data_dt"].dt.year.dropna().astype(int).unique().tolist(), reverse=True)
        ano_v_sel = st.selectbox("📅 Filtrar Vendas por Ano:", anos_vendas, key="filtro_ano_vendas")

        df_v_filt = df_vendas if ano_v_sel == "Todos" else df_vendas[df_vendas["Data_dt"].dt.year == ano_v_sel]

        # Métricas gerais do período filtrado
        res_total = df_v_filt["Resultado"].sum()
        res_acoes = df_v_filt[df_v_filt["Classe"].isin(["Ação", "BDR"])]["Resultado"].sum()
        res_fiis = df_v_filt[df_v_filt["Classe"] == "FII / FI-Infra"]["Resultado"].sum()

        v1, v2, v3 = st.columns(3)
        v1.metric("Resultado Total", f"R$ {res_total:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        v2.metric("Ações / BDRs", f"R$ {res_acoes:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        v3.metric("FIIs / FI-Infras", f"R$ {res_fiis:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))

        # Abas: Resumo Mensal (Tabela + Gráfico) e Histórico Operação a Operação
        tab_v1, tab_v2 = st.tabs(["📊 Consolidado Mensal", "📋 Operações Detalhadas"])

        with tab_v1:
            resumo_mensal = df_v_filt.pivot_table(
                index="Mes_Ano",
                columns="Classe",
                values="Resultado",
                aggfunc="sum",
                fill_value=0.0
            ).sort_index()

            resumo_mensal["Total do Mês"] = resumo_mensal.sum(axis=1)

            # Gráfico de barras mensal
            st.bar_chart(resumo_mensal.drop(columns=["Total do Mês"]))

            # Tabela formatada em Reais
            df_mensal_fmt = resumo_mensal.reset_index().rename(columns={"Mes_Ano": "Mês/Ano"})
            for col in df_mensal_fmt.columns:
                if col != "Mês/Ano":
                    df_mensal_fmt[col] = df_mensal_fmt[col].apply(
                        lambda x: f"{'+' if x > 0 else ''}R$ {x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    )
            st.dataframe(df_mensal_fmt, width="stretch", hide_index=True)

        with tab_v2:
            df_det = df_v_filt[["Data", "Ticker", "Classe", "Qtd", "Resultado"]].sort_values(
                by="Data", key=lambda s: pd.to_datetime(s, format="%d/%m/%Y"), ascending=False
            ).copy()
            df_det["Resultado"] = df_det["Resultado"].apply(
                lambda x: f"{'+' if x > 0 else ''}R$ {x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            )
            st.dataframe(df_det, width="stretch", hide_index=True)

else:
    st.info("Sua planilha está vazia. Abra a aba acima para importar sua primeira nota de corretagem.")

# 6. GESTÃO DE PROVENTOS (DIVIDENDOS / JCP / RENDIMENTOS)
st.divider()
st.subheader("💸 Proventos (Recebidos e a Receber)")

COLUNAS_PROVENTOS = ["Data", "Ticker", "Tipo", "Status", "Valor_Liquido"]

@st.cache_resource
def conectar_aba_proventos():
    credenciais = dict(st.secrets["gcp_service_account"])
    client = gspread.service_account_from_dict(credenciais)
    planilha = client.open_by_key("1r3dDlYJvM5RQxa09mjWNU1Tmj6Su4YnYKVsTXZ0e7s8")
    try:
        aba = planilha.worksheet("Proventos")
    except gspread.WorksheetNotFound:
        aba = planilha.add_worksheet(title="Proventos", rows="2000", cols="6")
        aba.append_row(COLUNAS_PROVENTOS)
    return aba

sheet_prov = conectar_aba_proventos()

with st.expander("📥 Importar Planilha de Proventos da B3 (.csv ou .xlsx)", expanded=False):
    arq_prov = st.file_uploader("Envie o arquivo exportado da Área do Investidor B3", type=["csv", "xlsx", "xls"])
    if arq_prov and st.button("Importar Proventos"):
        if arq_prov.name.lower().endswith(".csv"):
            df_b3 = pd.read_csv(arq_prov, sep=None, engine="python")
        else:
            df_b3 = pd.read_excel(arq_prov)

        df_b3.columns = [str(c).strip() for c in df_b3.columns]

        col_data = next((c for c in df_b3.columns if "Pagamento" in c or "Data" in c), None)
        col_prod = next((c for c in df_b3.columns if "Produto" in c or "Ativo" in c), None)
        col_tipo = next((c for c in df_b3.columns if "Evento" in c or "Tipo" in c), None)
        col_val = next((c for c in df_b3.columns if "Líquido" in c or "Liquido" in c or "Valor" in c), None)

        if col_data and col_prod and col_val:
            existentes_p = sheet_prov.get_all_values(value_render_option="FORMATTED_VALUE")
            if not existentes_p or [c.strip() for c in existentes_p[0][:5]] != COLUNAS_PROVENTOS:
                sheet_prov.clear()
                sheet_prov.append_row(COLUNAS_PROVENTOS)
                existentes_p = [COLUNAS_PROVENTOS]

            # Normaliza registros já salvos no Google Sheets para evitar falsas diferenças
            contagem_existente = Counter()
            for r in existentes_p[1:]:
                if len(r) >= 5:
                    dt_norm = pd.to_datetime(str(r[0]).strip(), dayfirst=True, errors="coerce")
                    dt_str = dt_norm.strftime("%d/%m/%Y") if not pd.isna(dt_norm) else str(r[0]).strip()
                    val_norm = f"{limpar_numero(r[4]):.2f}"
                    chave_ex = (dt_str, str(r[1]).strip().upper(), str(r[2]).strip(), val_norm)
                    contagem_existente[chave_ex] += 1

            contagem_lote = Counter()
            novos_prov = []
            ignorados_p = 0

            for _, r in df_b3.iterrows():
                produto = str(r[col_prod]).strip()
                if not produto or produto.lower() == "nan":
                    continue

                ticker_m = re.search(r'\b([A-Z]{4}\d{1,2})\b', produto.upper())
                ticker = ticker_m.group(1) if ticker_m else produto.split("-")[0].strip().upper()

                data_raw = pd.to_datetime(r[col_data], dayfirst=True, errors="coerce")
                if pd.isna(data_raw):
                    continue

                data_str = data_raw.strftime("%d/%m/%Y")
                status = "A Receber" if data_raw.date() > pd.Timestamp.today().date() else "Recebido"
                tipo_ev = str(r[col_tipo]).strip() if col_tipo else "Provento"
                valor = limpar_numero(r[col_val])

                if valor > 0:
                    chave_comp = (data_str, ticker, tipo_ev, f"{valor:.2f}")
                    contagem_lote[chave_comp] += 1
                    if contagem_lote[chave_comp] > contagem_existente[chave_comp]:
                        novos_prov.append([data_str, ticker, tipo_ev, status, formatar_br(valor)])
                    else:
                        ignorados_p += 1

            if novos_prov:
                sheet_prov.append_rows(novos_prov, value_input_option="RAW")
                st.success(f"{len(novos_prov)} provento(s) novo(s) importado(s)!")
                if ignorados_p > 0:
                    st.info(f"{ignorados_p} provento(s) já cadastrado(s) foram ignorados.")
                st.rerun()
            else:
                st.warning("Todos os proventos deste arquivo já estavam cadastrados na planilha!")
        else:
            st.error(f"Colunas não reconhecidas no arquivo. Encontrado: {list(df_b3.columns)}")

# Exibição dos Gráficos e Resumo de Proventos
dados_prov = sheet_prov.get_all_values(value_render_option="FORMATTED_VALUE")
if len(dados_prov) > 1:
    cabecalho = [c.strip() for c in dados_prov[0]]
    if set(COLUNAS_PROVENTOS).issubset(set(cabecalho)):
        df_p = pd.DataFrame(dados_prov[1:], columns=cabecalho)
        df_p["Valor"] = df_p["Valor_Liquido"].apply(limpar_numero)
        df_p["Data_dt"] = pd.to_datetime(df_p["Data"], format="%d/%m/%Y", errors="coerce")
        df_p["Mes_Ano"] = df_p["Data_dt"].dt.to_period("M").astype(str)

        recebido = df_p[df_p["Status"] == "Recebido"]["Valor"].sum()
        a_receber = df_p[df_p["Status"] == "A Receber"]["Valor"].sum()

        c1, c2 = st.columns(2)
        c1.metric("Total Recebido", f"R$ {recebido:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        c2.metric("Provisionado (A Receber)", f"R$ {a_receber:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))

        tab1, tab2 = st.tabs(["📅 Evolução Mensal", "🏢 Top Ativos"])
        with tab1:
            graf_mes = df_p.pivot_table(index="Mes_Ano", columns="Status", values="Valor", aggfunc="sum", fill_value=0)
            st.bar_chart(graf_mes)
        with tab2:
            graf_ativo = df_p.groupby("Ticker")["Valor"].sum().sort_values(ascending=False).head(15)
            st.bar_chart(graf_ativo)
    else:
        st.warning(f"Cabeçalho da aba 'Proventos' inválido ({cabecalho}). Reimporte o arquivo acima para corrigir automaticamente.")
else:
    st.info("Nenhum provento cadastrado. Exporte o CSV ou Excel da B3 e importe acima.")

# Exibição dos Gráficos e Resumo de Proventos
dados_prov = sheet_prov.get_all_values(value_render_option="FORMATTED_VALUE")
if len(dados_prov) > 1:
    cabecalho = [c.strip() for c in dados_prov[0]]
    if set(COLUNAS_PROVENTOS).issubset(set(cabecalho)):
        df_p = pd.DataFrame(dados_prov[1:], columns=cabecalho)
        df_p["Valor"] = df_p["Valor_Liquido"].apply(limpar_numero)
        df_p["Data_dt"] = pd.to_datetime(df_p["Data"], format="%d/%m/%Y", errors="coerce")
        df_p = df_p.dropna(subset=["Data_dt"]).sort_values("Data_dt")
        df_p["Ano"] = df_p["Data_dt"].dt.year.astype(int)
        df_p["Mes_Ano"] = df_p["Data_dt"].dt.to_period("M").astype(str)

        # Seletor de Ano
        anos_disponiveis = ["Todos"] + sorted(df_p["Ano"].unique().tolist(), reverse=True)
        ano_selecionado = st.selectbox("📅 Filtrar por Ano:", anos_disponiveis)

        if ano_selecionado != "Todos":
            df_filtrado = df_p[df_p["Ano"] == ano_selecionado]
        else:
            df_filtrado = df_p

        recebido = df_filtrado[df_filtrado["Status"] == "Recebido"]["Valor"].sum()
        a_receber = df_filtrado[df_filtrado["Status"] == "A Receber"]["Valor"].sum()

        c1, c2 = st.columns(2)
        c1.metric("Total Recebido", f"R$ {recebido:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        c2.metric("Provisionado (A Receber)", f"R$ {a_receber:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))

        tab1, tab2, tab3 = st.tabs(["📅 Evolução Mensal", "🏢 Top Ativos", "📋 Extrato Detalhado"])
        with tab1:
            graf_mes = df_filtrado.pivot_table(
                index="Mes_Ano", columns="Status", values="Valor", aggfunc="sum", fill_value=0
            ).sort_index()
            st.bar_chart(graf_mes)
        with tab2:
            graf_ativo = df_filtrado.groupby("Ticker")["Valor"].sum().sort_values(ascending=False).head(15)
            st.bar_chart(graf_ativo)
        with tab3:
            df_exibir = df_filtrado[["Data", "Ticker", "Tipo", "Status", "Valor_Liquido"]].sort_values(
                by="Data", key=lambda s: pd.to_datetime(s, format="%d/%m/%Y"), ascending=False
            )
            st.dataframe(df_exibir, width="stretch", hide_index=True)
    else:
        st.warning(f"Cabeçalho da aba 'Proventos' inválido ({cabecalho}). Reimporte o arquivo acima para corrigir automaticamente.")
else:
    st.info("Nenhum provento cadastrado. Exporte o CSV ou Excel da B3 e importe acima.")

