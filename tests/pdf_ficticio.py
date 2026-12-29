"""Gera um PDF mínimo com a disposição de um extrato, só com dados fictícios."""

FONTE = 7
TITULOS = [(46, "Data"), (111, "Histórico"), (305, "Docto."),
           (426, "Crédito (R$)"), (490, "Débito (R$)"), (555, "Saldo (R$)")]


def _texto(x, y, texto):
    seguro = texto.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    return f"BT /F1 {FONTE} Tf {x:.2f} {y:.2f} Td ({seguro}) Tj ET\n"


def _a_direita(x1, y, texto):
    # Courier: todo caractere mede 0,6 do tamanho da fonte.
    return _texto(x1 - len(texto) * FONTE * 0.6, y, texto)


def _pagina(linhas, cabecalho):
    saida = _texto(200, 780, "Nome: PESSOA FICTICIA")
    if cabecalho:
        for i, (x, titulo) in enumerate(TITULOS):
            saida += _texto(x, 680, titulo) if i < 3 else _a_direita(x, 680, titulo)
    for i, (data, historico, detalhe, documento, credito, debito, saldo) in enumerate(linhas):
        y = 645 - i * 35
        for x, dy, texto in ((46, 0, data), (110, 4.5 if detalhe else 0, historico),
                             (110, -4.5, detalhe), (303, 0, documento)):
            saida += _texto(x, y + dy, texto) if texto else ""
        for x, texto in ((427, credito), (491, debito), (551, saldo)):
            saida += _a_direita(x, y, texto) if texto else ""
    return saida.encode("cp1252")


def gerar_pdf(paginas, cabecalho=True) -> bytes:
    filhos = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(paginas)))
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{filhos}] /Count {len(paginas)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>",
    ]
    for i, linhas in enumerate(paginas):
        conteudo = _pagina(linhas, cabecalho)
        objetos.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {5 + 2 * i} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode())
        objetos.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(conteudo), conteudo))
    pdf, posicoes = b"%PDF-1.4\n", []
    for n, objeto in enumerate(objetos, start=1):
        posicoes.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (n, objeto)
    inicio = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % p for p in posicoes)
    return pdf + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objetos) + 1, inicio)
