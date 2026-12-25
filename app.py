from collections import Counter
import re
import gspread
import pandas as pd
import pdfplumber
import streamlit as st
import yfinance as yf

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
st.caption("Controle de Swing Trade • Ações, FIIs, FI-Infras e BDRs")

# 2. CONEXÃO COM GOOGLE SHEETS
@st.cache_resource
def conectar_planilha():
  credenciais = dict(st.secrets["gcp_service_account"])
  client = gspread.service_account_from_dict(credenciais)
  return client.open_by_key("1r3dDlYJvM5RQxa09mjWNU1Tmj6Su4YnYKVsTXZ0e7s8")

planilha_gs = conectar_planilha()
sheet = planilha_gs.worksheet("Ordens")

MAPA_TICKERS = {
    "BANCO DO BRASIL": "BBAS3",
    "BRADESCO": "BBDC3",
    "CEMIG": "CMIG4",
    "HEDGE BRASIL": "HGBS11",
    "HEDGEBS": "HGBS11",
    "JMBI": "JMBI11",
    "MOVIDA": "MOVI3",
    "PETROBRAS": "PETR4",
    "VALE": "VALE3",
    "ITAUUNIBANCO": "ITUB4",
    "IFRI": "IFRI11",
    "DIVS": "DIVS11",
    "BODB": "BODB11",
    "BCNA": "BODB11",
    "B3": "B3SA3",
    "JHSF": "JHSF3",
    "AUREN": "AURE3",
    "AZZAS": "AZZA3",
    "DEXCO": "DXCO3",
}


def identificar_ticker(descricao):
  desc_upper = descricao.upper()
  match = re.search(
      r"\b([A-Z0-9]{4}(?:3|4|5|6|11|32|33|34|35))\b", desc_upper
  )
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

# 3. BUSCA DE COTAÇÃO ATUAL NA B3 (BLINDADA CONTRA NaN)
@st.cache_data(ttl=300, show_spinner=False)
def buscar_cotacao_b3(ticker):
  symbol = f"{ticker.strip().upper()}.SA"
  try:
    ativo = yf.Ticker(symbol)
    preco = ativo.fast_info.get("last_price")
    if preco is not None and pd.notna(preco) and float(preco) > 0:
      return float(preco)
    hist = ativo.history(period="5d")["Close"].dropna()
    if not hist.empty:
      ultimo = float(hist.iloc[-1])
      if pd.notna(ultimo) and ultimo > 0:
        return ultimo
  except Exception:
    pass
  return None

def extrair_nota_bb(arquivo_pdf):
  texto = ""
  paginas_words = []
  with pdfplumber.open(arquivo_pdf) as pdf:
    for page in pdf.pages:
      txt_p = page.extract_text() or ""
      txt_p = re.sub(
          r"Página\s+\d+\s+de\s+\d+", "", txt_p, flags=re.IGNORECASE
      )
      texto += txt_p + "\n"
      paginas_words.append(page.extract_words(keep_blank_chars=False))

  # A) RELATÓRIO ANUAL CONSOLIDADO DA B3

  if "Relatório anual consolidado" in texto and "Posição" in texto:
    texto_posicao = texto.split("Proventos recebidos")[0]
    ano_m = re.search(r"Data:\s*(\d{4})", texto_posicao)
    ano_rel = ano_m.group(1) if ano_m else "2025"
    data_pos = f"28/12/{ano_rel}"


    consolidado = {}
    partes = re.split(r"(?=\b[A-Z0-9]{4}\d{1,2}\s*[-–])", texto_posicao)

    for bloco in partes:
      ticker_m = re.match(r"^\s*([A-Z0-9]{4}\d{1,2})\s*[-–]", bloco.strip())
      if not ticker_m:
        continue
      ticker = ticker_m.group(1).upper()

      resto = re.sub(r"^\s*[A-Z0-9]{4}\d{1,2}\s*[-–]", "", bloco.strip())
      resto = re.split(
          r"(?:Total|Posição\s*-|As informações|Empréstimos|Garantias)", resto
      )[0]

      precos = re.findall(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", resto)
      inteiros = re.findall(
          r"(?<![A-Z0-9,.])\b(\d{1,6})\b(?![A-Z0-9,.])", resto
      )

      if precos and inteiros:
        qtd = int(inteiros[-1])
        preco = limpar_numero(precos[0])

        if qtd > 0 and preco > 0:
          if ticker not in consolidado:
            consolidado[ticker] = {"Qtd": 0, "Volume": 0.0}
          consolidado[ticker]["Qtd"] += qtd
          consolidado[ticker]["Volume"] += qtd * preco

    return [
        {
            "Data": data_pos,
            "Tipo": "C",
            "Ticker": t,
            "Classe": classificar_ativo(t),
            "Quantidade": info["Qtd"],
            "Preco": (
                round(info["Volume"] / info["Qtd"], 4)
                if info["Qtd"] > 0
                else 0.0
            ),
            "Taxas": 0.0,
        }
        for t, info in consolidado.items()
    ]

  # B) DETALHAMENTO DE ORDEM DO BB INVESTIMENTOS
  ordens = []
  if "Detalhamento Ordem" in texto:
    ativo_m = re.search(r"Ativo:\s*([A-Z0-9]+)", texto)
    op_m = re.search(r"Operação:\s*(Compra|Venda)", texto, re.IGNORECASE)
    data_m = re.search(r"Data ordem:\s*(\d{2})\.(\d{2})\.(\d{4})", texto)
    qtd_m = re.search(r"Qtd negociada:\s*(\d+)", texto)
    preco_m = re.search(r"Preço\s+([\d.,]+)", texto)
    taxa_m = re.search(r"Valor\s+([\d.,]+)", texto)
    if ativo_m and op_m and qtd_m and preco_m and int(qtd_m.group(1)) > 0:
      ticker = ativo_m.group(1).strip().upper()
      tipo = "C" if op_m.group(1).lower() == "compra" else "V"
      data_pregao = (
          f"{data_m.group(1)}/{data_m.group(2)}/{data_m.group(3)}"
          if data_m
          else "01/01/2026"
      )
      qtd = int(qtd_m.group(1))
      preco = float(preco_m.group(1).replace(".", "").replace(",", "."))
      taxa = (
          float(taxa_m.group(1).replace(".", "").replace(",", "."))
          if taxa_m
          else 0.0
      )
      ordens.append({
          "Data": data_pregao,
          "Tipo": tipo,
          "Ticker": ticker,
          "Classe": classificar_ativo(ticker),
          "Quantidade": qtd,
          "Preco": preco,
          "Taxas": taxa,
      })
    return ordens

  # C) NOTA DE CORRETAGEM PADRÃO SINACOR / BB (LEITURA EXATA POR COORDENADAS X/Y)
  data_match = re.search(
      r"Data pregão\s+(\d{2}/\d{2}/\d{4})", texto, re.IGNORECASE
  )
  if not data_match:
    data_match = re.search(r"(\d{2}/\d{2}/\d{4})", texto)
  data_pregao = data_match.group(1) if data_match else "01/01/2026"

  taxas = 0.0
  for termo in [
      r"Taxa de liquidação\s+([\d.,]+)",
      r"Taxa de Registro\s+([\d.,]+)",
      r"Emolumentos\s+([\d.,]+)",
      r"Corretagem\s+([\d.,]+)",
      r"I\.R\.R\.F\.\s*S/\s*OPERA[ÇC][ÕO]ES.*?([\d.,]+)\s+[DC]",
  ]:
    m = re.search(termo, texto, re.IGNORECASE)
    if m:
      taxas += float(m.group(1).replace(".", "").replace(",", "."))

  agrupado = {}

  for words in paginas_words:
    # Agrupa palavras que estão na mesma linha horizontal (tolerância de 3.5 pts no eixo Y)
    linhas_y = []
    for w in sorted(words, key=lambda item: (round(item["top"], 1), item["x0"])):
      colocada = False
      for grupo in linhas_y:
        if abs(grupo[0]["top"] - w["top"]) <= 3.5:
          grupo.append(w)
          colocada = True
          break
      if not colocada:
        linhas_y.append([w])

    for grupo in linhas_y:
      # Ordena da esquerda para a direita pela coordenada X real da página
      grupo_ord = sorted(grupo, key=lambda item: item["x0"])
      tokens = [w["text"].strip() for w in grupo_ord]
      linha_str = " ".join(tokens)

      # Identifica linhas da tabela de negócios (contêm BOVESPA e VISTA/FRACIONARIO e terminam em D ou C)
      if (
          "BOVESPA" in linha_str
          and ("VISTA" in linha_str or "FRACIONARIO" in linha_str)
          and tokens[-1] in ("D", "C")
      ):
        # C/V é o token 'C' ou 'V' que aparece antes de VISTA/FRACIONARIO
        idx_mercado = next(
            (i for i, t in enumerate(tokens) if t in ("VISTA", "FRACIONARIO")),
            -1,
        )
        tipo = next(
            (t for t in tokens[:idx_mercado] if t in ("C", "V")), None
        )

        # Os 3 tokens imediatamente antes do D/C final são: Quantidade, Preço, Valor Operação
        if tipo and len(tokens) >= idx_mercado + 5:
          qtd_str = tokens[-4].replace(".", "")
          preco_str = tokens[-3]
          vol_str = tokens[-2]
          especificacao = " ".join(tokens[idx_mercado + 1 : -4])

          if qtd_str.isdigit():
            qtd = int(qtd_str)
            preco = limpar_numero(preco_str)
            total_op = limpar_numero(vol_str)
            ticker = identificar_ticker(especificacao)

            chave = (data_pregao, tipo, ticker)
            if chave not in agrupado:
              agrupado[chave] = {
                  "Data": data_pregao,
                  "Tipo": tipo,
                  "Ticker": ticker,
                  "Classe": classificar_ativo(ticker),
                  "Quantidade": 0,
                  "Volume": 0.0,
              }
            agrupado[chave]["Quantidade"] += qtd
            agrupado[chave]["Volume"] += total_op

  ordens = []
  volume_total = sum(item["Volume"] for item in agrupado.values())

  for item in agrupado.values():
    qtd_total = item["Quantidade"]
    vol_item = item["Volume"]
    preco_medio_nota = round(vol_item / qtd_total, 4) if qtd_total > 0 else 0.0
    taxa_rateada = (
        round(taxas * (vol_item / volume_total), 2) if volume_total > 0 else 0.0
    )

    ordens.append({
        "Data": item["Data"],
        "Tipo": item["Tipo"],
        "Ticker": item["Ticker"],
        "Classe": item["Classe"],
        "Quantidade": qtd_total,
        "Preco": preco_medio_nota,
        "Taxas": taxa_rateada,
    })

  return ordens

# 4. UPLOAD DE NOTAS, ORDENS OU RELATÓRIO B3 (PDF)
with st.expander(
    "📥 Importar Nota de Corretagem, Ordem ou Relatório B3 (PDF)", expanded=False
):
  ignorar_2025 = st.checkbox(
      "Ignorar notas de corretagem com data até 31/12/2025", value=True
  )
  arquivos = st.file_uploader(
      "Selecione um ou mais PDFs", type="pdf", accept_multiple_files=True
  )
  if arquivos and st.button("Processar e Salvar no Google Sheets"):
    existentes = sheet.get_all_values(value_render_option="FORMATTED_VALUE")
    if not existentes:
      sheet.append_row(
          ["Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"]
      )
      existentes = [
          ["Data", "Tipo", "Ticker", "Classe", "Quantidade", "Preco", "Taxas"]
      ]

    contagem_existente = Counter(
        (
            r[0].strip(),
            r[1].strip().upper(),
            r[2].strip().upper(),
            int(limpar_numero(r[4])),
            f"{limpar_numero(r[5]):.2f}",
            f"{limpar_numero(r[6]):.2f}",
        )
        for r in existentes[1:]
        if len(r) >= 7
    )

    novas_linhas = []
    ignoradas = 0
    contagem_lote = Counter()

    for arq in arquivos:
      ops = extrair_nota_bb(arq)
      for op in ops:
        dt_op = pd.to_datetime(op["Data"], format="%d/%m/%Y", errors="coerce")
        if (
            ignorar_2025
            and pd.notna(dt_op)
            and dt_op <= pd.Timestamp("2025-12-31")
            and op["Taxas"] > 0
        ):
          ignoradas += 1
          continue

        chave = (
            op["Data"].strip(),
            op["Tipo"].strip().upper(),
            op["Ticker"].strip().upper(),
            int(op["Quantidade"]),
            f"{op['Preco']:.2f}",
            f"{op['Taxas']:.2f}",
        )
        contagem_lote[chave] += 1
        if contagem_lote[chave] > contagem_existente[chave]:
          novas_linhas.append([
              str(op["Data"]),
              str(op["Tipo"]),
              str(op["Ticker"]),
              str(op["Classe"]),
              int(op["Quantidade"]),
              formatar_br(op["Preco"]),
              formatar_br(op["Taxas"]),
          ])
        else:
          ignoradas += 1

    if novas_linhas:
      try:
        sheet.append_rows(novas_linhas, value_input_option="RAW")
        st.success(
            f"{len(novas_linhas)} ordem(ns) consolidada(s) importada(s) com"
            " sucesso!"
        )
        if ignoradas > 0:
          st.info(
              f"{ignoradas} ordem(ns) repetida(s) ou de 2025 foram ignoradas"
              " automaticamente."
          )
        st.rerun()
      except gspread.exceptions.APIError as e:
        st.error(f"Erro ao gravar no Google Sheets: {e.response.text}")
    elif ignoradas > 0:
      st.warning(
          "Todas as ordens deste PDF já estavam cadastradas ou eram de 2025!"
      )
    else:
      st.warning(
          "Nenhuma ordem identificada. Verifique se o PDF é uma nota padrão,"
          " ordem do BB ou relatório da B3."
      )

# 4.1 AUDITORIA E EXCLUSÃO DE LINHAS ERRADAS (EM LOTE - 1 REQUISIÇÃO)
with st.expander("🛠️ Auditar e Excluir Linhas da Planilha", expanded=False):
  linhas_aud = sheet.get_all_values(value_render_option="FORMATTED_VALUE")
  if len(linhas_aud) > 1:
    cabecalho_aud = linhas_aud[0]
    registros_aud = linhas_aud[1:]

    tickers_unicos = sorted(
        list(set(r[2].strip() for r in registros_aud if len(r) >= 3))
    )
    filtro_t = st.selectbox(
        "Filtrar lançamentos por Ativo:", ["Todos"] + tickers_unicos
    )

    opcoes_exclusao = {}
    for idx, r in enumerate(registros_aud, start=2):
      if len(r) >= 7:
        if filtro_t == "Todos" or r[2].strip() == filtro_t:
          label = (
              f"Linha {idx}: {r[0]} | {r[1]} | {r[2]} | Qtd: {r[4]} | Preço:"
              f" R$ {r[5]} | Taxas: R$ {r[6]}"
          )
          opcoes_exclusao[label] = idx

    selecionadas = st.multiselect(
        "Selecione as linhas incorretas para apagar:",
        list(opcoes_exclusao.keys()),
    )
    col_del1, col_del2, col_del3 = st.columns(3)

    with col_del1:
      if selecionadas and st.button(
          "🗑️ Excluir Selecionadas", type="primary"
      ):
        try:
          indices_apagar = {opcoes_exclusao[label] for label in selecionadas}
          novas_linhas_filtradas = [cabecalho_aud] + [
              r
              for idx, r in enumerate(registros_aud, start=2)
              if idx not in indices_apagar
          ]
          sheet.clear()
          sheet.update(
              novas_linhas_filtradas,
              range_name="A1",
              value_input_option="RAW",
          )
          st.success(f"{len(selecionadas)} linha(s) excluída(s)!")
          st.rerun()
        except gspread.exceptions.APIError as e:
          st.error(f"Erro da API do Google: {e.response.text}")

    with col_del2:
      if st.button("🧹 Limpar Só 2026"):
        try:
          somente_2025 = [cabecalho_aud] + [
              r
              for r in registros_aud
              if len(r) >= 1 and r[0].strip() == "31/12/2025"
          ]
          sheet.clear()
          sheet.update(
              somente_2025, range_name="A1", value_input_option="RAW"
          )
          st.success(
              "Lançamentos de 2026 removidos! Posição de 31/12/2025 mantida."
          )
          st.rerun()
        except gspread.exceptions.APIError as e:
          st.error(f"Erro da API do Google: {e.response.text}")

    with col_del3:
      if st.button("⚠️ Zerar Aba Ordens"):
        try:
          sheet.clear()
          sheet.update(
              [[
                  "Data",
                  "Tipo",
                  "Ticker",
                  "Classe",
                  "Quantidade",
                  "Preco",
                  "Taxas",
              ]],
              range_name="A1",
              value_input_option="RAW",
          )
          st.success("Planilha zerada!")
          st.rerun()
        except gspread.exceptions.APIError as e:
          st.error(f"Erro da API do Google: {e.response.text}")
  else:
    st.info("Nenhuma linha cadastrada para auditar.")

# 5. CARREGAR HISTÓRICO E CALCULAR CARTEIRA + COTAÇÕES
linhas_brutas = sheet.get_all_values(value_render_option="FORMATTED_VALUE")
dados = (
    [dict(zip(linhas_brutas[0], linha)) for linha in linhas_brutas[1:]]
    if len(linhas_brutas) > 1
    else []
)

if dados:
  df = pd.DataFrame(dados)
  df.columns = df.columns.str.strip()
  colunas_esperadas = {
      "Data",
      "Tipo",
      "Ticker",
      "Classe",
      "Quantidade",
      "Preco",
      "Taxas",
  }
  if not colunas_esperadas.issubset(set(df.columns)):
    st.error(
        f"Cabeçalho incorreto na aba 'Ordens'. Encontrado: {list(df.columns)}"
    )
    st.stop()

  df["Data_dt"] = pd.to_datetime(
      df["Data"], format="%d/%m/%Y", errors="coerce"
  )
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
      carteira[t] = {
          "Classe": row["Classe"],
          "Qtd": 0,
          "Custo_Total": 0.0,
          "PM": 0.0,
      }

    if tipo == "C":
      custo_compra = (qtd * preco) + taxas
      carteira[t]["Custo_Total"] += custo_compra
      carteira[t]["Qtd"] += qtd
      carteira[t]["PM"] = carteira[t]["Custo_Total"] / carteira[t]["Qtd"]
    elif tipo == "V":
      valor_venda_liq = (qtd * preco) - taxas
      custo_baixa = qtd * carteira[t]["PM"] if carteira[t]["PM"] > 0 else 0.0
      resultado = valor_venda_liq - custo_baixa
      lucro_realizado.append({
          "Data": row["Data"],
          "Ticker": t,
          "Classe": row["Classe"],
          "Qtd": qtd,
          "Resultado": round(resultado, 2),
      })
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
    for t, info in sorted(carteira.items()):
      if info["Qtd"] > 0:
        cotacao = buscar_cotacao_b3(t)
        custo = info["Custo_Total"]
        total_investido_geral += custo

        if cotacao is not None and pd.notna(cotacao):
          saldo_atual = info["Qtd"] * cotacao
          lucro_aberto = saldo_atual - custo
          pct_aberto = (lucro_aberto / custo) * 100 if custo > 0 else 0.0
          patrimonio_atual_geral += saldo_atual

          cotacao_str = f"R$ {cotacao:.2f}"
          saldo_str = f"R$ {saldo_atual:.2f}"
          sinal = "+" if lucro_aberto >= 0 else ""
          lucro_str = (
              f"{sinal}R$ {lucro_aberto:.2f} ({sinal}{pct_aberto:.2f}%)"
          )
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
            "Lucro / Prejuízo": lucro_str,
        })

  if resumo:
    lucro_geral = patrimonio_atual_geral - total_investido_geral
    pct_geral = (
        (lucro_geral / total_investido_geral) * 100
        if total_investido_geral > 0
        else 0.0
    )

    m1, m2, m3 = st.columns(3)
    m1.metric(
        "Total Investido",
        f"R$ {total_investido_geral:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )
    m2.metric(
        "Patrimônio Atual",
        f"R$ {patrimonio_atual_geral:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )
    m3.metric(
        "Lucro/Prejuízo Aberto",
        f"R$ {lucro_geral:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
        f"{pct_geral:+.2f}%",
    )
    st.dataframe(pd.DataFrame(resumo), width="stretch", hide_index=True)
  else:
    st.info("Nenhuma posição em aberto no momento.")

  # RESULTADO MENSAL EM VENDAS (SWING TRADE)
  if lucro_realizado:
    st.divider()
    st.subheader("💰 Resultado Mensal em Vendas (Swing Trade)")

    df_vendas = pd.DataFrame(lucro_realizado)
    df_vendas["Data_dt"] = pd.to_datetime(
        df_vendas["Data"], format="%d/%m/%Y", errors="coerce"
    )
    df_vendas["Mes_Ano"] = df_vendas["Data_dt"].dt.to_period("M").astype(str)

    anos_vendas = ["Todos"] + sorted(
        df_vendas["Data_dt"].dt.year.dropna().astype(int).unique().tolist(),
        reverse=True,
    )
    ano_v_sel = st.selectbox(
        "📅 Filtrar Vendas por Ano:", anos_vendas, key="filtro_ano_vendas"
    )

    df_v_filt = (
        df_vendas
        if ano_v_sel == "Todos"
        else df_vendas[df_vendas["Data_dt"].dt.year == ano_v_sel]
    )

    res_total = df_v_filt["Resultado"].sum()
    res_acoes = df_v_filt[df_v_filt["Classe"].isin(["Ação", "BDR"])][
        "Resultado"
    ].sum()
    res_fiis = df_v_filt[df_v_filt["Classe"] == "FII / FI-Infra"][
        "Resultado"
    ].sum()

    v1, v2, v3 = st.columns(3)
    v1.metric(
        "Resultado Total",
        f"R$ {res_total:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )
    v2.metric(
        "Ações / BDRs",
        f"R$ {res_acoes:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )
    v3.metric(
        "FIIs / FI-Infras",
        f"R$ {res_fiis:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )

    tab_v1, tab_v2 = st.tabs(
        ["📊 Consolidado Mensal", "📋 Operações Detalhadas"]
    )

    with tab_v1:
      resumo_mensal = df_v_filt.pivot_table(
          index="Mes_Ano",
          columns="Classe",
          values="Resultado",
          aggfunc="sum",
          fill_value=0.0,
      ).sort_index()

      resumo_mensal["Total do Mês"] = resumo_mensal.sum(axis=1)
      st.bar_chart(resumo_mensal.drop(columns=["Total do Mês"]))

      df_mensal_fmt = resumo_mensal.reset_index().rename(
          columns={"Mes_Ano": "Mês/Ano"}
      )
      for col in df_mensal_fmt.columns:
        if col != "Mês/Ano":
          df_mensal_fmt[col] = df_mensal_fmt[col].apply(
              lambda x: (
                  f"{'+' if x > 0 else ''}R$ {x:,.2f}".replace(",", "X")
                  .replace(".", ",")
                  .replace("X", ".")
              )
          )
      st.dataframe(df_mensal_fmt, width="stretch", hide_index=True)

    with tab_v2:
      df_det = (
          df_v_filt[["Data", "Ticker", "Classe", "Qtd", "Resultado"]]
          .sort_values(
              by="Data",
              key=lambda s: pd.to_datetime(s, format="%d/%m/%Y"),
              ascending=False,
          )
          .copy()
      )
      df_det["Resultado"] = df_det["Resultado"].apply(
          lambda x: (
              f"{'+' if x > 0 else ''}R$ {x:,.2f}".replace(",", "X")
              .replace(".", ",")
              .replace("X", ".")
          )
      )
      st.dataframe(df_det, width="stretch", hide_index=True)

else:
  st.info(
      "Sua planilha está vazia. Abra a aba acima para importar sua primeira"
      " nota de corretagem."
  )

# 6. GESTÃO DE PROVENTOS (DIVIDENDOS / JCP / RENDIMENTOS)
st.divider()
st.subheader("💸 Proventos (Recebidos e a Receber)")

COLUNAS_PROVENTOS = ["Data", "Ticker", "Tipo", "Status", "Valor_Liquido"]

@st.cache_resource
def conectar_aba_proventos():
  try:
    return planilha_gs.worksheet("Proventos")
  except gspread.WorksheetNotFound:
    aba = planilha_gs.add_worksheet(title="Proventos", rows="2000", cols="6")
    aba.append_row(COLUNAS_PROVENTOS)
    return aba

sheet_prov = conectar_aba_proventos()

with st.expander(
    "📥 Importar Planilha de Proventos da B3 (.csv ou .xlsx)", expanded=False
):
  arq_prov = st.file_uploader(
      "Envie o arquivo exportado da Área do Investidor B3",
      type=["csv", "xlsx", "xls"],
  )
  if arq_prov and st.button("Importar Proventos"):
    if arq_prov.name.lower().endswith(".csv"):
      df_b3 = pd.read_csv(arq_prov, sep=None, engine="python")
    else:
      df_b3 = pd.read_excel(arq_prov)

    df_b3.columns = [str(c).strip() for c in df_b3.columns]

    col_data = next(
        (c for c in df_b3.columns if "Pagamento" in c or "Data" in c), None
    )
    col_prod = next(
        (c for c in df_b3.columns if "Produto" in c or "Ativo" in c), None
    )
    col_tipo = next(
        (c for c in df_b3.columns if "Evento" in c or "Tipo" in c), None
    )
    col_val = next(
        (
            c
            for c in df_b3.columns
            if "Líquido" in c or "Liquido" in c or "Valor" in c
        ),
        None,
    )

    if col_data and col_prod and col_val:
      existentes_p = sheet_prov.get_all_values(
          value_render_option="FORMATTED_VALUE"
      )
      if (
          not existentes_p
          or [c.strip() for c in existentes_p[0][:5]] != COLUNAS_PROVENTOS
      ):
        sheet_prov.clear()
        sheet_prov.append_row(COLUNAS_PROVENTOS)
        existentes_p = [COLUNAS_PROVENTOS]

      contagem_existente = Counter()
      for r in existentes_p[1:]:
        if len(r) >= 5:
          dt_norm = pd.to_datetime(
              str(r[0]).strip(), dayfirst=True, errors="coerce"
          )
          dt_str = (
              dt_norm.strftime("%d/%m/%Y")
              if not pd.isna(dt_norm)
              else str(r[0]).strip()
          )
          val_norm = f"{limpar_numero(r[4]):.2f}"
          chave_ex = (
              dt_str,
              str(r[1]).strip().upper(),
              str(r[2]).strip(),
              val_norm,
          )
          contagem_existente[chave_ex] += 1

      contagem_lote = Counter()
      novos_prov = []
      ignorados_p = 0

      for _, r in df_b3.iterrows():
        produto = str(r[col_prod]).strip()
        if not produto or produto.lower() == "nan":
          continue

        ticker_m = re.search(r"\b([A-Z0-9]{4}\d{1,2})\b", produto.upper())
        ticker = (
            ticker_m.group(1)
            if ticker_m
            else produto.split("-")[0].strip().upper()
        )

        data_raw = pd.to_datetime(r[col_data], dayfirst=True, errors="coerce")
        if pd.isna(data_raw):
          continue

        data_str = data_raw.strftime("%d/%m/%Y")
        status = (
            "A Receber"
            if data_raw.date() > pd.Timestamp.today().date()
            else "Recebido"
        )
        tipo_ev = str(r[col_tipo]).strip() if col_tipo else "Provento"
        valor = limpar_numero(r[col_val])

        if valor > 0:
          chave_comp = (data_str, ticker, tipo_ev, f"{valor:.2f}")
          contagem_lote[chave_comp] += 1
          if contagem_lote[chave_comp] > contagem_existente[chave_comp]:
            novos_prov.append(
                [data_str, ticker, tipo_ev, status, formatar_br(valor)]
            )
          else:
            ignorados_p += 1

      if novos_prov:
        try:
          sheet_prov.append_rows(novos_prov, value_input_option="RAW")
          st.success(f"{len(novos_prov)} provento(s) novo(s) importado(s)!")
          if ignorados_p > 0:
            st.info(
                f"{ignorados_p} provento(s) já cadastrado(s) foram ignorados."
            )
          st.rerun()
        except gspread.exceptions.APIError as e:
          st.error(f"Erro ao gravar proventos: {e.response.text}")
      else:
        st.warning(
            "Todos os proventos deste arquivo já estavam cadastrados na"
            " planilha!"
        )
    else:
      st.error(
          "Colunas não reconhecidas no arquivo. Encontrado:"
          f" {list(df_b3.columns)}"
      )

dados_prov = sheet_prov.get_all_values(value_render_option="FORMATTED_VALUE")
if len(dados_prov) > 1:
  cabecalho = [c.strip() for c in dados_prov[0]]
  if set(COLUNAS_PROVENTOS).issubset(set(cabecalho)):
    df_p = pd.DataFrame(dados_prov[1:], columns=cabecalho)
    df_p["Valor"] = df_p["Valor_Liquido"].apply(limpar_numero)
    df_p["Data_dt"] = pd.to_datetime(
        df_p["Data"], format="%d/%m/%Y", errors="coerce"
    )
    df_p = df_p.dropna(subset=["Data_dt"]).sort_values("Data_dt")
    df_p["Ano"] = df_p["Data_dt"].dt.year.astype(int)
    df_p["Mes_Ano"] = df_p["Data_dt"].dt.to_period("M").astype(str)

    anos_disponiveis = ["Todos"] + sorted(
        df_p["Ano"].unique().tolist(), reverse=True
    )
    ano_selecionado = st.selectbox(
        "📅 Filtrar Proventos por Ano:", anos_disponiveis, key="filtro_ano_prov"
    )

    df_filtrado = (
        df_p
        if ano_selecionado == "Todos"
        else df_p[df_p["Ano"] == ano_selecionado]
    )

    recebido = df_filtrado[df_filtrado["Status"] == "Recebido"]["Valor"].sum()
    a_receber = df_filtrado[df_filtrado["Status"] == "A Receber"]["Valor"].sum()

    c1, c2 = st.columns(2)
    c1.metric(
        "Total Recebido",
        f"R$ {recebido:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )
    c2.metric(
        "Provisionado (A Receber)",
        f"R$ {a_receber:,.2f}".replace(",", "X")
        .replace(".", ",")
        .replace("X", "."),
    )

    tab1, tab2, tab3 = st.tabs(
        ["📅 Evolução Mensal", "🏢 Top Ativos", "📋 Extrato Detalhado"]
    )
    with tab1:
      graf_mes = df_filtrado.pivot_table(
          index="Mes_Ano",
          columns="Status",
          values="Valor",
          aggfunc="sum",
          fill_value=0,
      ).sort_index()
      st.bar_chart(graf_mes)
    with tab2:
      graf_ativo = (
          df_filtrado.groupby("Ticker")["Valor"]
          .sum()
          .sort_values(ascending=False)
          .head(15)
      )
      st.bar_chart(graf_ativo)
    with tab3:
      df_exibir = df_filtrado[
          ["Data", "Ticker", "Tipo", "Status", "Valor_Liquido"]
      ].sort_values(
          by="Data",
          key=lambda s: pd.to_datetime(s, format="%d/%m/%Y"),
          ascending=False,
      )
      st.dataframe(df_exibir, width="stretch", hide_index=True)
  else:
    st.warning(
        f"Cabeçalho da aba 'Proventos' inválido ({cabecalho}). Reimporte o"
        " arquivo acima para corrigir automaticamente."
    )
else:
  st.info(
      "Nenhum provento cadastrado. Exporte o CSV ou Excel da B3 e importe"
      " acima."
  )
